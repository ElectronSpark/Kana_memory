"""Real route projection, UI previews, independent branches and historical settings."""
from dataclasses import asdict
from types import SimpleNamespace

from kanamemory.free_drill import extensions, guide, te_ta
from kanamemory.predicate_drill import progress
from kanamemory.spelling_input import KEYBOARD
from kanamemory.verb_drill import mastery, route, track, lesson_ui
from kanamemory.verb_drill.forms import LABELS, Verb, variants


def test_index_and_prerequisites():
    keys = [s for _, steps in route.STAGES for s in steps]
    assert len(keys) == len(route.POSITION) == 128
    assert set(route.chapters("verb")) == LABELS.keys()
    for branch in progress.BRANCHES:
        assert set(route.chapters(branch)) == progress.lessons(branch).keys()
    assert {s.focus for s in keys if s.focus} == extensions.LABELS.keys()
    assert all(s.title for s in keys)
    assert len(guide.ORDER) == 15 and set(guide.ORDER) == guide.LESSONS.keys()
    for key in LABELS:
        title, page = lesson_ui.topic(key)
        assert title in guide.LESSONS
        assert page < (len(guide.LESSONS[title]) or 3)

    def v(k):
        return keys.index(route.Step("verb", k))

    assert v("masu") < v("base") and v("ta") == v("te") + 1
    assert v("passive") < v("causative") < v("causative_passive") < keys.index(
        route.Step("auxiliary", topic="layers"))
    for full, short in (("iru", "ongoing"), ("shimau", "finish"), ("oku", "prepare")):
        assert keys.index(route.Step("free", focus=full)) < keys.index(route.Step("contraction", topic=short))
    for branch in progress.BRANCHES:
        start = keys.index(route.Step(branch, "19"))
        assert all(keys.index(s) > start for s in keys if s.focus.startswith(branch + "_"))


def test_topic_recommendation_and_legacy_progress():
    data = mastery.empty()
    data["rules"]["contraction|shorten|finish|む|text"] = asdict(
        mastery.Evidence(day=4, mode=KEYBOARD, attempts=1, errors=1, last_error="unknown"))
    mastery.validate(data)
    item = track.entry(track.empty(), "masu")
    item["words"] = ["読む", "話す", "泳ぐ", "食べる", "見る"]
    old = track.put(track.empty(), "masu", item)
    track.validate(old)
    store = SimpleNamespace(get_setting={track.KEY: old}.get)
    broad = mastery.Plan(data, "verb", 4, True)
    _, _, passed, seen, _ = route.inventory(store, broad)
    assert passed == {route.Step("verb", "masu")}
    assert seen == {route.Step("contraction", topic="finish")}
    assert route.catalogue(store, broad)[1].focus == "stem"
    assert route.catalogue(store, mastery.Plan(data, "verb", 4))[1] == route.Step("contraction", topic="finish")
    assert old["lessons"]["masu"] == item


def test_two_forms_only_share_the_view():
    for v, page in [(Verb("加える", "くわえる", "ichidan"), 0),
                    (Verb("帰る", "かえる", "godan"), 1), (te_ta.IKU, 2)]:
        assert lesson_ui.topic("ta", v) == lesson_ui.topic("te", v) == ("て・た形", page)
    assert [variants(te_ta.IKU, k)[0].kana for k in te_ta.STEPS] == ["いく", "いって", "いった"]
    assert track.options("te", track.Options()).targets == ("te",)
    assert track.options("ta", track.Options()).targets == ("ta",)
    assert {f.written for f in variants(Verb("する", "する", "suru"), "imperative")} == {"しろ", "せよ"}
    assert {f.written for f in variants(Verb("読む", "よむ", "godan"), "causative_passive")} == {
        "読ませられる", "読まされる"}
