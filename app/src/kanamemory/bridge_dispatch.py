"""Temporary coordination of already admitted course directions. No persistence or grading."""
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from itertools import chain, islice

SETTING = 'listen_read_order_v1'
LIMIT = 24


def mode(store):
    value = getattr(store, 'get_setting', lambda *_: None)(SETTING, 'off')
    return value if value in ('shadow', 'limited') else 'off'


def recent_failures(events, now):
    """Only clean, current, direct attempts count. Never bridge an uncertain boundary."""
    from .learning_practice_policy import _PARTIAL_TEXT_FAMILIES
    if len(events) < 2 or not events[0]['revision'] or events[0]['revision'] != events[1]['revision']:
        return False
    for row in events[:2]:
        e = dict(row)
        if (e['outcome'] != 'incorrect' or e['assisted'] or not e['eligible'] or e['retracted']
                or not e['scheduled'] or e['translated'] or e['revision'] != e['content_revision']
                or not e['independent'] or e['hinted'] or e.get('heard')
                or e.get('task_family') in _PARTIAL_TEXT_FAMILIES
                or not timedelta() <= now - datetime.fromisoformat(e['occurred_at_utc']) <= timedelta(days=21)):
            return False
    return True


@dataclass(frozen=True)
class Direction:
    key: tuple
    due: datetime | None
    weak: bool = False
    pending: bool = False
    similar: bool = False
    alternate: bool = False


def _choose(directions, recent, skipped, now, *, spread=False, deferred=(), space=False):
    """Return index and reason. Input order already includes FSRS, focus and tutor adjustments."""
    forced = [i for i, d in enumerate(directions) if skipped.get(d.key, 0) >= 3]
    representatives = {}
    for i, d in enumerate(directions):
        key = (not d.weak, d.due is None or d.due > now,
               d.due.astimezone(timezone.utc).date().toordinal() if d.due else float('inf'),
               not d.pending, i, d.key[1])
        cid = d.key[0]
        # Offline trial: a sibling retains its own wait; do not conflate
        # a strong reading with weak listening or credit a new direction.
        tie = (-skipped.get(d.key, 0), not d.alternate) if spread else ()
        score = (*key[:2], d.key in deferred, *key[2:4], *tie, *key[4:])
        if cid not in representatives or score < representatives[cid][2]:
            representatives[cid] = key, d, score

    # Cooldown pauses waiting. A sibling's completion does not erase this
    # direction's earlier waits. Count actual eligible opportunities only.
    # Only one direction was offered per content. The others keep any
    # previously earned waits, without being charged for a slot they did not contest.
    offered = [d.key for _, d, _ in representatives.values()]
    peers = tuple([key for key in offered if key[0] not in recent] or offered)
    if forced:
        winner = min(forced, key=lambda i: (-skipped[directions[i].key],
                     spread and directions[i].key[0] in recent, i))
        return winner, 'wait', peers

    # On an exhausted, unprotected tail, space the remaining siblings
    # before they become the only possible targets. Only break true ties.
    balance = spread or (len(directions) < LIMIT and not any(d.weak or d.pending for d in directions))
    counts = Counter(d.key[0] for d in directions) if balance else {}

    def rank(cid):
        key, d, _ = representatives[cid]
        # If every choice is recent, at least avoid the immediately
        # preceding word whenever another content item can still serve.
        gap = 1 + recent[::-1].index(cid) if spread and cid in recent else 0
        from .scheduler_priority import proximity
        spacing = proximity(cid, recent) if space else cid in recent
        return (spacing, bool(recent and recent[-1] == cid), *key[:2], d.key in deferred, key[2], -gap, d.similar,
                key[3], -counts.get(cid, 0), not d.alternate, *key[4:], cid)

    cid = min(representatives, key=rank)
    key, d, _ = representatives[cid]
    reason = ('recent_exposure' if directions[0].key[0] in recent and cid not in recent
              else 'weak' if d.weak else 'unseen_reading' if d.pending and d.key[1] == 'reading'
              else 'unseen_listening' if d.pending else 'due')
    return key[4], reason, peers


def choose(directions, recent, skipped, now):
    return _choose(directions, recent, skipped, now)[:2]


@dataclass
class Window:
    policy: str
    heard: set = field(default_factory=set)
    skipped: dict = field(default_factory=dict)
    offered: dict = field(default_factory=dict)
    comparison: tuple = ()
    evidence: dict = field(default_factory=dict)
    reviewed: dict = field(default_factory=dict)
    adjacent: frozenset = frozenset()
    probes: dict = field(default_factory=dict)
    editions: dict = field(default_factory=dict)
    after_restart: bool = False

    @classmethod
    def from_questions(cls, policy, questions):
        from .bridge_evidence import reading_probe, reviewed_target
        audio = {qid for qid, q in questions.items() if q.get('requires_audio')
                 and q.get('input_mode') == 'choice' and not q.get('guided')}
        return cls(policy, audio,
                   reviewed={qid: cid for qid, q in questions.items() if (cid := reviewed_target(q))},
                   probes={qid: q for qid, q in questions.items() if qid in audio or reading_probe(q)})

    def replace_question(self, prior, question):
        """Reclassify the new snapshot, preserving evidence and wait history by direction."""
        fresh = self.from_questions(self.policy, {question['id']: question})
        self.heard.discard(prior)
        self.heard.update(fresh.heard)
        self.reviewed.pop(prior, None)
        self.reviewed.update(fresh.reviewed)
        self.probes.pop(prior, None)
        self.probes.update(fresh.probes)

    def shown(self, question):
        from .bridge_evidence import neighbours, reviewed_target
        self.adjacent = neighbours(reviewed_target(question))

    def complete(self, key):
        # Only actual committed comparable peers move the counter, never a preview.
        for peer in self.offered.get(key, ()):
            self.skipped[peer] = self.skipped.get(peer, 0) + 1
        self.skipped.pop(key, None)
        self.offered.clear()
        self.evidence.pop(key, None)

    def reset(self):
        self.evidence.clear()
        self.editions.clear()
        self.skipped.clear()
        self.adjacent = frozenset()
        self.offered.clear()
        self.comparison = ()

    def order(self, goal, rows, tier, group, evidence, now, *, read_question=None, priority=None):
        stream = iter(rows)
        window = list(islice(stream, LIMIT))
        peers = []
        for i, row in enumerate(window):
            if row['result_json'] is not None or row['draft_json'] not in ('{}', None) or not row['instruction_ready']:
                break
            key = row['content_id'], row['ability']
            if key in goal.completed or key not in goal.targets:
                continue
            current_tier = tier(row)
            if current_tier != 3 or key in goal.revisits:
                # The listening/reading comparison only orders due reviews.
                # Ordinary new peers still use the learner's word gap.
                if current_tier == 4 and not peers and priority and self.policy == 'limited':
                    self.comparison = ()
                    return goal.order(chain(window, stream), tier, peers=priority)
                break
            boundary = group(row)
            if boundary is None or (peers and peers[0][3][0] != boundary[0]):
                break
            peers.append((i, key, row, boundary))
        self.comparison = ()
        if len(self.evidence) > LIMIT * 2:
            self.evidence = {key: self.evidence[key] for _, key, _, _ in peers if key in self.evidence}
        if len(peers) > 1:
            # The sort projection deliberately omits prompt and audio fields.
            # After a cold start IDs can change. Classify only these bounded
            # live peers using the dispatcher's read-only question view.
            prompts = self
            operations = goal.modes
            if self.after_restart and read_question is not None:
                from .study_goal import action
                ids = (r['question_id'] for _, _, r, _ in peers)
                questions = {qid: q for qid in ids if (q := read_question(qid)) is not None}
                prompts = self.from_questions(self.policy, questions)
                operations = {qid: action(q) for qid, q in questions.items()}
            missing = {r['unit_id']: k for _, k, r, _ in peers if k not in self.evidence}
            if missing:
                recent = {uid: [] for uid in missing}
                for event in evidence(tuple(missing)):
                    recent[event['unit_id']].append(event)
                for uid, key in missing.items():
                    self.evidence[key] = recent[uid]
            from .bridge_evidence import verified
            options = []
            for _, key, r, (_, pace) in peers:
                due = r['due_at_utc']
                history = self.evidence[key]
                weak = pace in ('weak', 'persistent', 'hard', 'support') or recent_failures(history, now)
                qid = r['question_id']
                probe = prompts.probes.get(qid)
                pending = (probe is not None or qid in prompts.heard) and not verified(
                    history, qid not in prompts.heard, probe, self.editions)
                similar = prompts.reviewed.get(qid) == key[0] and key[0] in self.adjacent
                operation = operations.get(qid)
                alternate = goal.streak >= 3 and operation is not None and operation != goal.last
                options.append(Direction(key, datetime.fromisoformat(due) if due else None,
                                         weak, pending, similar, alternate))
            # 'spread' is opt-in by a replay harness only. mode() never reads it from a profile.
            recent = priority.recent if priority else goal.recent[-5:]
            deferred = ()
            if priority and self.policy == 'limited':
                (_, backlog, focus), _ = peers[0][3]
                if not backlog and not focus:
                    deferred = priority.deferred((r for _, _, r, _ in peers), history=self.evidence)
            chosen, reason, competing = _choose(options, recent, self.skipped, now, spread=self.policy == 'spread',
                                                deferred=deferred, space=priority is not None)
            pos, key, row, _ = peers[chosen]
            self.comparison = (peers[0][1], key, reason)
            if priority and self.policy == 'limited':
                from .scheduler_priority import ranked_window
                def select(remaining):
                    indices = [i for i, entry in enumerate(peers) if entry[0] in remaining]
                    subset = [options[i] for i in indices]
                    if len(indices) == len(peers):
                        winner, offered = chosen, competing
                    else:
                        winner, _, offered = _choose(subset, recent, self.skipped, now,
                                                     deferred=deferred, space=True)
                    position, selected, candidate, _ = peers[indices[winner]]
                    def pick(gap, reductions):
                        index = _choose(subset, gap, self.skipped, now, deferred=reductions, space=True)[0]
                        return peers[indices[index]][2]
                    priority.explain(candidate, pick, recent, deferred)
                    self.offered[selected] = tuple(k for k in offered if k[0] != selected[0])
                    return position
                return ranked_window(window, stream, (p[0] for p in peers), select)
            if self.policy in ('limited', 'spread'):
                self.offered[key] = tuple(k for k in competing if k[0] != key[0])
                window.insert(peers[0][0], window.pop(pos))
        result = chain(window, stream)
        return goal.order(result, tier, peers=priority) if self.policy == 'shadow' else result
