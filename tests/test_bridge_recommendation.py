"""Synthetic reading and listening evidence for the same grammar unit."""
import sys
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory import bridge_tasks as bridge


COMMON = dict(target="grammar:test", ability="understanding", facet="meaning", background=[])
READ = dict(COMMON, kind="grammar_meaning", variant=9, scaffold="recognition", holdout=True)
HEAR = dict(COMMON, id="reserved", lines=["reserved"], options=["a", "b"], mode="choice", holdout=True)
CLIPS = [dict(HEAR, id=name, lines=[name], mode=mode, holdout=False)
         for name, mode in (("first", "choice"), ("second", "choice"), ("order", "order"))]


def answer(audio, index, **changes):
    row = CLIPS[index] if audio else dict(READ, variant=index, holdout=False)
    q = dict(bridge.tags(row), target_id=COMMON["target"], revision="r", ability="understanding",
             input_mode="choice", requires_audio=audio, id=f"answer-{audio}-{index}")
    if audio:
        q.update(kind="grammar_audio_meaning", bridge_key="bridge1/" + row["id"], audio_text=row["lines"][0])
    else:
        q.update(kind=READ["kind"], variant=index, prompt=f"text-{index}")
    event = dict(question=q, role="primary", scheduled=True, outcome="correct", assisted=False,
                 audio_used=audio, bridge_plays=int(audio), options_before_audio=False)
    event.update(changes)
    return event


def suggestions(events):
    return tuple(bridge.eligible(row, set(), events, "r") for row in (READ, HEAR))


class BridgeRecommendationTests(unittest.TestCase):
    def test_only_supported_direction_advances_and_viewing_is_read_only(self):
        for audio in (False, True):
            with self.subTest(audio=audio):
                events = [answer(audio, 0), answer(audio, 1)]
                before = deepcopy(events)
                for _ in range(2):
                    self.assertEqual(suggestions(events), (not audio, audio))
                self.assertEqual(events, before)
                events.extend([answer(not audio, 0), answer(not audio, 1)])
                self.assertEqual(suggestions(events), (True, True))
                events.append(answer(audio, 0, outcome="incorrect"))
                self.assertEqual(suggestions(events), (audio, not audio))

    def test_mixed_single_answers_do_not_combine(self):
        self.assertEqual(suggestions([answer(True, 0), answer(False, 1)]), (False, False))

    def test_no_credit_for_a_non_independent_second_result(self):
        for change in (dict(outcome="incorrect"), dict(assisted=True), dict(hinted=True),
                       dict(scheduled=False), dict(audio_used=False), dict(outcome=None)):
            with self.subTest(change=change):
                events = [answer(True, 0), answer(True, 1, **change)]
                self.assertEqual(suggestions(events), (False, False))

    def test_order_recommendation_tracks_listening_alone(self):
        events = [answer(True, 0)]

        def mode():
            return bridge.select(CLIPS, set(), events, "r")["mode"]

        self.assertEqual(mode(), "choice")
        events.append(answer(True, 1))
        self.assertEqual(mode(), "order")
        events.append(answer(False, 1, outcome="incorrect"))
        self.assertEqual(mode(), "order")
        events.append(answer(True, 0, outcome="incorrect"))
        self.assertEqual(mode(), "choice")
        self.assertEqual(bridge.select(CLIPS[2:], set(), [], "r")["mode"], "order")

    def test_listening_variant_without_clip_lines_uses_audio_evidence(self):
        variant = dict(READ, kind="grammar_audio_meaning")
        for audio in (False, True):
            events = [answer(audio, 0), answer(audio, 1)]
            self.assertEqual(bridge.eligible(variant, set(), events, "r"), audio)

    def test_self_rating_cannot_replace_an_answer(self):
        for audio in (False, True):
            events = [answer(audio, 0), answer(audio, 1, rating=4, outcome=None, correct=None)]
            self.assertEqual(suggestions(events), (False, False))
