"""A bounded native study sitting, independent of the short-lived dispatch plans.

A unit is one lesson and one ability. Replacing a question, sealing another
queue, or a newly due review cannot silently move the finish line.
"""
from dataclasses import dataclass, field
from itertools import chain, islice
import json


def slot(q):
    return q.get("target_id") or q.get("content_id"), q.get("ability")


def opening_review(head, *priorities, intent=None):
    """Use only serviceable lane heads, after the normal opening guards."""
    return (not intent and not (head and (head.get("input_recovery") or head.get("day0_practice")))
            and any(p and p[0] in (2, 3) for p in priorities))


def review_selection(head, breadth):
    """Bind the review explanation to the actual selected question."""
    priority = head.get("dispatch_priority")
    qid = (head.get("question") or {}).get("id")
    if qid and priority and priority[0] == 3 and not head.get("day0_practice"):
        return qid, "breadth_review" if breadth else "depth_review"
    return None


def review_rank(due, now, focus):
    from .arrangement.rules.recent import BACKLOG_SECONDS, FOCUS_HOURS
    return now - due < BACKLOG_SECONDS, -FOCUS_HOURS.get(focus, 0)


def protected_review(head):
    return bool(head and (head.get("word_focus") or head.get("backlog_review")
                          or head.get("bridge_reason") in ("wait", "weak")))


def action(q):
    mode = q.get("input_mode", "choice")
    return "text" if mode in ("text", "typing", "free_text") else mode


def displayed_choices(q, attempt):
    """Permute the visual buttons only. The option payload and grading stay immutable."""
    values = q.get("choices") or []
    if (attempt and not q.get("bridge_key") and len(values) > 1 and q.get("kind") in {
            "grammar_cloze", "vocab_audio_meaning", "vocab_listening", "vocab_meaning", "vocab_usage"}
            and not any(ch in str(q.get("task", "")) + str(q.get("prompt", "")) + str(q.get("feedback", ""))
                        for ch in ("①", "②", "选项A", "选项B", "第一项", "第二项", "以上"))):
        offset = attempt % len(values)
        return values[offset:] + values[:offset]
    return values


def reading_recall(q):
    return (q.get("kind") == "vocab_recall" and
            ((q.get("practice") or {}).get("task_family") == "kana_reading_recall"
             or q.get("task") in ("写出对应的日语假名读音。", "写出该词的平假名读音（只写平假名）。")))


@dataclass
class Goal:
    targets: frozenset
    modes: dict = field(default_factory=dict)
    first_units: dict = field(default_factory=dict)
    completed: set = field(default_factory=set)
    seen: set = field(default_factory=set)
    streak: int = 0
    last: str = ""
    recent: list = field(default_factory=list)
    window: object = None
    carried: tuple = (0, 0)

    def replace_question(self, prior, question):
        """Refresh only the presentation metadata. The lesson/ability target is unchanged."""
        if prior not in self.modes:
            return
        del self.modes[prior]
        self.modes[question['id']] = action(question)
        if self.window is not None:
            self.window.replace_question(prior, question)

    revisits: set = field(default_factory=set)
    new_cards: tuple | None = None
    seen_order: list = field(default_factory=list)
    sitting_id: str = ""

    def complete(self, q, *, pending_step=False):
        if q.get("guided") or q["id"] in self.seen:
            return
        self.seen.add(q["id"])
        self.seen_order.append(q["id"])
        if self.window is not None:
            self.window.shown(q)
            if not pending_step:
                self.window.complete(slot(q))
        if slot(q) in self.targets:
            if pending_step:
                self.revisits.add(slot(q))
                self.completed.discard(slot(q))
            else:
                self.revisits.discard(slot(q))
                self.completed.add(slot(q))
        op = action(q)
        self.streak = self.streak + 1 if op == self.last else 1
        self.last = op
        self.recent = [*self.recent[-9:], slot(q)[0]]

    @property
    def objectives(self):
        # Keep the persisted candidate envelope intact for old checkpoints.
        # Old reviews may fill spacing gaps without moving the finish line.
        return frozenset(self.first_units) if self.new_cards is not None and self.first_units else self.targets

    @property
    def review_only(self):
        return self.new_cards is not None and not self.first_units and not self.new_cards[0]

    @property
    def done(self):
        return self.objectives <= self.completed and not self.revisits

    def totals(self):
        prior, answers = self.carried
        objectives = self.objectives
        return prior + len(self.completed & objectives), prior + len(objectives), answers + len(self.seen)

    def caption(self):
        done, total, answers = self.totals()
        if self.review_only:
            return f"独立复习 {done} / {total} 项 · 可随时退出"
        if self.new_cards is not None and self.targets != self.objectives:
            return (f"本轮新卡已达标 {done} / {total} 张 · 穿插复习 {len(self.completed - self.objectives)} 项"
                    f" · 下轮新增 {len(self.new_cards[1])} 张")
        extra = answers - done
        return (f"本轮已完成 {done} / {total} 项"
                + (f" · 回访等 {extra} 题" if extra else "")
                + (f" · 本轮新卡 {len(self.new_cards[0])} 张 · 下轮新增 {len(self.new_cards[1])} 张"
                   if self.new_cards is not None else ""))

    def first_checks(self, *, same_gap=5, prefer=False):
        """Reserve one turn in four for an untouched dimension in this sitting."""
        if not prefer and len(self.seen) % 4 != 2:
            return ()
        pending = [(key, uid) for key, uid in self.first_units.items() if key not in self.completed and key not in self.revisits]
        from collections import Counter
        from .scheduler_priority import recent_ids
        recent = recent_ids(self.recent, same_gap)
        debt = Counter(key[0] for key, _ in pending)
        pending.sort(key=lambda pair: (pair[0][0] in recent, -debt[pair[0][0]]))
        return tuple(uid for key, uid in pending if key[0] not in recent)

    def order(self, rows, tier, *, review_rank=None, peers=None):
        """Move a comparable peer forward. The caller still applies every eligibility gate."""
        stream = iter(rows)
        window = list(islice(stream, 24))
        eligible = []
        for i, row in enumerate(window):
            key = row["content_id"], row["ability"]
            if (row["result_json"] is not None or row["draft_json"] not in ("{}", None)
                    or not row["instruction_ready"]):
                break
            if key not in self.targets or key in self.completed:
                continue
            current_tier = tier(row)
            if current_tier < 3 or key in self.revisits:
                break
            if not eligible:
                first_tier = current_tier
            if current_tier == first_tier:
                eligible.append((i, key))
        if eligible:
            from .scheduler_priority import proximity
            first = eligible[0][0]
            recent = peers.recent if peers else self.recent[-5:]
            deferred = ()
            if peers and first_tier == 3 and len(eligible) > 1:
                deferred = peers.deferred(window[i] for i, _ in eligible)

            def cost(entry):
                i, (cid, _) = entry
                mode = self.modes.get(window[i]["question_id"])
                alternate = self.streak >= 3 and mode is not None and mode != self.last
                priority = review_rank(window[i]) if first_tier == 3 and review_rank else ()
                spacing = proximity(cid, recent) if peers else cid in recent
                # A backlog or a focus review keeps its original preference.
                yield_turn = (not priority or priority == (True, 0)) and entry[1] in deferred
                return priority, spacing, yield_turn, not alternate, i

            ranked = [cost(entry) for entry in eligible]
            if peers and len(eligible) > 1:
                from .scheduler_priority import ranked_window
                def select(remaining):
                    subset = [cost for cost in ranked if cost[-1] in remaining]
                    best = min(subset)[-1]
                    def pick(gap, reductions):
                        # Keep focus, overdue and operation rank identical in both comparisons.
                        index = min((rank, distance if gap else 0, delay if reductions else False, op, i)
                                    for rank, distance, delay, op, i in subset)[-1]
                        return window[index]
                    peers.explain(window[best], pick, recent, deferred)
                    return best
                return ranked_window(window, stream, (i for i, _ in eligible), select)
            best = min(ranked)[-1]
            if best != first:
                window.insert(first, window.pop(best))
        return chain(window, stream)


def check_peer(app, head, now, read, skipped, *, after_old=False):
    """The first-check query keeps all ordinary question and prerequisite gates."""
    goal = current(app.store)
    if (not goal or not head or head.get("type") != "question" or head.get("draft") or head.get("result")
            or protected_review(head) or head.get("input_recovery")
            or slot(head.get("question") or {}) in goal.revisits):
        return None
    same_gap = 5
    if goal.new_cards is not None and app.study_arrangement().dispatcher.active():
        from .scheduler_profile import read as profile_for
        same_gap = profile_for(app.store).same_gap
    units = goal.first_checks(same_gap=same_gap, prefer=after_old)
    if not units:
        return None
    peer = app.learning_store.current(app.learning_preferences()["enabled"], now=now, fair_new=True,
                                      projection=read, first_checks=units, skip_teaching_ids=skipped)
    if (peer and peer.get("type") == "question" and not peer.get("draft") and not peer.get("result")
            and not peer.get("input_recovery") and slot(peer["question"]) in goal.first_units):
        if after_old:
            return dict(peer, scheduler_reason='old_limit')
        return peer
    return None


def current(store):
    if getattr(store, "practice_lane", "main") == "main":
        return getattr(store, "_study_goal", None)
    return None


def reset_goal(store):
    store._study_goal = None
    store._start_study_goal = False
    store._goal_opening = {}
    store._opening_question = None
    store._goal_carry = None
    store._goal_refilling = False


def disarm(app):
    store = getattr(app, "store", None)
    if getattr(store, "_study_goal", None) or getattr(store, "_start_study_goal", False):
        reset_goal(store)



def _checkpointable(goal):
    # The listen/read switch changes ordering within a normal sitting. Shadow
    # and replay windows have no authority to checkpoint their simulated runs.
    return goal.window is None or getattr(goal.window, 'policy', None) == 'limited'


def _pack_goal(goal, cards):
    """Snapshot the sitting, never a due time, choice of question or grade."""
    from hashlib import sha256
    from uuid import uuid4

    if not goal.sitting_id:
        goal.sitting_id = uuid4().hex
    body = dict(version=1, sitting=goal.sitting_id, targets=sorted(goal.targets),
                complete=sorted(goal.completed), revisits=sorted(goal.revisits),
                order=list(goal.seen_order), modes=goal.modes,
                first=list(goal.first_units.items()), last=goal.last,
                streak=goal.streak, recent=goal.recent, carried=goal.carried,
                cards=[sorted(part) for part in cards])
    # Distinguish a committed new-work boundary from an invalid completed
    # sitting. Even a round without old targets may have acquired due reviews.
    if goal.first_units and goal.new_cards is not None and goal.done:
        body["pending_review_handoff"] = True
    payload = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return dict(data=payload, digest=sha256(payload.encode()).hexdigest())


def _restore_goal(app, *, resume=False):
    """Home previews cannot generate questions, consume a boundary or write a checkpoint."""
    goal = _read_sitting(app)
    if goal is None or not goal.done:
        return goal
    if not resume or not goal.first_units:
        return None
    from .practice_round import close_new_cards
    review = _review_group(app, goal, recovering=True)
    done, total, _ = goal.totals()
    completed = f"本轮新卡已全部达标（{done}/{total}）。"
    if review is not None:
        _save_goal(app.store, review, restart=True)
        if callable(getattr(app, "alert", None)):
            app.alert(completed + f"已恢复独立复习，共 {len(review.targets)} 项，可随时退出。")
    else:
        # The app exited before it could display the normal completion
        # page. Report the finished group even if no review group remains.
        if callable(getattr(app, "alert", None)):
            app.alert(completed + "进度已保存，暂无可接续的复习。")
        close_new_cards(app.store)
    return review


def _read_sitting(app):
    from hashlib import sha256
    from .practice_round import saved_sitting
    from .bridge_dispatch import Window, mode

    store = app.store
    record = saved_sitting(store)
    if not record or not app.study_arrangement().dispatcher.active():
        return None
    policy = mode(store)
    if policy not in ('off', 'limited'):
        return None

    def pairs(values):
        result = frozenset(map(tuple, values))
        if len(result) != len(values) or not all(
                len(k) == 2 and all(isinstance(v, str) and v for v in k) for k in result):
            raise ValueError('bad unit')
        return result

    try:
        state = record['sitting']
        payload = state['data']
        if not isinstance(payload, str) or sha256(payload.encode()).hexdigest() != state['digest']:
            return None
        body = json.loads(payload)
        if body['version'] != 1 or not isinstance(body['sitting'], str) or not body['sitting']:
            return None
        targets = pairs(body['targets'])
        completed, revisits = map(pairs, (body['complete'], body['revisits']))
        first = {tuple(k): uid for k, uid in body['first']}
        cards = (pairs(record['members']), pairs(record['later']))
        seen = body['order']
        carry = tuple(body['carried'])
        transition = bool(first) and first.keys() <= completed and not revisits
        if (not targets or completed & revisits
                or (completed == targets and not (transition and body.get("pending_review_handoff") is True))
                or not completed <= targets or not revisits <= first.keys() <= targets
                or cards[0] & cards[1] or tuple(map(pairs, body['cards'])) != cards
                or not isinstance(seen, list) or not all(isinstance(q, str) and q for q in seen)
                or len(seen) != len(set(seen)) or len(carry) != 2
                or not all(type(x) is int and x >= 0 for x in (*carry, body['streak']))
                or not isinstance(body['modes'], dict) or not isinstance(body['recent'], list)
                or not isinstance(body['last'], str)):
            return None
        # The checkpoint is mode-independent. Current pending questions will
        # be reassembled after startup, so never restore a stale trial queue.
        window = Window(policy, after_restart=True) if policy == 'limited' else None
        return Goal(targets, modes=body['modes'], first_units=first, new_cards=cards, window=window,
                    completed=set(completed), revisits=set(revisits), carried=carry,
                    seen=set(seen), seen_order=seen, sitting_id=body['sitting'],
                    streak=body['streak'], last=body['last'], recent=body['recent'])
    except (KeyError, TypeError, ValueError, RecursionError):
        # A legacy or invalid checkpoint never supplies candidate eligibility.
        return None


def _opening(store):
    """Committed ratings made while the other lessons were being prepared."""
    from .practice_round import new_card_record
    record = new_card_record(store)
    if not isinstance(record, dict) or 'opening' not in record or 'sitting' in record:
        return {}, set()
    try:
        answers = {qid: tuple(key) for qid, key in record['opening']}
        fresh = set(map(tuple, record.get('fresh', [])))
        if (all(isinstance(q, str) and q and len(k) == 2
                and all(isinstance(p, str) and p for p in k) for q, k in answers.items())
                and len(answers) == len(record['opening']) and fresh <= set(answers.values())):
            for qid, key in answers.items():
                row = store._db.execute(
                    "SELECT u.content_id, u.ability FROM learning_event e "
                    "JOIN learning_unit u ON u.unit_id=e.unit_id "
                    "WHERE e.question_id=? AND e.role='primary'", (qid,)).fetchone()
                if row is None or tuple(row) != key:
                    return {}, set()
            return answers, fresh
    except (KeyError, TypeError, ValueError, RecursionError):
        pass
    return {}, set()


def _matches_checkpoint(saved, goal):
    """A variant exchange may change presentation modes without moving progress."""
    from hashlib import sha256
    state = saved['sitting']
    payload = state.get('data')
    if not isinstance(payload, str) or sha256(payload.encode()).hexdigest() != state.get('digest'):
        return False
    try:
        prior = json.loads(payload)
    except (ValueError, RecursionError):
        return False
    if not isinstance(prior, dict):
        return False
    live = json.loads(_pack_goal(goal, goal.new_cards)['data'])
    return (prior | {'modes': live['modes']}) == live


def checkpoint_rating(store, question, scheduler_state, *, fresh):
    """Stage the post-rating sitting in the caller's SQLite transaction.

    The page callback may never run. It owns the live goal, so update a
    detached copy here. A rollback must leave the UI and the ledger unchanged.
    """
    goal = current(store)
    if (goal is None and getattr(store, "_start_study_goal", False)
            and getattr(store, "_opening_question", None) == question["id"]
            and getattr(store, "practice_lane", "main") == "main" and not question.get("guided")):
        from .practice_round import _NEW_LEDGER
        answers, first = _opening(store)
        answers[question["id"]] = slot(question)
        if fresh:
            first.add(slot(question))
        record = dict(opening=list(answers.items()), fresh=sorted(first))
        store._db.execute("INSERT INTO app_setting(key,value_json) VALUES (?,?) ON CONFLICT(key) "
                          "DO UPDATE SET value_json=excluded.value_json",
                          (_NEW_LEDGER, json.dumps(record, ensure_ascii=False, allow_nan=False)))
        return
    if (goal is None or goal.new_cards is None or not _checkpointable(goal)
            or not goal.sitting_id or question.get("guided")
            or question["id"] in goal.seen or slot(question) not in goal.targets):
        return
    from dataclasses import replace
    from fsrs import State
    from .practice_round import saved_sitting, _NEW_LEDGER

    db = store._db
    if not db.in_transaction:
        raise RuntimeError("Sitting must share the rating transaction")
    saved = saved_sitting(store)
    if not saved or not _matches_checkpoint(saved, goal):
        # Never replace a checkpoint from another sitting or an older callback.
        return
    # Only the post-commit UI callback may charge the live ordering window.
    updated = replace(goal, window=None, completed=goal.completed.copy(), revisits=goal.revisits.copy(),
                      seen=goal.seen.copy(), seen_order=goal.seen_order.copy())
    pending = (slot(question) in updated.first_units
               and (scheduler_state or {}).get("state") != State.Review.value)
    updated.complete(question, pending_step=pending)
    # A crash after the last new rating but before close() must still
    # recover outstanding buffers as a review, never as a new collection.
    if updated.done and not updated.first_units:
        db.execute("DELETE FROM app_setting WHERE key=?", (_NEW_LEDGER,))
    else:
        saved['sitting'] = _pack_goal(updated, updated.new_cards)
        db.execute("UPDATE app_setting SET value_json=? WHERE key=?",
                   (json.dumps(saved, ensure_ascii=False, allow_nan=False), _NEW_LEDGER))


def _save_goal(store, goal, *, restart=False):
    if goal.new_cards is not None and _checkpointable(goal) and not goal.done:
        from .practice_round import new_card_snapshot
        goal.new_cards = new_card_snapshot(
            store, goal.new_cards[0] | goal.new_cards[1], restart=restart,
            active_members=goal.new_cards[0],
            checkpoint=lambda cards: _pack_goal(goal, cards), defer_all=goal.review_only)


def arm(app, *, carry=None):
    from .extra_practice_runtime import manages_round
    store = getattr(app, "store", None)
    if store is not None and getattr(app, "_native_ui", None) is not None and not manages_round(app):
        store._goal_opening = {}
        store._opening_question = None
        store._study_goal = None
        store._start_study_goal = True
        store._goal_carry = carry
        store._goal_refilling = carry is not None
        if carry is None:
            restored = _restore_goal(app, resume=True)
            if restored is not None:
                store._study_goal = restored
                store._start_study_goal = False
            elif app.study_arrangement().dispatcher.active():
                from .bridge_dispatch import mode
                if mode(store) in ("off", "limited"):
                    store._goal_opening, _ = _opening(store)


def opening_totals(store):
    """Committed work while the next set of question IDs is still being assembled."""
    if not getattr(store, "_start_study_goal", False) or getattr(store, "practice_lane", "main") != "main":
        return 0, 0
    done, answers = getattr(store, "_goal_carry", None) or (0, 0)
    opening = store._goal_opening
    finished = set(opening.values()) - _pending_opening(store)
    return done + len(finished), answers + len(opening)


def _pending_opening(store):
    if not getattr(store, "_goal_opening", None):
        return set()
    from fsrs import State
    _, fresh = _opening(store)
    pending = set()
    for key in fresh:
        row = store._db.execute("SELECT scheduler_state_json FROM learning_unit "
                                "WHERE content_id=? AND ability=?", key).fetchone()
        if row and (json.loads(row[0]) if row[0] else {}).get("state") != State.Review.value:
            pending.add(key)
    return pending


def _learning_step(app, key):
    """Use scheduler graduation, never the number of times a question appeared."""
    from fsrs import State
    unit = app.learning_store.get_unit(*key)
    status = ((unit or {}).get("scheduler_state") or {}).get("state")
    return status != State.Review.value


def failed_audio(store, question):
    """A failed mandatory stimulus is an exposure only, even after a cold resume."""
    if not question or not question.get("audio_text") or question.get("guided"):
        return False
    row = store._db.execute("SELECT outcome, rating FROM learning_event WHERE question_id=?",
                            (question["id"],)).fetchone()
    return bool(row and row[0] == "device_failure" and row[1] is None)


def rated(app, question):
    """Count an opening answer on commit, never just because a different card appeared."""
    if failed_audio(app.store, question):
        return False
    goal = current(app.store)
    if goal is not None:
        pending_step = (not question.get("guided") and slot(question) in goal.first_units
                        and app.study_arrangement().dispatcher.active()
                        and _learning_step(app, slot(question)))
        goal.complete(question, pending_step=pending_step)
        _save_goal(app.store, goal)
        if goal.done:
            close(app, goal)
            return True
    elif getattr(app.store, "_start_study_goal", False) and not question.get("guided") and _normal(app):
        from .day0_practice import is_day0_question
        if not is_day0_question(question):
            app.store._goal_opening[question["id"]] = slot(question)
    return False


def open_card(app, question):
    store = getattr(app, 'store', None)
    if not getattr(store, "_start_study_goal", False) or question.get("guided"):
        return
    from .day0_practice import is_day0_question
    from .extra_practice_runtime import manages_round
    from .home_runtime import _header_filter
    from .domain import _utc
    if is_day0_question(question) or manages_round(app) or getattr(store, "practice_lane", "main") != "main":
        return
    from .course_candidates import pending
    opening = store._goal_opening
    batch = pending(store)
    if batch and any(not f.done() for f in batch.lessons.values()):
        # Do not stall the editor. Link only this displayed question to a
        # possible early rating, without freezing an incomplete set of targets.
        from .bridge_dispatch import mode
        if _normal(app) and app.study_arrangement().dispatcher.active() and mode(store) in ('off', 'limited'):
            store._opening_question = question["id"]
        return
    if not opening and not getattr(store, "_goal_refilling", False):
        restored = _restore_goal(app, resume=True)
        if restored is not None:
            store._study_goal = restored
            store._start_study_goal = False
            return
    rows = []
    app.learning_store._counts(tuple(app.learning_preferences()["enabled"]), _utc(None),
                               serve=_header_filter(app), ready_rows=rows, for_goal=True)
    keys = {(r["content_id"], r["ability"]) for r in rows}
    keys.add(slot(question))
    keys.update(opening.values())
    questions = {r["question_id"]: json.loads(r["snapshot_json"]) for r in rows}
    modes = {qid: action(q) for qid, q in questions.items()}
    fresh = {(r["content_id"], r["ability"]): r["unit_id"] for r in rows if not r["review_count"]}
    ledger = None
    restart = False
    if app.study_arrangement().dispatcher.active():
        from .practice_round import new_card_record, new_card_snapshot
        # Reaching a fresh opening means that any stored sitting was rejected.
        # Its stale list of members must not defer the new set of eligible cards.
        restart = 'sitting' in (new_card_record(store) or {})
        proposed = {slot(questions[r["question_id"]]) for r in rows if not r["review_count"]}
        # A submitted, unrated first question is already displayed and is
        # therefore absent from the rows waiting to be shown. Check its unit.
        key = slot(question)
        if key not in fresh:
            unit = app.learning_store.get_unit(*key)
            if unit and not unit["review_count"]:
                fresh[key] = unit["unit_id"]
                proposed.add(key)
                modes[question["id"]] = action(question)
        if opening:
            _, first_opened = _opening(store)
            proposed.update(first_opened.intersection(opening.values()))
        ledger = new_card_snapshot(store, proposed, restart=restart, preview=True)
        from .scheduler_profile import limit_new
        ledger = limit_new(store, ledger, fresh, {slot(question), *opening.values()})
        for row in rows:
            raw = row["content_id"], row["ability"]
            if (not row["review_count"] and slot(questions[row["question_id"]]) in ledger[1]
                    and raw != slot(question) and raw not in opening.values()):
                fresh.pop(raw, None)
                keys.discard(raw)
    goal = Goal(frozenset(keys), modes, fresh, new_cards=ledger, carried=getattr(store, "_goal_carry", None) or (0, 0))
    from .bridge_dispatch import Window, mode
    policy = mode(store)
    if policy != "off":
        goal.window = Window.from_questions(policy, questions)
    goal.completed.update(opening.values())
    if opening and app.study_arrangement().dispatcher.active():
        for key in set(opening.values()) & ledger[0]:
            goal.first_units.setdefault(key, None)
            if all(key) and _learning_step(app, key):
                goal.revisits.add(key)
                goal.completed.discard(key)
    goal.seen.update(opening)
    goal.seen_order.extend(opening)
    if goal.new_cards is not None:
        goal.recent = [key[0] for key in opening.values()][-10:]
    # Shadow observations never replace a real sitting or its later group.
    _save_goal(store, goal, restart=restart)
    store._opening_question = None
    store._study_goal = goal
    store._goal_opening = {}
    store._start_study_goal = False


def update_new_cards(app, goal):
    if goal.new_cards is None:
        return
    from .domain import _utc
    from .home_runtime import _header_filter
    from .practice_round import new_card_snapshot
    rows = []
    app.learning_store._counts(tuple(app.learning_preferences()["enabled"]), _utc(None),
                               serve=_header_filter(app), ready_rows=rows, for_goal=True)
    current_keys = {slot(json.loads(r["snapshot_json"])) for r in rows if not r["review_count"]}
    if not _checkpointable(goal):
        members, later = goal.new_cards
        goal.new_cards = members, (later | current_keys) - members
        return
    goal.new_cards = new_card_snapshot(app.store, current_keys,
                                       checkpoint=lambda cards: _pack_goal(goal, cards))


def _remainder(app):
    from .home_runtime import _header_filter, home_service
    from .study_path_runtime import skipped_teaching_ids
    try:
        serve = _header_filter(app)
        with app.study_arrangement().serving(serve):
            ready, fresh = home_service(app).course_remainder(skipped_teaching_ids(app))
            return ready, fresh and not getattr(serve, "learned_only", False)
    except Exception as exc:
        # The last rating has committed. Keep an explicit retry if preview fails.
        from .diagnostic_events import record_error
        record_error("practice_rating", "read", exc)
        return None, False


def _refill(app, goal):
    """Start one new collection. Only an actual card can permit another automatic attempt."""
    from .practice_round import restart
    if goal is None:
        # Another introduction before the first formal question. Keep the
        # current opening intact, including ratings made during async work.
        app.store._goal_refilling = True
    else:
        done, _, answers = goal.totals()
        arm(app, carry=(done, answers))
    restart(app.store, lane="main")
    app.continue_study_path(_checkpoint_saved=True)


def _normal(app):
    from .extra_practice_runtime import manages_round
    store = getattr(app, "store", None)
    return (getattr(app, "_native_ui", None) is not None and store is not None
            and getattr(store, "practice_lane", "main") == "main"
            and not getattr(store, "_goal_refilling", False) and not manages_round(app))


def drained(app, due=None):
    """The queue can run dry before the first graded card, or between two goals."""
    store = getattr(app, "store", None)
    goal = current(store)
    if goal and (goal.seen or goal.new_cards is not None):
        # An unscored mandatory playback can leave the first target waiting.
        pause(app, goal, due)
        return True
    if not (getattr(store, "_start_study_goal", False) or goal) or not _normal(app):
        return False
    ready, fresh = _remainder(app)
    if fresh:
        _refill(app, goal)
        return True
    done, answers = opening_totals(store)
    if due is None and done and not _pending_opening(store):
        _finish(app, (done, done, answers), ready)
        return True
    return False


def pause(app, goal, due=None):
    """A drained dispatch batch is not the end of the sitting."""
    from datetime import datetime
    from math import ceil
    from .domain import _utc
    from .next_step.display import WAIT_PAGE
    from .extra_practice_runtime import practice_page_guard
    from .study_goal_ui import pause_rows
    if goal.done:
        return close(app, goal)
    seconds = None
    if due:
        instant = datetime.fromisoformat(due) if isinstance(due, str) else due
        seconds = max(1, ceil((instant - _utc(None)).total_seconds()))

    def resume(widget=None):
        if mounted() and current(app.store) is goal:
            from .practice_round import restart
            restart(app.store, lane="main", same_round=True)
            app.continue_study_path(widget, _checkpoint_saved=True)

    short = seconds and seconds <= 60
    if goal.new_cards is None and not goal.revisits and _normal(app) and _remainder(app)[1]:
        return _refill(app, goal)
    update_new_cards(app, goal)
    body = app.screen(WAIT_PAGE, "本轮稍候", *pause_rows(goal, seconds, resume, app.leave_learning))
    mounted = practice_page_guard(app, WAIT_PAGE, body)
    if short:
        app.arm_learning_wait(due)
    else:
        app._learning_wait_due = None


def close(app, goal):
    if current(app.store) is not goal or not goal.done:
        return
    if (goal.new_cards is not None and goal.first_units and _checkpointable(goal)
            and _normal(app) and app.study_arrangement().dispatcher.active()
            and _continue_reviews(app, goal)):
        return
    ready, fresh = _remainder(app)
    if fresh and _normal(app) and goal.new_cards is None:
        return _refill(app, goal)
    _finish(app, goal.totals(), ready)


def _continue_reviews(app, goal):
    """Cross the new-work boundary once. Retain legal buffers without promoting fresh cards."""
    from .practice_round import restart
    store = app.store
    # Leave the committed checkpoint in place until its replacement is saved.
    # If no review qualifies, _finish clears it in the usual way.
    disarm(app)
    restart(store, lane="main")
    review = _review_group(app, goal)
    if review is None:
        return False
    _save_goal(store, review, restart=True)
    store._study_goal = review
    done, total, _ = goal.totals()
    app.alert(f"本轮新卡已全部达标（{done}/{total}）。已转入独立复习，共 {len(review.targets)} 项，可随时退出。")
    app.continue_study_path(_checkpoint_saved=True)
    return True


def _review_group(app, goal, *, recovering=False):
    """Both exits from a new group use current eligibility, not a stale target list."""
    from .domain import _utc
    from .home_runtime import _header_filter
    queue = getattr(app, "_queue_missing_learning_questions", None)
    if queue is not None:
        queue()
    rows, waiting = [], []
    app.learning_store._counts(tuple(app.learning_preferences()["enabled"]), _utc(None),
                               serve=_header_filter(app), ready_rows=rows, for_goal=True,
                               waiting_reviews=waiting)
    # Keep previously admitted, unanswered reviews even when another ability
    # on the same word temporarily blocks them at the exact hand-off instant.
    remaining = goal.targets - goal.completed
    rows.extend(r for r in waiting if (r["content_id"], r["ability"]) in remaining)
    objectives = goal.objectives
    reviews = [r for r in rows if r["review_count"]
               and (r["content_id"], r["ability"]) not in objectives]
    targets = {(r["content_id"], r["ability"]) for r in reviews}
    if recovering and queue is None:
        # Some v1 clients materialise questions only after arming. Retain
        # already-admitted slots still awaiting their replacement question.
        # Membership must not make an absent or suspended capability servable.
        for key in remaining - targets:
            unit = app.learning_store.get_unit(*key)
            if unit and not unit["suspended"] and (
                    key in goal.new_cards[0] or not app.store._db.execute(
                        "SELECT 1 FROM learning_question WHERE unit_id=? AND status='pending'",
                        (unit["unit_id"],)).fetchone()):
                targets.add(key)
    if not targets:
        return None
    modes = {r["question_id"]: action(json.loads(r["snapshot_json"])) for r in reviews}
    return Goal(frozenset(targets), modes, new_cards=(frozenset(), goal.new_cards[1]))


def _finish(app, totals, ready):
    from .study_goal_ui import goal_rows
    from .practice_round import active, mark_finished
    from .extra_practice_runtime import practice_page_guard
    from .next_step.display import DONE_PAGE
    store = app.store
    from .practice_round import close_new_cards
    from .bridge_dispatch import mode
    active_goal = current(store)
    if mode(store) != "shadow" and (active_goal is None or _checkpointable(active_goal)):
        close_new_cards(store)
    disarm(app)
    mark_finished(store)

    def more(widget=None):
        if mounted() and not active(store):
            arm(app)
            app.continue_study_path(widget)

    title = "独立复习完成" if active_goal and active_goal.review_only else "本轮完成"
    body = app.screen(DONE_PAGE, title, *goal_rows(totals, ready, more, app.leave_learning))
    mounted = practice_page_guard(app, DONE_PAGE, body)
