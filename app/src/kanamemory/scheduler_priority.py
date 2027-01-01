"""Bounded preferences among comparable course peers. Never change admission or FSRS."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .arrangement.sources.recent import _observations


def ranked_window(window, stream, positions, select):
    """Ask for the best remaining peer only if the previous one did not serve.

    Positions are within the original bounded window. A failed admission
    consumes neither an answer nor a spacing turn. Unrelated slots stay put.
    """
    pending = dict.fromkeys(positions)
    eligible = frozenset(pending)
    for point, original in enumerate(window):
        if point not in eligible:
            yield original
            continue
        winner = select(pending)
        del pending[winner]
        yield window[winner]
    yield from stream


def recent_ids(history, gap):
    """Count intervening questions, including repeats. A zero gap has no lookback."""
    return history[-gap:] if gap else ()


def proximity(content_id, recent):
    """Zero outside the gap. If every word is recent, prefer the least recent."""
    return next((i for i in range(len(recent), 0, -1) if recent[i - 1] == content_id), 0)


@dataclass
class PeerPriority:
    """One breadth read. Probes and retries see the same committed answer count."""
    store: object
    goal: object
    now: datetime
    answered: int
    profile: object
    decision: tuple | None = field(default=None, init=False, repr=False, compare=False)

    def explain(self, winner, pick, recent, deferred):
        """Replay just the pure peer comparison. Record a decisive rule and both exact rows."""
        self.decision = None
        if not recent and not deferred:
            return
        base = pick((), ())
        if base is winner:
            return
        if recent:
            other = pick((), deferred) if deferred else base
            if other is not winner:
                self.decision = winner, other, 'spaced'
                return
        if deferred:
            other = pick(recent, ()) if recent else base
            if other is not winner:
                self.decision = winner, other, 'familiar'

    @staticmethod
    def matches(row, head):
        question = head.get('question') or {}
        return (head.get('type') == 'question' and not head.get('draft') and not head.get('result')
                and not head.get('input_recovery') and not question.get('guided')
                and question.get('id') == row['question_id']
                and question.get('target_id') == row['content_id']
                and question.get('ability') == row['ability'])

    @property
    def recent(self):
        return recent_ids(self.goal.recent, self.profile.same_gap)

    def _historical(self, key):
        cards = self.goal.new_cards
        return (cards is not None and key in self.goal.targets and key not in self.goal.first_units
                and key not in self.goal.revisits and key not in cards[0] and key not in cards[1])

    def deferred(self, rows, *, history=None):
        """Return directions to yield one turn, never a filter.

        Use the existing formal answer count, with an 11-position cycle coprime
        to the three/four-turn reservations. Good yields on 1/2/3 positions and
        Easy on 2/4/6. Interleave the positions to avoid a long suppressed run.
        Equal grades keep their order, even when every peer is familiar.
        """
        phase = (self.answered * 7) % 11
        level = self.profile.familiar
        if phase >= 2 * level:
            return frozenset()
        units = {}
        for row in rows:
            key = row['content_id'], row['ability']
            if self._historical(key):
                units[row['unit_id']] = key
        if not units:
            return frozenset()

        # review_window supplies primary rows newest first, including invalid
        # boundaries. Never search past a miss or withdrawal for a better grade.
        latest = {}
        if history is None:
            for event in self.store.teaching_queries.review_window(tuple(units)):
                latest.setdefault(event['unit_id'], event)
        else:
            for uid, key in units.items():
                if events := history.get(key):
                    latest[uid] = events[0]

        candidates = {}
        choices = []
        for uid, row in latest.items():
            key = units.get(uid)
            if (not key or row['unit_id'] != uid or (row['content_id'], row['ability']) != key
                    or row['rating'] not in (3, 4) or not row['revision'] or row['hinted']
                    or not row['correct'] or row['outcome'] != 'correct'):
                continue
            candidates[key] = row
            if row['kind'] == 'vocab_reading_choice':
                choices.append((row['question_id'], key[0], row['revision']))
        reports = self.store.queries.reading_reports(choices, now=self.now) if choices else {}
        deferred = set()
        for key, row in candidates.items():
            # Use the same eligibility, revision, assistance and guessing
            # checks as word_pace. A hard self-report never earns a discount.
            try:
                samples = _observations((row,), reports)
            except (TypeError, ValueError, OverflowError):
                # Missing or invalid legacy timestamps cannot support a discount.
                continue
            if not samples:
                continue
            at, grade, _ = samples[0]
            if at and at.tzinfo and at <= self.now and (
                    grade == 'easy' or (grade == 'good' and phase < level)):
                deferred.add(key)
        return frozenset(deferred)
