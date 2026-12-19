"""Rotation is a selection preference, never a new source of grades."""

import pytest

from kanamemory import practice_rotation as rotation
from kanamemory.course_line.refresh import stimulus


def event(prompt="私も行きます。", **values):
    return dict({"question": {"prompt": prompt, "answer": "行きます", "ability": "application"},
                 "assisted": False, "correct": True, "outcome": "correct", "rating": 3}, **values)


@pytest.mark.parametrize("interruption", [
    {"rating": 1}, {"rating": 2}, {"assisted": True}, {"reading_uncertain": True},
    {"translation_opened": True}, {"audio_used": True}, {"outcome": "revealed"},
    {"correct": False, "outcome": "incorrect"},
])
def test_queue_and_unassisted_recognition_are_distinct(interruption):
    q = event()["question"]
    key = rotation.visible(q)
    state = {"refresh_recent": (stimulus(q),)}
    assert rotation.profile([], state)[key] == rotation.Evidence(queued=True)
    state["refresh_recent"] = (stimulus(dict(q, _was_presented=True)),)
    assert rotation.profile([], state)[key] == rotation.Evidence(queued=True, presented=True)
    assert rotation.profile([event()] * 3, state)[key].fluent
    history = [event(), event(**interruption), event()]
    assert rotation.profile(history, state)[key].independent == 1


def test_audio_and_option_shuffle():
    q = dict(prompt="听句", answer="哥哥", requires_audio=True, audio_text="お兄ちゃん")
    assert rotation.visible(q) == rotation.visible(dict(q, choices=["弟弟", "哥哥"]))
    assert rotation.visible(q) != rotation.visible(dict(q, audio_text="お兄ちゃん、おはよう。"))


def test_only_diagnose_unambiguous_ending_contrasts():
    q = {"answer": "読みませんでした。", "ability": "application"}
    assert rotation.missed_ending(q, "読みました") == "ませんでした"
    for no in ("書きました", "よみました", "", None, "読みませんでした"):
        assert rotation.missed_ending(q, no) is None
    usage = dict(q, ability="use", accepted_answers=["読みませんでした", "よみませんでした"])
    assert rotation.missed_ending(usage, "よみました") == "ませんでした"
    assert rotation.missed_ending(usage, "いきました") is None
    miss = event(outcome="incorrect", correct=False, missed_ending="ます")
    assert rotation.recent_miss([miss, event(assisted=True)]) == "ます"
    assert rotation.recent_miss([miss, event()]) is None
    assert rotation.recent_miss([miss] + [event(rating=2)] * 4) is None


def test_cross_ability_window_and_unknown_dates():
    rows = [event(occurred_at_utc="2026-01-01T00:00:00Z")]
    rows.extend(event(occurred_at_utc=f"2026-01-02T0{hour}:00:00Z") for hour in range(4))
    assert list(rotation.recent_scene_rows(rows)) == rows[-1:-4:-1]
    assert list(rotation.recent_scene_rows([rows[0], rows[-1], {}])) == [{}, rows[-1]]


def test_peer_must_preserve_the_check():
    def peer(prompt, answer="行きます", **kwargs):
        return dict({"sentence_source": {"prompt": prompt, "answer": answer}, "stage": 1,
                     "kind": "grammar_transform", "input_mode": "text", "load_band": 1,
                     "family": "form_transformation"}, **kwargs)

    chosen = peer("私も行きます。")
    def select(*others):
        return rotation.vary(list(enumerate((chosen, *others))), 0, chosen, ability="application",
                             assessed=[event(outcome="incorrect", missed_ending="ます", correct=False)],
                             state={"refresh_recent": (stimulus(chosen["sentence_source"]),)},
                             recent=set(), seen=set(), protected=set(), desired=1, support=True,
                             rank=lambda c, i: i)[0]
    bad = [peer("X", stage=2), peer("Y", "見ません"), peer("Z", input_mode="choice"),
           peer("A", load_band=2), peer("B", stem_gloss=True)]
    assert select(*bad) == 0
    assert select(*bad, peer("本を見る。", "見ます")) == 6
