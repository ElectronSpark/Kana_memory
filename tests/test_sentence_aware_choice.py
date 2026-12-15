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


def test_review_day_is_local_even_when_utc_has_rolled_over(tmp_path):
    with StudyStore(tmp_path / "local", time_zone="Asia/Tokyo") as store:
        later = LearningStore(store).due_on_later_day
        assert later("2031-05-04T14:59:00+00:00", "2031-05-04T15:01:00+00:00")
        assert not later("2031-05-04T23:59:00+00:00", "2031-05-05T00:01:00+00:00")
        for invalid in (None, "", "2031-05-03", "not a timestamp"):
            assert not later(invalid, "2031-05-04T15:01:00+00:00")


def test_later_day_grammar_checks_cross_course_exposures_without_losing_a_review(learning):
    import json
    from kanamemory.course_line.answer_display import practice_reason

    _, learner = learning
    item = lesson(meaning=(S0, S1, S2))
    previous = dict(seen(item, "grammar_meaning", 2, "understanding"),
                    rating=3, occurred_at_utc="2031-04-04T22:00:00+00:00")
    history = [previous]
    reader = Reader(item, histories={"understanding": history})
    reader.due_on_later_day = learner.due_on_later_day
    unit = dict(attempt_count=1, review_count=1, due_at_utc="2031-04-05T02:00:00+00:00")
    reader.get_unit = lambda *args: unit
    calls = []
    exposed = []

    def sources():
        calls.append(1)
        for s in exposed:
            yield dict(source="question", content_id="grammar:other", draft_json='{"presented":true}',
                       snapshot_json=json.dumps(dict(prompt="友人：" + s + "。")), result_json=None)

    def review():
        return next(iter_question_plans(item, enabled_kinds=["grammar_meaning"], queries=reader.queries,
                                        learning_store=reader, system_japanese_input=False)).question

    reader.queries.course_sentence_sources = sources
    normal = review()
    first = normal["variant"]
    assert first in (0, 1) and normal["selection_reason"] == "later_day_grammar"
    ordinary = {k: v for k, v in normal.items() if k != "selection_reason"}
    exposed.extend([(S0, S1)[first], *([S3] * 40)])
    changed = review()
    assert changed["variant"] == 1 - first and changed["selection_reason"] == "later_day_grammar"
    assert "换一句" in practice_reason({"question": changed})
    assert len(calls) == 2 and changed["id"] == normal["id"]
    exposed.append((S0, S1)[1 - first])
    assert review() == ordinary
    assert unit == dict(attempt_count=1, review_count=1, due_at_utc="2031-04-05T02:00:00+00:00")
    exposed.pop()
    calls.clear()
    for change in (dict(assisted=True), dict(translation_opened=True), dict(rating=1),
                   dict(retracted=True), dict(rating=None), dict(question=dict(previous["question"], guided=True))):
        history[0] = dict(previous, **change)
        assert review().get("selection_reason") != "later_day_grammar"
    history[0] = previous
    unit["due_at_utc"] = "2031-04-04T23:30:00+00:00"
    assert review() == ordinary
    reader.pending.update(("understanding", "application"))
    assert plan(item, reader) == []
    assert not calls


def test_later_grammar_prefers_a_dialogue_without_a_repeated_turn_in_another_course(learning):
    import json
    _, learner = learning
    sentences = ("A：" + S0 + "。\nB：明日の朝はどうですか", "A：" + S1 + "。\nB：今夜はどうしますか", S2)
    item = lesson(meaning=sentences)
    history = [dict(seen(item, "grammar_meaning", 2, "understanding"),
                    rating=3, occurred_at_utc="2031-04-04T22:00:00+00:00")]
    reader = Reader(item, histories={"understanding": history})
    reader.due_on_later_day = learner.due_on_later_day
    unit = dict(attempt_count=1, review_count=1, due_at_utc="2031-04-05T02:00:00+00:00")
    reader.get_unit = lambda *args: unit
    exposed, calls = [], []

    def sources():
        calls.append(1)
        for text in exposed:
            yield dict(source="question", content_id="grammar:elsewhere", draft_json='{"presented":true}',
                       snapshot_json=json.dumps(dict(prompt="先生：" + text + "！\n友人：" + S3 + "。")), result_json=None)

    reader.queries.course_sentence_sources = sources

    def review():
        return next(iter_question_plans(item, enabled_kinds=["grammar_meaning"], queries=reader.queries,
                                        learning_store=reader, system_japanese_input=False)).question

    normal = review()
    first = normal["variant"]
    assert first in (0, 1) and normal["selection_reason"] == "later_day_grammar"
    ordinary = {k: v for k, v in normal.items() if k != "selection_reason"}
    exposed.append((S0, S1)[first])
    changed = review()
    assert changed["variant"] == 1 - first and changed["id"] == normal["id"]
    assert changed["selection_reason"] == "later_day_grammar"
    exposed.append((S0, S1)[1 - first])
    assert review() == normal
    assert len(calls) == 3
    exposed.pop()
    unit["due_at_utc"] = "2031-04-04T23:30:00+00:00"
    assert review() == ordinary and len(calls) == 3


def test_first_grammar_background_reason_reaches_an_unassessed_question():
    from kanamemory.course_line.answer_display import practice_reason
    from support.learning_practice_policy_support import lesson, raw

    item = lesson()
    item["question_templates"] = {"grammar_cloze": [raw("a", background=["word:a"]),
                                                     raw("b", background=["word:b"])]}
    reader = Reader(item)
    reader.queries.instruction_ready_ids = lambda: {item["id"], "word:a", "word:b"}
    reader.queries.word_background_answers = lambda ids: {"word:b": {"reading", "understanding"}}
    question = next(iter_question_plans(item, enabled_kinds=["grammar_cloze"], queries=reader.queries,
                                        learning_store=reader, system_japanese_input=False)).question
    assert question["variant"] == 1 and question["selection_reason"] == "background_word"
    text = practice_reason(dict(question=question, service_reason="first_ability_check",
                                protected_unassessed_ability=True))
    assert "还没有正式评分" in text and "待确认的词义" in text and "word:b" not in text


def test_listening_reserve_rechecks_background_each_pass_and_keeps_the_only_available_exercise():
    from kanamemory.course_planning import PassFacts
    kind = "listening_comprehension"
    rule, word = "grammar:past", "word:book"
    def sound(sentence, level, requirements):
        return dict(prompt=sentence, task="听句选义", answer="票", choices=["票", "邮票"],
                    audio_text=sentence, feedback="说明", input_mode="choice",
                    practice=dict(schema_version=1, reviewed=True, context_id="shop", scaffold="recognition",
                                  task_family="unseen_short_sentence_listening", opens_after_reviews=level,
                                  target_spans=[dict(start=0, end=1, quote=sentence[0])], background_ids=requirements))

    sounds = [sound(S0, 3, [word, rule]), sound(S1, 0, [])]
    item = dict(id="word:ticket", revision="1", family="word", title="切符", reading="きっぷ",
                abilities=["listening"], instruction={"rule": "名词", "example": "切符"}, meaning="票",
                question_templates={kind: sounds})
    reader = Reader(item)
    reader.queries.instruction_ready_ids = lambda: {item["id"], word, rule}
    reader.get_unit = lambda *_: {"attempt_count": 0, "review_count": 3}
    answers = {}
    reader.queries.word_background_answers = lambda ids: {word: answers.get(word, ())}
    reader.queries.grammar_background_answers = lambda ids: {rule: answers.get(rule, ())}
    def next_task(facts=None, unavailable=()):
        return next(iter_question_plans(item, enabled_kinds=[kind], queries=reader.queries, learning_store=reader,
                                        system_japanese_input=False, facts=facts, unavailable_ids=unavailable)).question

    for words, grammar in (((), ()), (("reading",), ("understanding",)), (("understanding",), ("understanding",)),
                           (("understanding", "reading"), ())):
        answers.update({rule: grammar, word: words})
        task = next_task()
        assert task["variant"] == 1 and task["selection_reason"] == "listening_background_wait"
    answers[rule] = ("understanding",)
    assert next_task(PassFacts(reader.queries))["variant"] == 0
    assert next_task(unavailable=(rule,))["variant"] == 1
    answers.clear()
    sounds.pop()
    task = next_task()
    assert task["variant"] == 0 and task["selection_reason"] == "listening_background_practice"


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
    question = next(iter_question_plans(item, enabled_kinds=[kind], queries=reader.queries,
                                        learning_store=reader, system_japanese_input=False, facts=facts)).question
    assert question["selection_reason"] == "listening_sentence_change"
    assert calls == [1]
    # A sentence inside a longer dialogue is a partial match, not an exact repeat.
    reader.queries.course_sentence_sources = lambda: (
        dict(source="question", content_id="grammar:talk", draft_json='{"presented":true}',
             snapshot_json=json.dumps(dict(prompt=f"A：{S2}。\nB：{S0}。")), result_json=None),)
    fresh = PassFacts(reader.queries)
    question = next(iter_question_plans(item, enabled_kinds=[kind], queries=reader.queries,
                                        learning_store=reader, system_japanese_input=False, facts=fresh)).question
    assert question["variant"] == 1 and question["selection_reason"] == "listening_part_change"
    assert S0 in fresh.exposed_segments() and S0 not in fresh.exposed_audio()
    reader.queries.course_sentence_sources = lambda: ()
    assert plan(item, reader) == [("listening", kind, 0)]


def _word_context_lesson(kind):
    reading = kind == "vocab_reading"
    ability = "reading" if reading else "use"
    word, answer = ("買った", "かった") if reading else ("かった", "買った")
    if kind == "vocab_meaning":
        ability, word, answer = "understanding", "買った", "买了"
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
        if kind == "vocab_meaning":
            meta["task_family"] = "word_in_context"
            forms[-1].update(task="标记部分在这里是什么意思？", choices=[answer, "卖了"])
    item = dict(id="word:buy", family="word", revision="v1", title="買う", reading="かう", meaning="买",
                instruction={"title": "買う", "meaning": "买"}, abilities=[ability], question_templates={kind: forms})
    return item, forms, ability


def _reading_lesson():
    item, forms, _ = _word_context_lesson("vocab_reading")
    item.update(title="学校", reading="がっこう", meaning="学校")
    for i, prefix in enumerate(("", "ここは", "あそこは")):
        forms[i].update(prompt=prefix + "学校" + ("です。" if prefix else ""), answer="がっこう",
                        task="标记部分怎么读？" if prefix else "写出本课所学的假名读法。",
                        accepted_answers=["がっこう"])
        forms[i]["practice"].update(task_family="contextual_reading" if prefix else "vocab_reading",
                                    target_spans=[dict(start=len(prefix), end=len(prefix) + 2, quote="学校")])
    return item, forms


def test_reading_records_distinguish_context_switches_from_sentence_changes():
    import json
    from datetime import datetime, timezone
    from kanamemory.browse_bank.service import _formal_answer_progress
    from kanamemory.browse_bank.display import _answer_lines

    now = datetime(2026, 1, 5, tzinfo=timezone.utc)
    item, forms = _reading_lesson()

    def event(i, key, correct=True, *, view=None, **changes):
        q = dict(forms[i], family="word", target_id=item["id"], kind="vocab_reading", id=key,
                 revision=item["revision"], variant=i, ability="reading")
        q.update(changes)
        outcome = "correct" if correct else "incorrect"
        result = dict(outcome=outcome, correct=correct, answered_text=q["answer"] if correct else "かこう",
                      presentation=view or {})
        return dict(unit_id="r", question_id=key, occurred_at_utc=now.isoformat(), assisted=False,
                    outcome=outcome, rating=3 if correct else 1, snapshot_json=json.dumps(q),
                    result_json=json.dumps(result))

    def stats(*events):
        return _formal_answer_progress(events, datetime.date, now, item=item)["r"]

    a, b, c = event(0, "a"), event(1, "b"), event(0, "c", False)
    early = dict(b, occurred_at_utc="2026-01-03T23:00:00+00:00")
    third = event(2, "third")
    back = stats(early, a, third)
    assert back["reading_return"] == {"换句写对": (1, 1)}
    assert "句中和单词都写对后 · 跨日换句写对 1/1" in _answer_lines(back)
    assert "delayed_word_context" not in back
    assert stats(early, a, event(2, "miss", False))["reading_return"] == {"换句写对": (0, 1)}
    for other in (stats(b, a, third), stats(early, a, event(1, "repeat")), stats(early, c, third),
                  stats(early, dict(a, assisted=True), third), stats(early, dict(a, rating=1), third),
                  stats(early, a, event(0, "another"), third), stats(early, a, event(2, "hint", view={"audio_used": True}))):
        assert "reading_return" not in other
    pair = stats(a, b, c)
    assert pair["reading_switches"] == {"单词 → 句中": (1, 1), "句中 → 单词": (0, 1)}
    assert "写对读音后 · 同词无提示答对 · 单词 → 句中 1/1 · 句中 → 单词 0/1" in _answer_lines(pair)
    assert "かこう" not in str(pair) and "word_context" not in pair
    choice = event(0, "pick", kind="vocab_reading_choice", input_mode="choice", variant=0,
                   choices=["がっこう", "かこう"], task="読み方")
    snapshot = json.loads(choice["snapshot_json"])
    del snapshot["variant"], snapshot["practice"]
    choice["snapshot_json"] = json.dumps(snapshot)
    assert "本词读音 · 选对过 1 次，独立输入 1 次还没写对" in _answer_lines(stats(choice, c))
    mixed = stats(choice, c, event(1, "help", view={"audio_used": True}), b, a)
    assert "本词读音 · 第 2 次独立输入时写对，此前选对过 1 次" in _answer_lines(mixed)
    for skip in (stats(a, choice, c), stats(choice), stats(dict(choice, assisted=True), c),
                 dict(mixed, partial=True), dict(mixed, unknown_action=True)):
        assert not any("本词读音 · " in line for line in _answer_lines(skip))
    for change in (dict(partial=True), dict(unknown_action=True)):
        assert "单词 →" not in "".join(_answer_lines(dict(pair, **change)))
    for broken in (dict(b, rating=1), dict(b, assisted=True), dict(b, question_id="x"),
                   event(1, "b", view={"audio_used": True}), event(1, "b", view={"translation_opened": True}),
                   event(1, "b", variant=0), event(1, "b", prompt_visible=False),
                   event(1, "b", revision="stale"), event(1, "b", day0_practice=True)):
        assert "reading_switches" not in stats(a, broken, c)


def test_delayed_reading_can_choose_a_verified_peer_over_an_unmarked_template(learning):
    from kanamemory.question_sentences import spoken_units
    _, learner = learning
    item, forms = _reading_lesson()
    forms[0].pop("practice")
    kind = "vocab_reading"
    previous = dict(seen(item, kind, 1, "reading"), rating=3, occurred_at_utc="2031-04-04T10:00:00+00:00")
    viewed = {spoken_units(forms[1]["prompt"])[0]}
    state = dict(system_japanese_input=True, attempt_count=1, review_count=1, explain_selection=True,
                 due_on_later_day=learner.due_on_later_day, due_at_utc="2031-04-05T10:00:00+00:00",
                 met_sentences=lambda: {}, word_sentence_exposures=lambda: (viewed, set()))

    def review(row):
        return select_practice_plan(item, "reading", [kind], state, [row])

    current = review(previous)
    assert current["variant"] == 2 and current["selection_reason"] == "later_day_word"
    assert review(dict(previous, audio_used=True)).get("selection_reason") != "later_day_word"
    viewed.add(spoken_units(forms[2]["prompt"])[0])
    ordinary = review(previous)
    assert ordinary and ordinary.get("selection_reason") != "later_day_word"
    assert "practice" not in forms[0]


def test_reading_returns_to_a_different_sentence_across_a_single_bare_success(learning):
    from kanamemory.course_line.answer_display import practice_reason
    from kanamemory.question_sentences import spoken_units
    _, learner = learning
    item, forms = _reading_lesson()
    kind = "vocab_reading"
    context = dict(seen(item, kind, 1, "reading"), rating=3, occurred_at_utc="2031-04-04T10:00:00+00:00")
    bare = dict(seen(item, kind, 0, "reading"), rating=3, occurred_at_utc="2031-04-05T10:00:00+00:00")
    viewed = {spoken_units(forms[1]["prompt"])[0]}
    state = dict(system_japanese_input=True, attempt_count=2, review_count=2, explain_selection=True,
                 due_on_later_day=learner.due_on_later_day, due_at_utc="2031-04-06T10:00:00+00:00",
                 met_sentences=lambda: {}, word_sentence_exposures=lambda: (viewed, set()))
    def review(first=context, second=bare):
        return select_practice_plan(item, "reading", [kind], state, [first, second])

    result = review()
    assert result["variant"] == 2 and result["selection_reason"] == "reading_context_return"
    message = practice_reason({"question": result})
    assert "换一句" in message and item["reading"] not in message and item["title"] not in message
    for change in (dict(assisted=True), dict(translation_opened=True), dict(audio_used=True),
                   dict(rating=1), dict(retracted=True), dict(outcome="incorrect", correct=False)):
        assert review(dict(context, **change)).get("selection_reason") != "reading_context_return"
        assert review(second=dict(bare, **change)).get("selection_reason") != "reading_context_return"
    viewed.add(spoken_units(forms[2]["prompt"])[0])
    assert review().get("selection_reason") != "reading_context_return"


def test_reading_switch_keeps_the_exact_form_and_fresh_sentences():
    from kanamemory.learning_practice_policy import _reading_switch
    from kanamemory.question_sentences import spoken_units

    item, forms = _reading_lesson()
    kind = "vocab_reading"
    previous = dict(seen(item, kind, 1, "reading"), rating=3)
    pool = [(i, dict(kind=kind, input_mode="text", context=str(i), sentence_source=dict(r, kind=kind)))
            for i, r in enumerate(forms)]
    selected = pool[2][1]
    viewed = set()
    def alternatives(recent=()):
        return _reading_switch(item, previous, selected, pool, lambda: (viewed, set()), None, set(), recent)

    assert not alternatives()
    viewed.add(spoken_units(forms[2]["prompt"])[0])
    assert alternatives() == {0}
    assert not alternatives({"0"})
    for patch in (dict(rating=1), dict(assisted=True), dict(retracted=True),
                  dict(question=dict(previous["question"], variant=0))):
        assert not _reading_switch(item, dict(previous, **patch), selected, pool,
                                   lambda: (viewed, set()), None, set(), ())
    previous = dict(seen(item, kind, 0, "reading"), rating=3)
    selected = pool[0][1]
    assert alternatives() == {1}
    pool[1][1]["stem_gloss"] = True
    assert not alternatives()
    pool[1][1]["stem_gloss"] = False
    pool[1][1]["sentence_source"]["answer"] = "がっこ"
    assert not alternatives()


@pytest.mark.parametrize("used_audio", [False, True])
def test_stored_reading_attempt_keeps_the_task_contract_for_the_next_plan(learning, used_audio):
    from kanamemory import learning_questions
    from kanamemory.course_planning import PassFacts
    from support.learning_store_fixtures import ready

    store, learner = learning
    item, _ = _reading_lesson()
    cid, kind = item["id"], "vocab_reading"
    learner.enroll(item, now=START)
    now = ready(learner, cid)
    q = learning_questions.build_learning_question(item, kind, variant=0)
    learner.append_questions(q, now=now)
    learner.submit(q["id"], q["answer"], True, now=now, presentation={"audio_used": used_audio})
    learner.finalize(q["id"], 3, now=now)
    unit = learner.get_unit(cid, "reading")
    history = learner.practice_history(cid, "reading")
    assert history[0]["question"]["strict"] is True and "answered_text" not in history[0]
    assert bool(history[0].get("audio_used")) == used_audio
    reader = Reader(item, histories={"reading": history})
    reader.queries.course_sentence_sources = lambda: iter(())
    plan, = iter_question_plans(item, enabled_kinds=[kind], queries=reader.queries, learning_store=reader,
                                system_japanese_input=True, facts=PassFacts(reader.queries))
    assert (plan.question.get("selection_reason") == "reading_in_context") is not used_audio
    assert learner.get_unit(cid, "reading") == unit and len(learner.history()) == 1


def test_reading_planner_explains_unaided_switch_without_touching_pending_work():
    from kanamemory.course_line.answer_display import practice_reason
    from kanamemory.course_planning import PassFacts

    item, forms = _reading_lesson()
    kind = "vocab_reading"
    previous = dict(seen(item, kind, 0, "reading"), rating=3)
    history = [previous]
    reader = Reader(item, histories={"reading": history})
    reader.queries.course_sentence_sources = lambda: iter(())
    def choose():
        return list(iter_question_plans(item, enabled_kinds=[kind], queries=reader.queries, learning_store=reader,
                                        system_japanese_input=True, facts=PassFacts(reader.queries)))

    q = choose()[0].question
    assert q["variant"] in (1, 2) and q["selection_reason"] == "reading_in_context"
    assert "句子" in practice_reason({"question": q}) and item["reading"] not in practice_reason({"question": q})
    for patch in (dict(rating=1), dict(translation_opened=True), dict(retracted=True), dict(assisted=True)):
        history[0] = dict(previous, **patch)
        assert choose()[0].question.get("selection_reason") != "reading_in_context"
    history[0] = previous
    reader.pending.add("reading")
    assert choose() == []


@pytest.mark.parametrize("kind", ["vocab_reading", "vocab_orthography", "vocab_meaning"])
def test_delayed_word_review_uses_an_equivalent_sentence_and_keeps_pending_steps(learning, kind):
    import json
    from kanamemory.course_line.answer_display import practice_reason
    from kanamemory.course_planning import PassFacts

    _, learner = learning
    item, forms, ability = _word_context_lesson(kind)
    old = dict(seen(item, kind, 2, ability), rating=3, occurred_at_utc="2031-04-04T22:00:00+00:00")
    history = [old]
    unit = dict(attempt_count=1, review_count=1, due_at_utc="2031-04-05T02:00:00+00:00")
    reader = Reader(item, histories={ability: history})
    reader.get_unit = lambda *args: unit
    reader.due_on_later_day = learner.due_on_later_day
    exposed = []
    reader.queries.course_sentence_sources = lambda: iter(exposed)

    def choose():
        return list(iter_question_plans(item, enabled_kinds=[kind], queries=reader.queries, learning_store=reader,
                                        system_japanese_input=True, facts=PassFacts(reader.queries)))

    first = choose()[0].question
    assert first["variant"] in (0, 1) and first["selection_reason"] == "later_day_word"
    message = practice_reason({"question": first})
    assert "隔天" in message and forms[2]["answer"] not in message
    assert "隔天" not in practice_reason({"question": first}, early=True)
    for i in (first["variant"], 1 - first["variant"]):
        exposed.append(dict(source="question", content_id="grammar:other", draft_json='{"presented":true}',
                            snapshot_json=json.dumps(dict(prompt=forms[i]["prompt"])), result_json=None))
        chosen = choose()[0].question
        if len(exposed) == 1:
            assert chosen["variant"] == 1 - i and chosen["selection_reason"] == "later_day_word"
        else:
            assert chosen["kind"] == kind and chosen.get("selection_reason") != "later_day_word"
    exposed.clear()
    for update in (dict(rating=1), dict(translation_opened=True), dict(assisted=True), dict(retracted=True),
                   dict(occurred_at_utc="invalid"), dict(question=dict(old["question"], day0_practice=True))):
        history[0] = dict(old, **update)
        assert choose()[0].question.get("selection_reason") != "later_day_word"
    history[0] = old
    reader.pending.add(ability)
    assert choose() == []
    reader.pending.clear()
    unit["suspended"] = True
    assert choose() == []
    unit.pop("suspended")
    assert choose()[0].question == first
    unit["due_at_utc"] = "2031-04-04T23:59:59+00:00"
    assert choose()[0].question.get("selection_reason") != "later_day_word"


@pytest.mark.parametrize("kind", ["vocab_reading", "vocab_orthography", "vocab_meaning"])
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
@pytest.mark.parametrize("kind", ["vocab_reading", "vocab_meaning"])
def test_word_sentence_switch_does_not_infer_a_clean_success_or_mix_tasks(case, kind):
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


@pytest.mark.parametrize("kind", ["vocab_reading", "vocab_orthography", "vocab_meaning"])
@pytest.mark.parametrize("edit", ["moved", "invalid", "retired", "changed_context"])
def test_sentence_switch_and_history_require_the_active_numbered_exercise(kind, edit, monkeypatch):
    import json
    from datetime import datetime, timezone
    from kanamemory import learning_questions
    from kanamemory.browse_bank.service import _formal_answer_progress

    item, forms, ability = _word_context_lesson(kind)
    last = dict(seen(item, kind, 2, ability), rating=3)
    q = last["question"]
    now = datetime.now(timezone.utc)

    def row(snapshot, key):
        return dict(unit_id="u", question_id=key, occurred_at_utc=now.isoformat(), assisted=False,
                    outcome="correct", rating=3, snapshot_json=json.dumps(dict(snapshot, family="word", id=key)),
                    result_json=json.dumps(dict(outcome="correct", answered_text=snapshot["answer"], presentation={})))

    def history():
        rows = [row(seen(item, kind, 0, ability)["question"], "a"), row(q, "b"),
                row(seen(item, kind, 1, ability)["question"], "c")]
        return _formal_answer_progress(rows, datetime.date, now, item=item)["u"]

    assert history().get("word_context")
    if edit == "retired":
        monkeypatch.setattr(learning_questions, "retired_practice_variants", lambda *_: {(kind, 2)})
    elif edit == "changed_context":
        q["practice"] = dict(q["practice"], context_id="outdated")
    else:
        q["variant"] = 0 if edit == "moved" else False

    def unexpected():
        pytest.fail("a stale exercise should not trigger the sentence exposure query")
    state = dict(system_japanese_input=True, explain_selection=True, met_sentences=lambda: {},
                 word_sentence_exposures=unexpected)
    result = select_practice_plan(item, ability, [kind], state, [last])
    assert result.get("selection_reason") != "word_sentence_change"
    stats = history()
    assert stats["correct"] == 3 and "word_context" not in stats
    assert "recent_change" not in stats


@pytest.mark.parametrize("kind, label", [("vocab_reading", "写读音"), ("vocab_orthography", "选写法"),
                                         ("vocab_meaning", "句中选义")])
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
        value = q["answer"] if correct else ("かう" if ability == "reading" else q["choices"][1])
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

    # Use the learner's study day, not a 24-hour threshold or a reason saved by the selector.
    from datetime import timedelta
    def at(row, days, hour):
        stamp = now.replace(hour=hour, minute=0, second=0) - timedelta(days=days)
        return dict(row, occurred_at_utc=stamp.isoformat())

    first, later, miss = at(a, 5, 23), at(b, 4, 1), at(c, 2, 2)
    follow = summary(first, later, miss, at(event(0, "retry"), 2, 3))
    assert follow["delayed_word_context"] == {label: {"次日": (1, 1), "间隔两天以上": (0, 1)}}
    line = f"其中跨日换句 · {label}答对 · 次日 1/1 · 间隔两天以上 0/1"
    assert line in _answer_lines(follow)
    for flag in ("partial", "unknown_action"):
        assert line not in _answer_lines(dict(follow, **{flag: True}))
    assert "delayed_word_context" not in stats
    assert "delayed_word_context" not in summary(first, at(event(0, "same"), 4, 1))
    for gap in (dict(later, assisted=True), dict(later, rating=1),
                dict(later, result_json=json.dumps(translated)), at(event(1, "day0", day0_practice=True), 4, 1),
                dict(later, result_json=json.dumps(dict(json.loads(later["result_json"]), correct=False)))):
        assert "delayed_word_context" not in summary(first, gap, miss)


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
