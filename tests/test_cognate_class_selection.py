"""WP-K2: cognate-class selection rules (design 11 section 4, S2-S4) on synthetic data only."""
import pytest

from kanamemory import learning_questions as lq
from kanamemory.intro_batch_quiz import intro_quiz_question
from kanamemory.learning_practice_policy import practice_candidates
from support.question_dependency_support import WORD_ID, word

MEANING = [{"prompt": "駅です。", "answer": "车站", "practice": {"background_ids": []}},
           {"prompt": "駅", "answer": "车站"},
           {"prompt": "駅", "answer": "车站"},
           {"prompt": "駅に行く", "answer": "车站"},
           {"prompt": "駅です", "answer": "车站", "practice": {"background_ids": ["other"]}}]
RECALL = [{"prompt": "车站", "task": "写出本课所学的单词基本形，可用本课汉字写法或假名。"},
          {"prompt": "（　）へ", "task": "本课词：去车站。"},
          {"prompt": "駅でした", "task": "标记部分的基本形是？"}]
USAGE = [{"prompt": "（　）へ行きます。", "answer": "駅"}]
TEMPLATES = {"vocab_meaning": MEANING, "vocab_recall": RECALL, "vocab_usage": USAGE}
STATION = {"id": "c1", "family": "word", "title": "駅", "reading": "えき", "meaning": "车站"}


def listed(monkeypatch, cid="c1", title="駅", reading="えき", **entry):
    monkeypatch.setattr(lq, "_SOUND_MIX", {"cognate_words": {cid: {"title": title, "reading": reading, **entry}}})


def kept(retired, kind, templates=TEMPLATES):
    return {index for index in range(len(templates[kind])) if (kind, index) not in retired}


def test_s_keeps_one_bare_meaning_task_and_recall_whose_text_does_not_show_the_form(monkeypatch):
    listed(monkeypatch, **{"class": "S"})
    retired = lq.retired_practice_variants(STATION, TEMPLATES)
    assert lq.cognate_class(STATION) == "S"
    assert kept(retired, "vocab_meaning") == {1}
    # 车站 does not show 駅 (its Chinese form is 驿): every recall task stays.
    assert kept(retired, "vocab_recall") == {0, 1, 2}
    assert kept(retired, "vocab_usage") == {0}


def test_s_without_a_bare_task_keeps_one_task_that_needs_no_other_word(monkeypatch):
    listed(monkeypatch, **{"class": "S"})
    templates = {"vocab_meaning": [MEANING[4], MEANING[3], MEANING[0]], "vocab_recall": RECALL}
    retired = lq.retired_practice_variants(STATION, templates)
    # Not the background task (index 0); the reviewed self-contained one ranks first.
    assert kept(retired, "vocab_meaning", templates) == {2}
    assert kept(retired, "vocab_recall", templates) == {0, 1, 2}


def s_recall_kept(monkeypatch, title, recall, *, group="S", cid="c9"):
    """The kept recall variants of a made-up listed word."""
    listed(monkeypatch, cid=cid, title=title, reading="よみ", **({} if group is None else {"class": group}))
    item = {"id": cid, "family": "word", "title": title, "reading": "よみ", "meaning": "义"}
    templates = {"vocab_recall": recall}
    return kept(lq.retired_practice_variants(item, templates), "vocab_recall", templates)


FREE = "写出本课所学的单词基本形，可用本课汉字写法或假名。"


@pytest.mark.parametrize("title,shown", [
    ("学校", {"prompt": "学校", "task": FREE}),                        # the same characters
    ("豪華", {"prompt": "豪华；奢华", "task": FREE}),                   # the simplified form
    ("電話", {"prompt": "（　）をかけます。", "task": "本课词：给朋友打电话。"}),  # inside a longer word, in the hint
    ("会場", {"prompt": "x", "task": FREE, "choices": ["会场", "车站"]}),  # an option shows it
    ("学校", {"prompt": "学校で勉強します。", "task": FREE}),            # the Japanese prompt shows it as written
])
def test_s_recall_is_withheld_where_the_shown_text_shows_the_written_form(monkeypatch, title, shown):
    assert s_recall_kept(monkeypatch, title, [shown]) == set()


@pytest.mark.parametrize("title,shown", [
    ("道具", {"prompt": "工具；用具", "task": FREE}),                    # another gloss
    ("場所", {"prompt": "パーティーの（　）は大学の図書館です。", "task": "本课词：派对的地点是大学图书馆。"}),
    ("戦う", {"prompt": "战斗；作战", "task": FREE}),                    # a title with kana
    ("紹介", {"prompt": "介绍", "task": FREE}),                          # the same characters, another order
])
def test_s_recall_stays_where_the_shown_text_does_not_show_the_form(monkeypatch, title, shown):
    assert s_recall_kept(monkeypatch, title, [shown]) == {0}


@pytest.mark.parametrize("title", ["働く", "弁当"])
def test_s_recall_of_a_form_without_chinese_spelling_stays_withheld(monkeypatch, title):
    # 働 is a Japanese-made character; 弁's Chinese counterpart depends on the word (fail safe).
    assert s_recall_kept(monkeypatch, title, [{"prompt": "工作", "task": FREE}]) == set()


def test_base_form_recall_stays_even_when_the_text_shows_the_form(monkeypatch):
    recall = [{"prompt": "学校でした", "task": "标记部分的基本形是？"}, {"prompt": "学校", "task": FREE}]
    assert s_recall_kept(monkeypatch, "学校", recall) == {0}


def _sister_reading_recall():
    return {
        "input_mode": "text", "strict": True, "prompt": "妹妹（比自己小的亲姐妹）",
        "task": "请用平假名写出该词的标准读音（4 个假名，注意长音）。",
        "answer": "いもうと", "accepted_answers": ["いもうと"], "choices": [],
        "feedback": "中间的「もう」含长音。",
        "practice": {
            "schema_version": 1, "task_family": "kana_reading_recall", "context_id": "sister-kana",
            "scaffold": "retrieval", "target_spans": [{"start": 0, "end": 2, "quote": "妹妹"}],
            "background_ids": [], "reviewed": True,
        },
    }


def _sister(monkeypatch, group, templates):
    identity = "word:synthetic:sister"
    listed(monkeypatch, cid=identity, title="妹", reading="いもうと", **{"class": group})
    return {
        "id": identity, "family": "word", "title": "妹", "reading": "いもうと",
        "meaning": "妹妹", "revision": "1", "abilities": ["use"],
        "instruction": {"rule": "指自己的妹妹。", "example": "妹は高校生です。"},
        "question_templates": {"vocab_recall": templates},
    }


def test_only_explicit_reading_recall_can_replay_the_written_kana(monkeypatch):
    from kanamemory.question_support import entered_reading_utterance
    from kanamemory.course_line.reading_recheck import recall_segment

    item = _sister(monkeypatch, "S", [_sister_reading_recall()])
    q = lq.build_learning_question(item, "vocab_recall", variant=0)
    result = dict(correct=False, outcome="incorrect", answered_text="いもと")
    standard = item["reading"]
    assert entered_reading_utterance(q, result, standard=standard) == "いもと"
    check = recall_segment(q, result, standard)
    assert check.sentence == "い（　）と" and set(check.options) == {"も", "もう"} and check.answer == "もう"
    assert check.solution == "いもうと"
    assert recall_segment(dict(q, id=""), result, standard) is None
    assert recall_segment(q, dict(result, answered_text="あもいと"), standard) is None
    assert recall_segment(q, result, "いもと") is None
    assert not entered_reading_utterance(q, result)
    assert not entered_reading_utterance(q, result, standard="いもと")
    for change in (dict(ability="reading"), dict(accepted_answers=[standard, "妹"]), dict(choices=["妹"]),
                   dict(strict=False), dict(guided=True), dict(practice=None), dict(answer="妹"),
                   dict(practice=dict(q["practice"], scaffold="cued")),
                   dict(practice=dict(q["practice"], reviewed=False)),
                   dict(practice=dict(q["practice"], task_family="expression_recall"))):
        assert not entered_reading_utterance(dict(q, **change), result, standard=standard)
        assert recall_segment(dict(q, **change), result, standard) is None
    for change in (dict(correct=None), dict(reading_correct=True), dict(answered_text="妹"),
                   dict(answered_text="イモウト"), dict(error_category="spelling"),
                   dict(presentation={"translation_opened": True}), dict(assisted=True)):
        assert not entered_reading_utterance(q, dict(result, **change), standard=standard)
        assert recall_segment(q, dict(result, **change), standard) is None


@pytest.mark.parametrize("group", ["S", "P"])
def test_reviewed_kana_reading_stays_even_when_the_cognate_is_in_the_prompt(monkeypatch, group):
    from kanamemory import question_readings
    from kanamemory.question_instruction_ui import instruction_view
    from kanamemory.question_support import prompt_support

    ordinary = dict(_sister_reading_recall(), answer="妹", accepted_answers=["妹", "いもうと"])
    ordinary.pop("practice")
    explicit = _sister_reading_recall()
    item = _sister(monkeypatch, group, [ordinary, explicit])
    assert {c["variant"] for c in practice_candidates(item, ["vocab_recall"])} == {1}
    q = lq.build_learning_question(item, "vocab_recall", variant=1)
    text, _, _, _ = instruction_view(q)
    assert "平假名" in text and "注意长音" in text
    assert lq.grade_learning_answer(q, "いもうと")["status"] == "correct"
    assert lq.grade_learning_answer(q, "いもと")["status"] == "incorrect"
    assert lq.grade_learning_answer(q, "妹")["status"] == "incorrect"
    legacy = lq.build_learning_question(item, "vocab_recall", variant=0)
    assert legacy["prompt"] == ordinary["prompt"]
    assert lq.grade_learning_answer(legacy, "妹")["status"] == "correct"

    # A reviewed reading of the character in the prompt remains hidden.
    monkeypatch.setattr(question_readings, "_active", lambda: True)
    monkeypatch.setattr(question_readings, "question_entry", lambda _: {
        "ids": [item["id"]], "fields": {"prompt": (q["prompt"], [(0, 1, "いもうと", 0)])},
    })
    plan = prompt_support(q, {"furigana": True, "number": True}, known_ids=set())
    assert plan["audio_text"] is None and not plan["furigana_visible"] and not plan["accent_visible"]
    assert "いもうと" not in str(plan["segments"])


@pytest.mark.parametrize("change", [
    {"task": "看着「イ・モ・ウ・ト」填入平假名。"},
    {"hint": "い、も、う、と"},
    {"context_hint": "答案是いもうと。"},
    {"audio_text": "いもうと"},
    {"optional_audio_text": "いもうと"},
    {"answer": "妹"},
    {"accepted_answers": ["いもうと", "妹"]},
    {"accepted_answers": ["いもと", "いもうと"]},
    {"strict": False},
])
def test_kana_reading_mark_cannot_exempt_copying_or_a_written_form_answer(monkeypatch, change):
    raw = {**_sister_reading_recall(), **change}
    item = _sister(monkeypatch, "S", [raw])
    assert ("vocab_recall", 0) in lq.retired_practice_variants(item, item["question_templates"])


def test_unreviewed_or_unmarked_recall_does_not_gain_the_exemption(monkeypatch):
    unreviewed = _sister_reading_recall()
    unreviewed["practice"]["reviewed"] = False
    unmarked = _sister_reading_recall()
    unmarked["practice"]["task_family"] = "word_form_recall"
    unmarked["practice"]["reviewed"] = True
    item = _sister(monkeypatch, "S", [unreviewed, unmarked])
    assert lq.retired_practice_variants(item, item["question_templates"]) == {
        ("vocab_recall", 0), ("vocab_recall", 1)}


def test_exact_retirement_and_mixed_overlay_still_remove_marked_reading(monkeypatch):
    from kanamemory.material_review import item_fingerprint

    raw = _sister_reading_recall()
    item = _sister(monkeypatch, "S", [raw])
    templates = item["question_templates"]
    with monkeypatch.context() as scoped:
        scoped.setattr(lq.answer_source, "template_row", lambda *_: {"accepted": ["妹"]})
        assert not kept(lq.retired_practice_variants(item, templates), "vocab_recall", templates)
    monkeypatch.setattr(lq, "_PRACTICE", {"template_retirements": {
        item["id"]: {item_fingerprint(item): {"vocab_recall": [lq.template_fingerprint(raw)]}},
    }})
    assert not kept(lq.retired_practice_variants(item, templates), "vocab_recall", templates)
    assert lq.build_learning_question(item, "vocab_recall", variant=0)["answer"] == "いもうと"


def test_p_and_classless_words_keep_their_recall_rules(monkeypatch):
    other_gloss = [{"prompt": "工具；用具", "task": FREE}, {"prompt": "道具でした", "task": "标记部分的基本形是？"}]
    # P: the previous rule (every recall task but base-form recall), whatever the text shows.
    assert s_recall_kept(monkeypatch, "道具", other_gloss, group="P") == {1}
    # A word that is not listed has no class: nothing is withheld.
    listed(monkeypatch, cid="other")
    item = {"id": "c9", "family": "word", "title": "学校", "reading": "よみ"}
    recall = [{"prompt": "学校", "task": FREE}]
    assert lq.cognate_class(item) is None
    assert lq.retired_practice_variants(item, {"vocab_recall": recall}) == frozenset()


def test_shown_text_takes_the_prompt_task_and_options():
    raw = {"prompt": "p", "task": "本课词：t", "choices": ["a", "b"], "answer": "学校", "feedback": "学校"}
    assert lq.shown_text(raw) == "p\n本课词：t\na\nb"
    assert lq.shown_text(None) == ""


@pytest.mark.parametrize("entry", [{"class": "P"}, {}])
def test_p_and_an_unclassified_listed_word_keep_the_previous_rule(monkeypatch, entry):
    listed(monkeypatch, **entry)
    retired = lq.retired_practice_variants(STATION, TEMPLATES)
    assert lq.cognate_class(STATION) == "P"
    # Two meaning tasks that need no other known word; the bare one is among them.
    assert kept(retired, "vocab_meaning") == {0, 1}
    assert kept(retired, "vocab_recall") == {2}


KANA_FORM = {"prompt": "えきでまちます。", "answer": "车站",
             "practice": {"task_family": lq.KANA_FORM_MEANING, "background_ids": ["w:matsu"]}}


@pytest.mark.parametrize("group,expected", [("S", {5}), ("P", {0, 5})])
def test_kana_form_meaning_tasks_stay_for_cognate_classes(monkeypatch, group, expected):
    # Design 11 S2: the word written in kana tests reading -> meaning, so the class rule
    # never retires it; with one present, an S word loses its kanji-prompt bare task
    # (a copy task) and a P word keeps a single sentence task beside it.
    listed(monkeypatch, **{"class": group})
    templates = {**TEMPLATES, "vocab_meaning": [*MEANING, KANA_FORM]}
    retired = lq.retired_practice_variants(STATION, templates)
    assert kept(retired, "vocab_meaning", templates) == expected


@pytest.mark.parametrize("group", ["D", "E"])
def test_d_and_e_retire_nothing(monkeypatch, group):
    listed(monkeypatch, **{"class": group})
    assert lq.retired_practice_variants(STATION, TEMPLATES) == frozenset()


@pytest.mark.parametrize("change", [{"title": "驛"}, {"reading": "うまや"}, {"id": "other"}, {"ai_generated": True}])
def test_an_edited_or_unlisted_word_has_no_class_and_keeps_its_bank(monkeypatch, change):
    listed(monkeypatch, **{"class": "S"})
    target = {**STATION, **change}
    assert lq.retired_practice_variants(target, TEMPLATES) == frozenset()
    if not change.get("ai_generated"):
        assert lq.cognate_class(target) is None


def test_an_unknown_class_is_an_invalid_pack(monkeypatch):
    listed(monkeypatch, **{"class": "X"})
    with pytest.raises(ValueError):
        lq.retired_practice_variants(STATION, TEMPLATES)


def test_selection_follows_the_class_and_retired_tasks_still_rebuild(monkeypatch):
    item = word()
    listed(monkeypatch, cid=WORD_ID, title=item["title"], reading=item["reading"], **{"class": "S"})

    def meaning_variants():
        return {c["variant"] for c in practice_candidates(item, ["vocab_meaning"]) if c["kind"] == "vocab_meaning"}
    # The word alone stays; its sentence task leaves future selection only.
    assert meaning_variants() == {0}
    rebuilt = lq.build_learning_question(item, "vocab_meaning", variant=1)
    assert rebuilt["prompt"] == item["question_templates"]["vocab_meaning"][1]["prompt"]
    # P keeps the first-ranked and the first bare task; here (no practice blocks) they coincide.
    listed(monkeypatch, cid=WORD_ID, title=item["title"], reading=item["reading"], **{"class": "P"})
    assert meaning_variants() == {0}
    listed(monkeypatch, cid=WORD_ID, title=item["title"], reading=item["reading"], **{"class": "D"})
    assert meaning_variants() == {0, 1}


def test_the_batch_quiz_of_an_s_word_is_its_bare_task(monkeypatch):
    item = {**word(), "enrolled_abilities": ["understanding", "use"]}
    kinds = ["vocab_meaning", "vocab_usage"]
    # The quiz prefers the second variant (the sentence task) ...
    assert intro_quiz_question(item, kinds, known_background_ids=set())["variant"] == 1
    listed(monkeypatch, cid=WORD_ID, title=item["title"], reading=item["reading"], **{"class": "S"})
    # ... but an S word's sentence task is retired: the bare word is asked instead.
    question = intro_quiz_question(item, kinds, known_background_ids=set())
    assert (question["kind"], question["variant"], question["prompt"]) == ("vocab_meaning", 0, item["title"])
