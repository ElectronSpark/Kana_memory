"""One sentence per lesson: the course planner prefers a question whose sentence the learner has not met.

question_sentences defines a question's sentence units; select_practice_plan ranks a candidate showing a
sentence another question of the lesson already showed after one showing none, below the criteria that
decide which kind of task is due and above those that only spread repetition; course_planning reads what
was met (every ability's history, the queued questions of other abilities, the plans of the same pass).
"""
from types import SimpleNamespace

import pytest

from kanamemory.course_planning import iter_question_plans, lesson_sentences_reader
from kanamemory.domain import StudyStore
from kanamemory.learning_practice_policy import met_sentences, select_practice_plan
from kanamemory.learning_store import LearningStore
from kanamemory.question_sentences import question_sentences
from support.learning_store_fixtures import START

CID = "grammar:sentence-test"
S0, S1, S2, S3 = "駅で友達を待っています", "本を毎日読んでいます", "公園で犬が走っています", "部屋で音楽を聞いています"


# --- the sentence units --------------------------------------------------------------------------------------

def test_answer_kinds_use_the_answer():
    for kind in ("targeted_correction", "grammar_reorder", "controlled_sentence_production"):
        units = question_sentences(kind, {"prompt": "駅で友達を待ちています。", "answer": "駅で友達を待っています。"})
        assert units == frozenset({S0}), kind
    assert isinstance(units, frozenset)


def test_first_gap_is_filled_with_the_answer():
    assert question_sentences("grammar_cloze", {"prompt": "駅で友達を待って（　）。", "answer": "います"}) == {S0}
    assert question_sentences("grammar_cloze", {"prompt": "駅で友達を待って( )。", "answer": "います"}) == {S0}
    # Only the first gap: the second stays a gap, and its brackets are dropped.
    assert question_sentences("grammar_cloze", {"prompt": "駅で（ ）を待って（ ）。", "answer": "友達"}) == {
        "駅で友達を待って"}


def test_prompt_without_gap_is_the_sentence():
    assert question_sentences("grammar_meaning", {"prompt": "駅で友達を待っています。", "answer": "正在等"}) == {S0}
    assert question_sentences("grammar_meaning", {"prompt": None, "answer": "x"}) == frozenset()


def test_lines_labels_splitting_and_dropped_characters():
    prompt = "Ａさん：駅で友達を待っています！\n店員: 本を、毎日「読んで」います[注]か？短い。"
    assert question_sentences("grammar_meaning", {"prompt": prompt, "answer": ""}) == {S0, "本を毎日読んでいますか"}
    # A part shorter than six characters is no unit; a label longer than four characters is kept.
    assert question_sentences("grammar_meaning", {"prompt": "はい。そうです。", "answer": ""}) == frozenset()
    assert question_sentences("grammar_meaning", {"prompt": "お店の人たち：はい", "answer": ""}) == {"お店の人たちはい"}


def test_met_sentences_keeps_the_fingerprints_that_showed_each_unit():
    a = {"kind": "grammar_meaning", "prompt": S0 + "。", "answer": "a"}
    b = {"kind": "grammar_cloze", "prompt": "駅で友達を待って（ ）。", "answer": "います"}
    met = met_sentences([a, b, {"prompt": "no kind"}, None])
    assert set(met) == {S0} and len(met[S0]) == 2


# --- selection through the course planner ---------------------------------------------------------------------

def template(sentence, context, *, family="choose_context", gap=False):
    prompt = sentence.replace("います", "（ ）") + "。" if gap else sentence + "。"
    return {"prompt": prompt, "answer": "います" if gap else "意味", "task": "選んでください", "feedback": "〜ています：正在做。",
            "choices": ["います", "いました"] if gap else ["意味", "別"], "input_mode": "choice",
            "practice": {"schema_version": 1, "task_family": family, "context_id": context,
                         "scaffold": "recognition", "target_spans": [{"start": 0, "end": 1, "quote": prompt[0]}],
                         "background_ids": [], "reviewed": True}}


def lesson(meaning=(S0,), cloze=(S0, S1)):
    return {"id": CID, "revision": "v1", "family": "grammar", "abilities": ["understanding", "application"],
            "instruction": {"title": "〜ている", "meaning": "正在做", "rule": "て形＋います"},
            "question_templates": {
                "grammar_meaning": [template(s, f"m{n}") for n, s in enumerate(meaning)],
                "grammar_cloze": [template(s, f"c{n}", gap=True) for n, s in enumerate(cloze)]}}


def seen(item, kind, variant, ability):
    q = dict(item["question_templates"][kind][variant], kind=kind, target_id=item["id"], revision=item["revision"],
             ability=ability, variant=variant)
    return {"question": q, "correct": True, "assisted": False, "outcome": "correct", "scheduled": True,
            "role": "primary"}


class Reader:
    """A stub planner reader that counts its reads."""

    def __init__(self, item, *, pending=(), histories=None, queued=None):
        self.item, self.pending, self.histories = item, set(pending), histories or {}
        self.queued = queued
        self.reads = []
        self.queries = SimpleNamespace(pending_abilities=lambda cid: set(self.pending),
                                       instruction_ready_ids=lambda: {item["id"]})

    def get_unit(self, cid, ability):
        return {"attempt_count": 0}

    def practice_history(self, cid, ability):
        self.reads.append(("history", ability))
        return list(self.histories.get(ability, ()))

    def queued_questions(self, cid):
        self.reads.append(("queued", cid))
        return list(self.queued or ())


def plan(item, reader, **kwargs):
    return [(p.question["ability"], p.question["kind"], p.question["variant"]) for p in iter_question_plans(
        item, enabled_kinds=list(item["question_templates"]), queries=reader.queries, learning_store=reader,
        system_japanese_input=False, **kwargs)]


def test_heard_sentences_use_older_reading_exposures_once_per_pass_and_refresh_on_replanning():
    import json
    from kanamemory.course_planning import PassFacts

    kind = "listening_comprehension"
    def sound(text):
        return dict(prompt="音声", task="听句选义", answer="票", choices=["票", "邮票"],
                    audio_text=text, feedback="说明")

    item = dict(id="word:ticket", revision="1", family="word", title="切符", reading="きっぷ",
                abilities=["listening"], instruction={"rule": "名词", "example": "切符"}, meaning="票",
                question_templates={kind: [sound(S0), sound(S1)]})
    reader = Reader(item)
    calls = []
    def sources():
        calls.append(1)
        for i in range(40):
            yield dict(source="question", content_id="grammar:other", draft_json='{"presented":true}',
                       snapshot_json=json.dumps(dict(prompt="店員：" + (S0 if i == 0 else "別の文") + "。")),
                       result_json=None)
    reader.queries.course_sentence_sources = sources
    facts = PassFacts(reader.queries)
    for _ in range(2):
        assert plan(item, reader, facts=facts) == [("listening", kind, 1)]
    assert calls == [1]
    reader.queries.course_sentence_sources = lambda: ()
    assert plan(item, reader) == [("listening", kind, 0)]


def _word_context_lesson(kind):
    reading = kind == "vocab_reading"
    ability = "reading" if reading else "use"
    word, answer = ("買った", "かった") if reading else ("かった", "買った")
    forms = []
    for i, start in enumerate(("昨日、本を", "駅で切符を", "店で野菜を")):
        meta = dict(schema_version=1, reviewed=True, context_id=f"purchase-{i}", background_ids=[],
                    task_family="contextual_reading" if reading else "contextual_orthography",
                    scaffold="retrieval" if reading else "recognition",
                    target_spans=[dict(start=len(start), end=len(start) + len(word), quote=word)])
        forms.append(dict(prompt=start + word + "。", task="标记部分怎么读？" if reading else "选出标记词的写法。",
                          input_mode="text" if reading else "choice", answer=answer, strict=True,
                          feedback="过去时", accepted_answers=[answer], choices=[] if reading else [answer, "売った"],
                          practice=meta))
    item = dict(id="word:buy", family="word", revision="v1", title="買う", reading="かう", meaning="买",
                instruction={"title": "買う", "meaning": "买"}, abilities=[ability], question_templates={kind: forms})
    return item, forms, ability


@pytest.mark.parametrize("kind", ["vocab_reading", "vocab_orthography"])
def test_marked_word_can_use_another_scene_without_switching_form_or_operation(kind):
    import json
    from kanamemory.course_planning import PassFacts
    item, forms, ability = _word_context_lesson(kind)
    previous = dict(seen(item, kind, 2, ability), rating=3)
    reader = Reader(item, histories={ability: [previous]})

    def choose():
        step, = iter_question_plans(item, enabled_kinds=[kind], queries=reader.queries, learning_store=reader,
                                    system_japanese_input=True, facts=PassFacts(reader.queries))
        return step.question

    usual = choose()
    first = usual["variant"]
    assert first in (0, 1)
    def opened(i):
        return dict(source="question", content_id="grammar:other", draft_json='{"presented":true}',
                    snapshot_json=json.dumps(dict(prompt="友人：" + forms[i]["prompt"])), result_json=None)
    reader.queries.course_sentence_sources = lambda: iter([opened(first)])
    changed = choose()
    assert changed["variant"] == 1 - first and changed["kind"] == kind
    assert changed["selection_reason"] == "word_sentence_change"
    reader.queries.course_sentence_sources = lambda: iter([opened(0), opened(1)])
    assert choose() == usual


@pytest.mark.parametrize("case", ["wrong", "reveal", "hidden", "translated", "again", "retracted",
                                  "assisted", "changed_form", "guided", "other_task", "stale", "one"])
def test_word_sentence_switch_does_not_infer_a_clean_success_or_mix_tasks(case):
    kind = "vocab_reading"
    item, forms, ability = _word_context_lesson(kind)
    previous = dict(seen(item, kind, 2, ability), rating=3)
    if case == "wrong":
        previous.update(correct=False, outcome="incorrect")
    elif case == "reveal":
        previous.update(correct=False, outcome="revealed")
    elif case == "hidden":
        previous["question"]["prompt_visible"] = False
    elif case == "translated":
        previous["translation_opened"] = True
    elif case == "again":
        previous["rating"] = 1
    elif case in ("assisted", "retracted"):
        previous[case] = True
    elif case == "guided":
        previous["question"]["guided"] = True
    elif case == "changed_form":
        previous["question"]["answer"] = "かいました"
    elif case == "other_task":
        previous["question"]["task"] = "改写这个词。"
    elif case == "stale":
        previous["question"]["revision"] = "old"
    else:
        del forms[1:]

    def unexpected():
        pytest.fail("a different scene cannot be preferred here")
    state = dict(system_japanese_input=True, explain_selection=True, met_sentences=lambda: {},
                 word_sentence_exposures=unexpected)
    result = select_practice_plan(item, ability, [kind], state, [previous])
    assert result.get("selection_reason") != "word_sentence_change"


@pytest.mark.parametrize("kind, label", [("vocab_reading", "写读音"), ("vocab_orthography", "选写法")])
def test_context_summary_compares_adjacent_same_form_after_success_without_storing_inputs(kind, label):
    import json
    from datetime import datetime, timezone
    from kanamemory.browse_bank.display import _answer_lines
    from kanamemory.browse_bank.service import _formal_answer_progress
    item, forms, ability = _word_context_lesson(kind)
    now = datetime.now(timezone.utc)

    def event(index, key, correct=True, **changes):
        q = dict(forms[index], id=key, family="word", kind=kind, target_id=item["id"],
                 revision="v1", ability=ability)
        q.update(changes)
        value = q["answer"] if correct else ("かう" if ability == "reading" else "売った")
        outcome = "correct" if correct else "incorrect"
        return dict(unit_id="u", question_id=key, occurred_at_utc=now.isoformat(), assisted=False,
                    outcome=outcome, rating=3 if correct else 1, snapshot_json=json.dumps(q),
                    result_json=json.dumps(dict(outcome=outcome, answered_text=value, presentation={})))

    def summary(*rows):
        return _formal_answer_progress(rows, datetime.date, now, item=item)["u"]

    a, b, c = event(0, "a"), event(1, "b"), event(2, "c", False)
    stats = summary(a, event(0, "copy", prompt=forms[0]["prompt"].rstrip("。")), b, c, event(0, "next"))
    assert stats["word_context"] == {label: {"原句": (1, 1), "换句": (1, 2)}}
    assert f"{label}答对后 · 同词形无提示答对 · 原句 1/1 · 换句 1/2" in _answer_lines(stats)
    assert "買った" not in str(stats) and "売った" not in str(stats) and "かう" not in str(stats)
    for filtered in (dict(stats, partial=True), dict(stats, unknown_action=True), summary(a, event(0, "same"))):
        assert not any("同词形" in s for s in _answer_lines(filtered))
    translated = json.loads(b["result_json"])
    translated["presentation"]["translation_opened"] = True
    for broken in (dict(b, assisted=True), dict(b, rating=1), dict(b, result_json=json.dumps(translated)),
                   dict(b, question_id="foreign"), event(1, "b", prompt_visible=False), event(1, "b", guided=True),
                   event(1, "b", task="另一种操作"), event(1, "b", revision="old"), event(1, "b", task=None),
                   event(1, "b", practice={}), event(1, "b", target_id="word:other")):
        assert "word_context" not in summary(a, broken, c)
    assert "word_context" not in summary(a, dict(a))


def test_first_grammar_background_uses_one_pass_and_keeps_unproven_words_eligible():
    from kanamemory.course_planning import PassFacts
    item = lesson(meaning=(S0, S1), cloze=(S2, S3))
    for pair in item["question_templates"].values():
        pair[0]["practice"]["background_ids"] = ["word:a"]
        pair[1]["practice"]["background_ids"] = ["word:b"]
    reader = Reader(item)
    reader.queries.instruction_ready_ids = lambda: {"word:a", "word:b", CID}
    calls = []
    def answers(words):
        calls.append(words)
        return {"word:a": {"understanding"}, "word:b": {"understanding", "reading"}}
    reader.queries.word_background_answers = answers
    facts = PassFacts(reader.queries)
    for _ in range(2):
        assert [v for _, _, v in plan(item, reader, facts=facts)] == [1, 1]
    assert calls == [{"word:a", "word:b"}]
    reader.queries.word_background_answers = lambda _: {}
    assert [v for _, _, v in plan(item, reader)] == [0, 0]
    reader.queries.word_background_answers = answers
    reader.queries.instruction_ready_ids = lambda: {"word:a", CID}
    assert [v for _, _, v in plan(item, reader)] == [0, 0]
    assert len(calls) == 1


def test_without_a_met_sentence_the_first_template_is_chosen():
    item = lesson(meaning=(S2,))
    assert plan(item, Reader(item, pending={"understanding"})) == [("application", "grammar_cloze", 0)]


def test_met_through_another_abilitys_history():
    item = lesson()
    reader = Reader(item, pending={"understanding"},
                    histories={"understanding": [seen(item, "grammar_meaning", 0, "understanding")]})
    assert plan(item, reader) == [("application", "grammar_cloze", 1)]
    # The planned ability's history is read once and reused; the other ability's once, for the sentences.
    assert sorted(r for r in reader.reads if r[0] == "history") == [("history", "application"),
                                                                     ("history", "understanding")]


def test_met_through_a_queued_question():
    item = lesson()
    queued = [("understanding", dict(item["question_templates"]["grammar_meaning"][0], kind="grammar_meaning"))]
    reader = Reader(item, pending={"understanding"}, queued=queued)
    assert plan(item, reader) == [("application", "grammar_cloze", 1)]
    assert reader.reads.count(("queued", CID)) == 1


def test_met_through_an_earlier_plan_of_the_same_pass():
    item = lesson()
    reader = Reader(item)
    assert plan(item, reader) == [("understanding", "grammar_meaning", 0), ("application", "grammar_cloze", 1)]
    # Nothing is queued in this pass's lesson: the queued questions are not read.
    assert ("queued", CID) not in reader.reads


def test_when_every_candidate_shares_a_met_sentence_todays_choice_stays():
    item = lesson(cloze=(S0, S0))
    item["question_templates"]["grammar_cloze"][1]["prompt"] = "駅で友達を待って（ ）。"   # same sentence, other text
    history = {"understanding": [seen(item, "grammar_meaning", 0, "understanding")]}
    assert plan(item, Reader(item, pending={"understanding"}, histories=history)) == [
        ("application", "grammar_cloze", 0)]
    assert plan(item, Reader(item, pending={"understanding"})) == [("application", "grammar_cloze", 0)]


def test_a_templates_own_earlier_exposure_is_not_another_question():
    # Repetition of the same template is ordered by the existing spread criteria, not by this one.
    item = lesson(meaning=(S2,), cloze=(S0, S1))
    history = {"application": [seen(item, "grammar_cloze", 1, "application")]}
    reader = Reader(item, pending={"understanding"}, histories=history)
    expected = select_practice_plan(item, "application", ["grammar_cloze"], {"attempt_count": 0},
                                    history["application"])
    assert plan(item, reader) == [("application", "grammar_cloze", expected["variant"])]


def test_the_consolidation_decks_avoid_still_holds():
    item = lesson()
    history = {"understanding": [seen(item, "grammar_meaning", 0, "understanding")]}
    reader = Reader(item, pending={"understanding"}, histories=history)
    assert plan(item, reader, avoid_templates={"application": ("grammar_cloze", 1)}) == [
        ("application", "grammar_cloze", 0)]


def test_a_single_candidate_reads_nothing_for_the_sentences():
    item = lesson(cloze=(S0,))
    reader = Reader(item, pending={"understanding"}, queued=[("understanding", {"kind": "grammar_meaning"})])
    assert plan(item, reader) == [("application", "grammar_cloze", 0)]
    assert reader.reads == [("history", "application")]


def test_a_pass_over_three_abilities_picks_three_sentences():
    sentences = [S0 + "。", S1 + "。", S2 + "。"]

    def word(prompt, answer):
        return {"prompt": prompt, "answer": answer, "choices": [answer, "別"], "input_mode": "choice"}
    item = {"id": "word:sentence-test", "family": "word", "revision": "v1", "title": "待つ", "reading": "まつ",
            "meaning": "等", "abilities": ["understanding", "use", "reading"],
            "question_templates": {
                "vocab_meaning": [word(s, "等") for s in sentences],
                "vocab_usage": [word(s, "待") for s in sentences],
                "vocab_reading": [word(s, "ま") for s in sentences]}}
    chosen = plan(item, Reader(item))
    assert [ability for ability, _, _ in chosen] == ["understanding", "use", "reading"]
    assert sorted(variant for _, _, variant in chosen) == [0, 1, 2]


# --- the earlier criteria still win ---------------------------------------------------------------------------

def select(item, kind_list, history, met_questions, **state):
    state = {"met_sentences": lambda: met_sentences(met_questions), **state}
    return select_practice_plan(item, "application", kind_list, state, history)


def other(sentence):
    return {"kind": "grammar_meaning", "prompt": sentence + "。", "answer": "意味"}


def cloze_lesson(rows):
    item = lesson()
    item["question_templates"] = {"grammar_cloze": [template(s, c, family=f, gap=True) for s, c, f in rows]}
    return item


def test_support_still_wins():
    item = lesson()
    item["question_templates"] = {
        "grammar_cloze": [template(S0, "c0", gap=True)],
        "grammar_transform": [dict(template(S1, "t1"), input_mode="text", choices=[],
                                   answer="いみ", accepted_answers=["いみ"], practice=dict(template(S1, "t1")["practice"],
                                                                         scaffold="cued", task_family="transform")),
                              dict(template(S2, "t2"), input_mode="text", choices=[],
                                   answer="いみ", accepted_answers=["いみ"], practice=dict(template(S2, "t2")["practice"],
                                                                         scaffold="cued", task_family="transform"))]}
    failed = dict(seen(item, "grammar_transform", 1, "application"), correct=False, outcome="incorrect")
    kinds = ["grammar_cloze", "grammar_transform"]
    # After a failed cued task the recognition task comes first, though its sentence was met elsewhere.
    assert select(item, kinds, [failed], [other(S0)], attempt_count=1)["kind"] == "grammar_cloze"


def test_coverage_still_wins():
    item = cloze_lesson([(S0, "c0", "fill"), (S1, "c1", "fill"), (S2, "c2", "contrast")])
    history = [seen(item, "grammar_cloze", 0, "application")] * 3
    met = [other(S2)]
    # The coverage slot (every fourth completion) takes the unused family, though its sentence was met.
    assert select(item, ["grammar_cloze"], history, met, attempt_count=3)["variant"] == 2
    # Outside it the new criterion comes before the family spread, which alone would take the unused family.
    assert select(item, ["grammar_cloze"], history, met, attempt_count=2)["variant"] == 1
    assert select(item, ["grammar_cloze"], history, [], attempt_count=2)["variant"] == 2


def test_recent_context_still_wins():
    item = cloze_lesson([(S0, "c0", "fill"), (S1, "c0", "fill"), (S2, "c2", "fill")])
    history = [seen(item, "grammar_cloze", 0, "application")]
    # S1 shares the context of the last attempt; S2 has a fresh context but its sentence was met elsewhere.
    assert select(item, ["grammar_cloze"], history, [other(S2)], attempt_count=2)["variant"] == 2
    assert select(item, ["grammar_cloze"], history, [other(S1)], attempt_count=2)["variant"] == 2


def test_targeted_follow_up_still_wins():
    item = cloze_lesson([(S0, "c0", "fill"), (S1, "c1", "contrast"), (S2, "c2", "fill"), (S3, "c3", "contrast")])
    history = [dict(seen(item, "grammar_cloze", 1, "application"), correct=False, outcome="incorrect"),
               seen(item, "grammar_cloze", 0, "application")]
    # The targeted slot follows the failed family with a changed example, though its sentence was met.
    assert select(item, ["grammar_cloze"], history, [other(S3)], attempt_count=5)["variant"] == 3
    # Outside the slot the fresh task without a met sentence comes first.
    assert select(item, ["grammar_cloze"], history, [other(S3)], attempt_count=6)["variant"] == 2


# --- the store's queued questions ------------------------------------------------------------------------------

@pytest.fixture
def learning(tmp_path):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        yield store, LearningStore(store)


def test_a_queued_question_in_the_store_takes_its_sentence(learning):
    store, learner = learning
    item = lesson()
    learner.enroll(item, now=START)
    learner.advance_instruction(CID, "intro_done", now=START)
    learner.advance_instruction(CID, "guide_correct", now=START)
    saved = learner.get_item(CID)
    kwargs = dict(enabled_kinds=["grammar_meaning", "grammar_cloze"], queries=store.queries,
                  learning_store=learner, system_japanese_input=False)
    first = next(iter(iter_question_plans(saved, **kwargs)))
    assert (first.question["ability"], first.question["variant"]) == ("understanding", 0)
    from kanamemory.learning_questions import build_learning_question
    learner.append_questions([dict(build_learning_question(saved, "grammar_meaning", variant=0),
                                   id=first.question["id"], ability="understanding")], now=START)
    assert learner.queued_questions(CID)[0][0] == "understanding"
    plans = list(iter_question_plans(learner.get_item(CID), **kwargs))
    assert [(p.question["ability"], p.question["variant"]) for p in plans] == [("application", 1)]


# --- a replacement (learning_replacement): the reader outside a planning pass ----------------------------------

def replace(item, reader, replaced, ability="application"):
    """The plan a replacement of ``replaced`` selects, with the reader the replacement path builds."""
    state = {"attempt_count": 0, "met_sentences": lesson_sentences_reader(
        item, ability, reader, pending=reader.pending, shown=[replaced])}
    return select_practice_plan(item, ability, ["grammar_cloze"], state, reader.practice_history(CID, ability))


def test_a_replacement_avoids_the_sentence_of_the_question_it_replaces():
    item = lesson(meaning=(S2,), cloze=(S0, S1))
    replaced = dict(item["question_templates"]["grammar_meaning"][0], kind="grammar_meaning",
                    prompt=S0 + "。")   # the replaced question showed S0, like cloze template 0
    assert replace(item, Reader(item, pending={"application"}), replaced)["variant"] == 1


def test_without_a_shared_sentence_the_replacement_is_todays():
    item = lesson(meaning=(S2,), cloze=(S0, S1))
    replaced = dict(item["question_templates"]["grammar_meaning"][0], kind="grammar_meaning")   # shows S2
    today = select_practice_plan(item, "application", ["grammar_cloze"], {"attempt_count": 0}, [])
    assert replace(item, Reader(item, pending={"application"}), replaced) == today and today["variant"] == 0


def test_the_replacement_reader_also_reads_the_other_abilities_history_and_queue():
    item = lesson(meaning=(S0,), cloze=(S0, S1))
    other = dict(item["question_templates"]["grammar_meaning"][0], kind="grammar_meaning")
    unrelated = {"kind": "grammar_meaning", "prompt": S3 + "。", "answer": "x"}
    queued = Reader(item, pending={"understanding", "application"}, queued=[("understanding", other)])
    assert replace(item, queued, unrelated)["variant"] == 1
    history = Reader(item, histories={"understanding": [seen(item, "grammar_meaning", 0, "understanding")]})
    assert replace(item, history, unrelated)["variant"] == 1
