"""Tests for read-only Learning Question Bank & Learning Records browsing (browse_bank)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from types import MethodType

import pytest

from kanamemory import learning_content, learning_questions
from kanamemory import ui_components as u
from kanamemory.app import KanaMemory
from kanamemory.browse_bank.model import ALL_FAMILIES, ALL_KINDS
from kanamemory.browse_bank.service import QuestionBankService, ReadOnlyRecordsService
from kanamemory.content import ContentRepository
from kanamemory.practice_archive import archive_previous_rounds
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import descendants, text_of
from support.learning_fixtures import learning_app  # noqa: F401
from support.paths import ROOT

CONTENT = ROOT / "app/src/kanamemory/resources/content.sqlite3"


def _buttons(node):
    return [w for w in descendants(node) if callable(getattr(w, "on_press", None))]


def _button_by_text(node, needle: str):
    for w in _buttons(node):
        if needle in str(getattr(w, "text", "")):
            return w
    return None


def _reviewable_kana(repo):
    # The demo contains only vowels. The full catalogue begins with contextual
    # small kana. Prefer a longer search term to avoid ambiguous first pages.
    candidates = [k for k in repo.kana_list(category="basic") if k["romaji"] and k["hiragana"]]
    assert candidates, "This fixture needs a standalone kana with a romaji reading"
    return max(candidates, key=lambda k: len(k["romaji"]))


def _first_lesson_with_questions(family: str | None = None):
    from kanamemory.browse_bank.service import _active_templates_for_item

    for item in learning_content.learning_items():
        if family is not None and item.get("family") != family:
            continue
        active = [(k, i) for k, i, _ in _active_templates_for_item(item)]
        if active:
            return item, active
    raise AssertionError("No lesson with active questions found")


# ------------------------------------------------------------------ Service tests


def test_question_bank_service_lists_filters_and_inspects_detail():
    svc = QuestionBankService()
    lessons = svc.list_lessons(family=ALL_FAMILIES, query="", selected_kind=ALL_KINDS, offset=0)
    assert lessons.rows
    assert "只读" in lessons.notice

    item, active = _first_lesson_with_questions()
    by_query = svc.list_lessons(family=ALL_FAMILIES, query=item["title"], selected_kind=ALL_KINDS)
    assert any(r.content_id == item["id"] for r in by_query.rows)

    item_model, entries = svc.list_item_questions(item["id"])
    assert len(entries) == len(active)
    assert item_model.rows

    first_kind = entries[0]["kind"]
    kind_label = learning_questions.KIND_LABELS.get(first_kind, first_kind)
    filtered_model, filtered_entries = svc.list_item_questions(item["id"], selected_kind=kind_label)
    assert filtered_entries and all(e["kind"] == first_kind for e in filtered_entries)
    assert filtered_model.selected_kind == kind_label

    detail = svc.question_detail(item["id"], entries, 0)
    assert detail.content_id == item["id"]
    assert detail.position_line.startswith("第 1 /")
    assert detail.prompt_text
    assert detail.answer_text or detail.feedback_text


def test_question_bank_refreshes_stale_details_and_returns_from_a_removed_lesson(learning_app, monkeypatch):
    app = learning_app
    cid = "grammar:synthetic:bank-replacement"

    def lesson(*prompts):
        return {"id": cid, "title": "合成语法", "family": "grammar", "revision": "v1", "abilities": ["understanding"],
                "instruction": {"rule": "合成规则"}, "question_templates": {"grammar_meaning": [
                    {"prompt": prompt, "task": "选意思", "answer": "甲", "choices": ["甲", "乙"], "feedback": "说明"}
                    for prompt in prompts
                ]}}

    catalogue = [lesson("最初第一题", "最初第二题")]
    monkeypatch.setattr(app, "_question_bank_service", QuestionBankService(items_provider=lambda: catalogue), raising=False)
    before = app.store.read_revision()
    app.show_question_bank_item(cid)
    old_button = _button_by_text(app.body, "#2 ·")
    assert old_button is not None

    catalogue[:] = [lesson("新的第一题")]
    old_button.on_press(old_button)
    assert app.title == "题目暂不可查看"
    assert "标准答案" not in text_of(app.body)
    refresh = _button_by_text(app.body, "刷新题目列表")
    assert refresh is not None
    refresh.on_press(refresh)
    assert app.page == "question_bank_item"
    assert "新的第一题" in text_of(app.body)
    row = _button_by_text(app.body, "#1 ·")
    row.on_press(row)
    assert app.page == "question_bank_detail"
    assert "新的第一题" in text_of(app.body)

    catalogue.clear()
    app.show_question_bank_item(cid)
    assert "这门课已不在当前题库" in text_of(app.body)
    return_to_lessons = _button_by_text(app.body, "返回课程列表")
    return_to_lessons.on_press(return_to_lessons)
    assert app.page == "question_bank_lessons"
    assert app.store.read_revision() == before


def test_first_unassisted_success_and_next_day_are_per_ability_and_local():
    from kanamemory.browse_bank.display import _answer_lines
    from kanamemory.browse_bank.service import _formal_answer_progress

    zone = timezone(timedelta(hours=-5))
    start = datetime(2026, 2, 5, 4, 0, tzinfo=timezone.utc)

    def event(minutes, outcome, assisted=False, unit="reading"):
        return {"unit_id": unit, "occurred_at_utc": (start + timedelta(minutes=minutes)).isoformat(),
                "outcome": outcome, "assisted": assisted}

    history = [
        event(0, "revealed"), event(2, "correct", True), event(5, "incorrect"),
        event(10, "correct"), event(11, "correct", unit="use"), event(15, "correct"),
        event(60, "correct", True), event(65, "correct"), event(70, "revealed", unit="listening"),
        event(3000, "correct", unit="use"),
    ]

    def at(minutes):
        return _formal_answer_progress(history, lambda dt: dt.astimezone(zone).date(),
                                       start + timedelta(minutes=minutes))

    assert at(3)["reading"]["after_reveal"] == "pending"
    assert at(30)["reading"]["next_result"] == "pending"
    stats = at(3100)
    reading = stats["reading"]
    assert (reading["first_correct"], reading["independent"], reading["correct"]) == (4, 4, 3)
    assert reading["after_reveal"] == "incorrect"
    assert reading["next_result"] == "assisted"
    assert "次日首题用过提示" in _answer_lines(reading)[-1]
    partial = _answer_lines({**reading, "partial": True})
    assert "仅统计保留" in partial[0] and all("首次" not in line for line in partial)
    assert stats["use"]["next_result"] == "missed"
    assert "还没有无提示作答" in _answer_lines(stats["listening"])[0]


def test_optional_translation_cannot_count_as_independent_recall_or_rewrite_legacy_answers():
    from kanamemory.browse_bank.service import _formal_answer_progress

    start = datetime(2026, 2, 5, 4, 0, tzinfo=timezone.utc)
    def event(day, outcome, opened, assisted=False):
        return {"unit_id": "meaning", "occurred_at_utc": (start + timedelta(days=day)).isoformat(),
                "outcome": outcome, "assisted": assisted,
                "result_json": json.dumps({"presentation": {"translation_opened": opened}})}
    rows = [event(0, "correct", 1), event(1, "incorrect", True), event(2, "revealed", True),
            event(3, "correct", True), event(4, "correct", True, assisted=True)]
    stats, = _formal_answer_progress(rows, datetime.date, start + timedelta(days=5)).values()
    assert stats["first_correct"] == stats["independent"] == stats["correct"] == 1
    assert stats["translations"] == 2 and stats["translated_correct"] == 1
    assert stats["hints"] == 1 and stats["reveals"] == 1
    assert stats["after_reveal"] == "pending" and stats["next_result"] == "assisted"


@pytest.mark.parametrize("other_first", [True, False])
@pytest.mark.parametrize("outcome,help_kind,verdict", [
    ("correct", "", "独立答对"), ("incorrect", "", "未答对"), ("correct", "hint", "用过提示"),
    ("correct", "translation", "用过提示"), ("correct", "guided", "跟练"), ("revealed", "", "已看答案"),
])
def test_word_meaning_first_later_form_does_not_credit_retries_or_help(other_first, outcome, help_kind, verdict):
    from kanamemory.browse_bank.display import _answer_lines
    from kanamemory.browse_bank.service import _formal_answer_progress

    now = datetime(2026, 1, 5, tzinfo=timezone.utc)

    def row(days, sentence, grade="correct", aid=""):
        prompt = "先生がくる。" if sentence else "くる"
        start = prompt.index("くる")
        meta = dict(schema_version=1, reviewed=True, task_family="kana_form_meaning",
                    target_spans=[dict(start=start, end=start + 2, quote="くる")])
        q = dict(kind="vocab_meaning", prompt=prompt, input_mode="choice", choices=["来", "去"], practice=meta,
                 guided=aid == "guided", task=("句中" if sentence else "") + "「くる」在本课中的意思是？")
        result = dict(presentation={"translation_opened": aid == "translation"})
        return dict(unit_id="u", occurred_at_utc=(now - timedelta(days=days)).isoformat(), outcome=grade,
                    assisted=aid == "hint", snapshot_json=json.dumps(q), result_json=json.dumps(result))

    a, b = ("句中假名选义", "假名单词选义") if other_first else ("假名单词选义", "句中假名选义")
    history = [row(4, not other_first, aid="hint"), row(3, other_first), row(3, not other_first),
               row(2, other_first), row(1, not other_first, outcome, help_kind), row(0, not other_first)]
    stats = _formal_answer_progress(history, datetime.date, now)["u"]
    assert stats["actions"][a] == (2, 2)
    assert f"{a}独立答对后 · 2 天后首道{b} · {verdict}" in _answer_lines(stats)
    assert (f"再做{b} · 次日首题 · 独立答对" in _answer_lines(stats)) == (verdict != "独立答对")
    assert "_meaning_target" not in stats
    retry = [*history[:-1], row(1, not other_first), row(0, other_first),
             row(0, not other_first, aid="translation"), history[-1]]
    stats = _formal_answer_progress(retry, datetime.date, now)["u"]
    assert (f"再做{b} · 次日首题 · 用过提示" in _answer_lines(stats)) == (verdict != "独立答对")
    for flag in ("partial", "unknown_action"):
        assert not any("2 天后首道" in line or "再做" in line for line in _answer_lines({**stats, flag: True}))
    for index in (4, 7):
        changed = retry.copy()
        q = json.loads(changed[index]["snapshot_json"])
        changed[index] = dict(changed[index], snapshot_json=json.dumps(dict(q, revision="different")))
        stats = _formal_answer_progress(changed, datetime.date, now)["u"]
        assert not stats.get("meaning_revisit")
        assert bool(stats.get("meaning_followup")) == (index == 7)


def test_recognition_counts_distinct_prompts_and_reading_actions_only_when_observed():
    from kanamemory.browse_bank.progress import lesson_progress
    from kanamemory.browse_bank.service import _formal_answer_progress

    now = datetime(2026, 1, 5, tzinfo=timezone.utc)

    def row(prompt, assisted=False, kind="grammar_meaning", mode="choice", outcome="correct"):
        return dict(unit_id="u", occurred_at_utc=now.isoformat(), outcome=outcome, assisted=assisted,
                    snapshot_json=json.dumps(dict(prompt=prompt, kind=kind, input_mode=mode)))

    history = [row("猫です。"), row(" 猫 です！"), row("犬です。"), row("鳥です。", True),
               row("魚です。", outcome="incorrect"), row("山です。", mode=None), row("选出含义")]
    stats = _formal_answer_progress(history, datetime.date, now)["u"]
    item = dict(family="grammar", units=[{"answer_progress": stats}])
    assert lesson_progress(item, [], now) == ("规则讲解 · 暂无展示记录", "辨认含义 · 无提示答对过 2 种日文题干")
    history.insert(0, dict(row("猫です。"), occurred_at_utc=(now - timedelta(days=3)).isoformat()))
    item["units"][0]["answer_progress"] = _formal_answer_progress(history, datetime.date, now)["u"]
    assert lesson_progress(item, [], now)[1] == "辨认含义 · 无提示答对过 2 种日文题干（共 2 天）"
    assert lesson_progress(dict(item, domain="expression"), [], now) == ()
    readings = [row("猫", kind="vocab_reading_choice"), row("猫", kind="vocab_reading", mode="text",
                                                          outcome="incorrect"), row("猫", kind="vocab_reading", mode=None)]
    assert _formal_answer_progress(readings, datetime.date, now)["u"]["actions"] == {"选读音": (1, 1), "写读音": (0, 1)}


def test_formal_actions_separate_built_in_cues_from_extra_help_and_guided_examples():
    from kanamemory.browse_bank.display import _answer_lines
    from kanamemory.browse_bank.service import _formal_answer_progress
    from support.learning_practice_policy_support import raw

    start = datetime(2026, 1, 5, tzinfo=timezone.utc)

    def event(offset, scaffold="retrieval", family="produce", kind="vocab_recall",
              *, guided=False, assisted=False, outcome="correct"):
        question = dict(raw("window", mode="text", scaffold=scaffold, family=family),
                        kind=kind, guided=guided)
        return dict(unit_id="u", occurred_at_utc=(start + timedelta(minutes=offset)).isoformat(),
                    outcome=outcome, assisted=assisted, snapshot_json=json.dumps(question))

    rows = [event(0, guided=True), event(1, "cued"), event(2, assisted=True),
            event(3, family="partial_segment_completion"), event(4, outcome="incorrect"),
            event(5, family="kana_reading_recall"), event(6, "cued", kind="grammar_cloze"),
            event(7, kind="grammar_cloze"), event(8, outcome="revealed"),
            event(1440, guided=True), event(1441, "cued", outcome="incorrect")]
    stats = _formal_answer_progress(rows, datetime.date, start + timedelta(days=2))["u"]
    assert stats["actions"] == {"带线索输入": (1, 2), "局部补全": (1, 1), "独立输入": (0, 1),
                                "写读音": (1, 1), "带线索填空": (1, 1), "独立填空": (1, 1)}
    assert stats["first_correct"] == 2 and stats["after_reveal"] == "incorrect"
    assert stats["independent"] == 7 and stats["next_result"] == "guided"
    lines = _answer_lines(stats)
    assert lines[0] == "未另用提示答对 5/7 次 · 跟练 2 次 · 用提示 1 次 · 看答案 1 次"
    assert "次日首题为跟练" in lines[-1]
    assert all("无提示" not in line for line in lines)


def test_legacy_input_does_not_gain_explicit_retrieval_evidence_from_an_invalid_tag():
    from kanamemory.browse_bank.service import _formal_answer_progress

    now = datetime(2026, 1, 5, tzinfo=timezone.utc)
    questions = [dict(kind="vocab_recall", input_mode="text", **fields)
                 for fields in ({}, {"practice": {"scaffold": "retrieval"}})]
    rows = [dict(unit_id="u", occurred_at_utc=now.isoformat(), outcome="correct", assisted=False,
                 snapshot_json=json.dumps(question)) for question in questions]
    stats = _formal_answer_progress(rows, datetime.date, now)["u"]
    assert stats["actions"] == {"输入": (2, 2)}


def test_listening_replies_show_changes_without_treating_unknown_replies_as_errors():
    from kanamemory.browse_bank.service import _formal_answer_progress
    from kanamemory.browse_bank.display import _answer_lines

    now = datetime(2026, 1, 5, tzinfo=timezone.utc)

    def answer(tier, *, correct=True, assisted=False, early=False, heard=True):
        return dict(unit_id="u", occurred_at_utc=now.isoformat(),
                    outcome="correct" if correct else "incorrect", assisted=assisted,
                    snapshot_json=json.dumps(dict(kind="grammar_audio_meaning", input_mode="choice",
                                                  audio_text="駅です。")),
                    result_json=json.dumps(dict(presentation=dict(options_before_audio=early, audio_used=heard,
                                                                   reply_before_choices=tier))))

    rows = [answer("accepted", correct=False), answer("partial"), answer("wrong"),
            answer("unlisted"), answer("indeterminate"), answer("wrong", assisted=True),
            answer("accepted", early=True), answer("wrong", heard=False), answer("unexpected")]
    stats = _formal_answer_progress(rows, datetime.date, now)["u"]
    assert stats["actions"]["短答后选择"] == (4, 5) and stats["total"] == 9
    lines = _answer_lines(stats)
    assert "选项出现前 · 答到要点 1 次 · 漏答 1 次 · 答错 1 次 · 要点未确认 1 次 · 未收录 1 次" in lines
    assert "有 2 次短答漏答或答错，随后选择答对。" in lines
    assert "短答和选择可能考查不同信息。" in lines
    assert "有 1 次短答答到要点，随后选错了。" in lines


def test_listening_order_uses_confirmed_playback_only_and_keeps_aids_separate():
    from kanamemory.browse_bank.service import _formal_answer_progress

    now = datetime(2026, 1, 5, tzinfo=timezone.utc)

    def row(order, *, audio=True, assisted=False, guided=False, outcome="correct"):
        return dict(unit_id="u", occurred_at_utc=now.isoformat(), outcome=outcome, assisted=assisted,
                    snapshot_json=json.dumps(dict(kind="grammar_audio_meaning", input_mode="choice",
                                                  audio_text="ここです。", guided=guided)),
                    result_json=json.dumps(dict(presentation=dict(options_before_audio=order, audio_used=audio))))

    rows = [row(False), row(False, outcome="incorrect"), row(True), row(True, guided=True),
            row(False, assisted=True), row(False, outcome="revealed"), row(True, audio=False),
            row(0), row("false"), dict(row(False), result_json="{"), dict(row(True), result_json=None)]
    stats = _formal_answer_progress(rows, datetime.date, now)["u"]
    assert stats["actions"] == {"听完再看选项": (1, 2), "提前看选项": (1, 1), "听力选择": (5, 5)}
    assert stats["guided"] == stats["hints"] == stats["reveals"] == 1


@pytest.mark.parametrize("correct", [True, False])
def test_grammar_progress_reports_saved_guidance_separately_from_independent_meaning(correct):
    from kanamemory.browse_bank.progress import lesson_progress
    now = datetime(2026, 1, 5, tzinfo=timezone.utc)
    cid = "grammar:guide"
    q = dict(kind="grammar_meaning", family="grammar", target_id=cid, input_mode="choice", prompt="雪です。",
             choices=["下雪", "下雨"], answer="下雪", guided=True)
    checkpoint = dict(guide_question=q, guide_answer="下雪" if correct else "下雨", guide_correct=correct,
                      instruction_exposed_at_utc=now.isoformat())

    def lines(**changes):
        return lesson_progress(dict(id=cid, family="grammar", checkpoint=dict(checkpoint, **changes)), (), now)

    assert lines() == ("规则讲解 · 已展示 · 引导选义" + ("答对" if correct else "未答对"),
                       "辨认含义 · 暂无独立答对记录")
    for change in (dict(guide_answer=None), dict(guide_correct=1), dict(guide_question=None),
                   dict(guide_question=dict(q, target_id="other")), dict(guide_question=dict(q, requires_audio=True)),
                   dict(guide_question=dict(q, prompt_visible=False)), dict(guide_question=dict(q, prompt="")),
                   dict(guide_answer="已移除"), dict(guide_question=dict(q, kind="grammar_cloze"))):
        assert lines(**change)[0] == "规则讲解 · 已展示"


@pytest.mark.parametrize("hidden", [dict(audio_text="雪です。"), dict(requires_audio=True),
                                     dict(has_hidden_transcript=True), dict(prompt_visible=False), dict(audio_only=True)])
def test_hidden_grammar_text_does_not_count_as_reading_or_consume_a_public_first_attempt(hidden):
    from kanamemory.browse_bank.progress import lesson_progress
    from kanamemory.browse_bank.service import _formal_answer_progress
    now = datetime(2026, 1, 5, tzinfo=timezone.utc)

    def event(days, prompt, **fields):
        q = dict(kind="grammar_meaning", input_mode="choice", prompt=prompt, **fields)
        return dict(unit_id="u", occurred_at_utc=(now - timedelta(days=days)).isoformat(),
                    outcome="correct", assisted=False, snapshot_json=json.dumps(q), result_json="{}")

    history = [event(2, "雨です。"), event(2, "雪です。", **hidden), event(1, "雪です。"), event(0, "春です。", **hidden)]
    stats = _formal_answer_progress(history, datetime.date, now)["u"]
    item = dict(family="grammar", units=[{"answer_progress": stats}])
    assert stats["actions"]["选含义"] == (2, 2)
    assert stats["independent"] == 4
    assert lesson_progress(item, (), now)[-1] == "跨日换句 · 本课选义 1 句，无提示首答对 1 句"


def test_grammar_reading_recognition_does_not_count_as_meaning_in_the_guide_or_formal_history():
    from kanamemory.browse_bank.progress import lesson_progress
    from kanamemory.browse_bank.service import _formal_answer_progress

    now = datetime(2026, 1, 5, tzinfo=timezone.utc)
    q = dict(kind="grammar_meaning", input_mode="choice", family="grammar", target_id="grammar:g",
             prompt="今日は雨です。", choices=["きょう", "あす"], task="句中「今日」正确的假名读音是什么？")
    practice = dict(task_family="reading_recognition")
    rows = [dict(unit_id="u", occurred_at_utc=now.isoformat(), outcome="correct", assisted=False,
                 snapshot_json=json.dumps(entry)) for entry in (q, dict(q, task="", practice=practice))]
    stats = _formal_answer_progress(rows, datetime.date, now)["u"]
    checkpoint = dict(guide_question=q, guide_correct=True, guide_answer="きょう")
    item = dict(family="grammar", id=q["target_id"], checkpoint=checkpoint, units=[{"answer_progress": stats}])
    assert stats["actions"] == {"选读音": (2, 2)}
    assert lesson_progress(item, (), now) == ("规则讲解 · 暂无展示记录", "辨认含义 · 暂无独立答对记录")


def test_grammar_knowledge_keeps_other_reviewed_operations_separate_from_meaning_recognition():
    from kanamemory.browse_bank.progress import lesson_progress
    from kanamemory.browse_bank.service import _formal_answer_progress
    now = datetime(2026, 1, 5, tzinfo=timezone.utc)
    rows = []
    for family in ("information_extraction", "usage_judgment", "nuance_contrast",
                   "tense_polarity_recognition", "sentence_comprehension"):
        q = dict(kind="grammar_meaning", input_mode="choice", family="grammar", target_id="grammar:g",
                 prompt="雪です。", practice={"task_family": family, "reviewed": True})
        rows.append(dict(unit_id="u", occurred_at_utc=now.isoformat(), outcome="correct", assisted=False,
                         snapshot_json=json.dumps(q), result_json="{}"))
        rows.append(dict(rows[-1], assisted=True))
        rows.append(dict(rows[-1], assisted=False, snapshot_json=json.dumps(dict(q, prompt_visible=False))))
    stats = _formal_answer_progress(rows, datetime.date, now)["u"]
    assert stats["actions"] == {"找信息": (1, 1), "判断用法": (1, 1), "辨用法差异": (1, 1),
                               "辨时态与肯否": (1, 1), "理解整句": (1, 1), "选择": (5, 5)}
    assert "first_meaning" not in stats
    item = dict(family="grammar", id="grammar:g", units=[{"answer_progress": stats}])
    assert lesson_progress(item, (), now)[1] == "辨认含义 · 暂无独立答对记录"


@pytest.mark.parametrize("prompt,word,task,label", [
    ("「風・車」と「学・広」", "学・広", "其中「学・広」在日语汉字字形上有什么特点？", "辨汉字字形"),
    ("听到「そうですか」，怎么回？", "そうですか", "选出符合题意的说法。", "选合适说法"),
    ("「来てね。」と「来てよ。」", "よ", "这两句在语气或用法上有什么区别？", "辨用法差异"),
])
def test_reviewed_pair_operations_are_recorded_separately_from_rule_recognition(prompt, word, task, label):
    from kanamemory.browse_bank.service import _formal_answer_progress
    now = datetime(2026, 1, 5, tzinfo=timezone.utc)
    start = prompt.index(word)
    meta = dict(schema_version=1, reviewed=True, scaffold="recognition", task_family="nuance_contrast",
                target_spans=[dict(start=start, end=start + len(word), quote=word)])
    q = dict(kind="grammar_meaning", input_mode="choice", family="grammar", task=task, prompt=prompt, practice=meta)
    row = dict(unit_id="u", occurred_at_utc=now.isoformat(), outcome="correct", assisted=False, snapshot_json=json.dumps(q))
    result = _formal_answer_progress([row], datetime.date, now)["u"]
    assert result["actions"] == {label: (1, 1)} and not result.get("recognized")


def test_later_meaning_prompts_distinguish_repetition_reveal_and_second_tries():
    from kanamemory.browse_bank.progress import lesson_progress
    from kanamemory.browse_bank.service import _formal_answer_progress

    start = datetime(2026, 1, 1, 20, tzinfo=timezone.utc)
    now = start + timedelta(days=10)

    def event(day, prompt, outcome="correct", assisted=False, guided=False, kind="grammar_meaning"):
        return dict(unit_id="u", occurred_at_utc=(start + timedelta(days=day)).isoformat(),
                    outcome=outcome, assisted=assisted, snapshot_json=json.dumps(
                        dict(kind=kind, input_mode="choice", prompt=prompt, guided=guided)))

    def lines(history, *, compacted=False):
        stats = _formal_answer_progress(history, datetime.date, now)["u"]
        stats["partial"] = compacted
        return lesson_progress(dict(family="grammar", units=[{"answer_progress": stats}]), (), now)

    rows = [event(0, "空です。", "incorrect"), event(1, "空です。"), event(1, "雨です。"),
            event(3, "  雨です！"), event(4, "空ですか。", kind="grammar_audio_meaning")]
    assert lines(rows)[-1] == "跨日换句 · 暂无换句记录"
    rows.extend([event(4, "晴れです。", "incorrect"), event(4, "晴れです。"),
                 event(4, "暑いです。", "revealed"), event(4, "暑いです。"),
                 event(5, "雪です。", assisted=True), event(6, "雪です。"),
                 event(6, "冬です。", guided=True), event(7, "春です。"), event(8, "春です。"),
                 event(11, "明日です。")])
    assert lines(rows)[-1] == "跨日换句 · 本课选义 5 句，无提示首答对 1 句，借助提示或答案 3 句"
    assert "记录不全" in lines(rows, compacted=True)[-1]
    assert "记录不全" in lines([*rows, {**event(9, "古い"), "snapshot_json": None}])[-1]
    assert "记录不全" in lines([*rows, event(9, "")])[-1]
    assert len(lines([event(0, "空です。", assisted=True), event(1, "雪です。")])) == 2


def test_usage_record_compares_visible_judgments_without_diagnosing_or_regrading():
    from kanamemory.browse_bank.display import _answer_lines
    from kanamemory.browse_bank.service import _formal_answer_progress
    now = datetime(2026, 1, 5, tzinfo=timezone.utc)
    choices = ["对，符合场景", "对，朋友之间可用", "不对，语气太随意"]
    meta = dict(schema_version=1, reviewed=True, scaffold="recognition", task_family="usage_judgment")
    q = dict(kind="grammar_meaning", family="grammar", input_mode="choice", strict=True, practice=meta,
             prompt="先生、ありがとう。", task="这个场景下这样表达恰当吗？", choices=choices, answer=choices[0])

    def event(entered, snapshot=q, **changes):
        result = dict(outcome="incorrect", correct=False, presentation={}, answered_text=entered)
        result.update(changes)
        return dict(unit_id="u", occurred_at_utc=now.isoformat(), outcome="incorrect", assisted=False,
                    snapshot_json=json.dumps(snapshot), result_json=json.dumps(result))

    miss = event(choices[1])
    rows = [miss, event(choices[2]), dict(miss, assisted=True), event("未在选项中"),
            event(choices[1], presentation={"translation_opened": True}), event(choices[1], presentation=None),
            event(choices[1], dict(q, guided=True)), event(choices[0]), event(choices[1], correct=True),
            event(choices[1], dict(q, strict=False)), event(choices[1], initial_diagnostic=True),
            event(choices[1], dict(q, practice=dict(meta, reviewed=False)))]
    stats = _formal_answer_progress(rows, datetime.date, now)["u"]
    assert stats["same_verdict"] == stats["other_verdict"] == 1
    assert "用法题错选与本题答案对照 · 1 次判断相同、理由不同 · 1 次判断不同" in _answer_lines(stats)
    assert not any("判断相同" in line for line in _answer_lines(dict(stats, partial=True)))
    assert not any(s in str(stats) for s in choices)


def test_grammar_recheck_counts_only_the_first_return_on_a_later_day_and_the_same_target():
    from kanamemory.browse_bank.progress import lesson_progress
    from kanamemory.browse_bank.service import _formal_answer_progress

    start = datetime(2026, 1, 1, 23, tzinfo=timezone.utc)
    now = start + timedelta(days=10)

    def event(hours, prompt, *, outcome="correct", hint=False, target="です", answer="说明情况"):
        index = prompt.index(target)
        span = dict(start=index, end=index + len(target), quote=target)
        q = dict(kind="grammar_meaning", input_mode="choice", prompt=prompt, answer=answer,
                 task="这句话中，本课的表达起什么作用？", practice=dict(reviewed=True, target_spans=[span]))
        return dict(unit_id="u", occurred_at_utc=(start + timedelta(hours=hours)).isoformat(),
                    snapshot_json=json.dumps(q), outcome=outcome, assisted=hint)

    def lines(history, partial=False):
        stats = _formal_answer_progress(history, lambda instant: (instant - timedelta(hours=4)).date(), now)["u"]
        return lesson_progress(dict(family="grammar", units=[{"answer_progress": dict(stats, partial=partial)}]), (), now)

    rows = [event(0, "夏です。"), event(24, "冬です。", outcome="incorrect"), event(26, "冬です。"),
            event(27, "雪です。", hint=True), event(28, "雨です。", outcome="revealed")]
    assert len(lines(rows)) == 3
    rows += [event(48, " 冬です！"), event(49, "雪です。", hint=True), event(50, "雨です。", outcome="incorrect"),
             event(72, "雪です。"), event(73, "雨です。")]
    assert lines(rows)[-1] == "换句时没能独立答对的句子中，3 句在另一天复查，1 句首次复查就无提示答对。"
    assert "记录不全" in lines(rows, partial=True)[-1]
    for changed in (event(48, "冬です。", target="冬"), event(48, "冬です。", answer="询问情况")):
        assert len(lines([*rows[:5], changed, event(73, "冬です。")])) == 3


def test_later_prompts_use_study_day_not_midnight_and_do_not_change_formal_action_counts():
    from kanamemory.browse_bank.progress import lesson_progress
    from kanamemory.browse_bank.service import _formal_answer_progress

    base = datetime(2026, 1, 1, 23, tzinfo=timezone.utc)
    now = base + timedelta(days=1)
    rows = [dict(unit_id="u", occurred_at_utc=(base + timedelta(hours=h)).isoformat(),
                 outcome="correct", assisted=False, snapshot_json=json.dumps(
                    dict(kind="grammar_meaning", input_mode="choice", prompt=prompt)))
            for h, prompt in [(0, "春です。"), (2, "夏です。"), (7, "秋です。")]]
    stats = _formal_answer_progress(rows, lambda t: (t - timedelta(hours=4)).date(), now)["u"]
    assert stats["actions"] == {"选含义": (3, 3)}
    item = dict(family="grammar", units=[{"answer_progress": stats}])
    assert lesson_progress(item, (), now)[-1] == "跨日换句 · 本课选义 1 句，无提示首答对 1 句"


@pytest.mark.parametrize(("outcome", "assisted", "guided", "verdict"), [
    ("correct", False, False, "答对"), ("incorrect", False, False, "未答对"),
    ("correct", True, False, "用过提示"), ("revealed", True, False, "已看答案"),
    ("correct", False, True, "跟练"),
])
def test_recent_guess_followed_by_first_formal_reading_on_a_later_study_day(outcome, assisted, guided, verdict):
    from kanamemory.browse_bank.progress import lesson_progress
    from kanamemory.browse_bank.service import _formal_answer_progress

    base = datetime(2026, 1, 1, 23, tzinfo=timezone.utc)
    now = base + timedelta(days=4)

    def day(t):
        return (t - timedelta(hours=4)).date()

    question = dict(target_id="word:test", ability="reading", kind="vocab_reading_choice", input_mode="choice")

    def receipt(offset, report):
        return dict(occurred_at_utc=(base + timedelta(hours=offset)).isoformat(), outcome="correct",
                    snapshot_json=json.dumps(dict(selection_reason="post_answer_reading_recheck",
                                                  reading_self_report=report, assessment_question=question)))

    def formal(offset, result="correct", help_used=False, guide=False):
        return dict(unit_id="r", occurred_at_utc=(base + timedelta(hours=offset)).isoformat(), outcome=result,
                    assisted=help_used, snapshot_json=json.dumps(dict(question, guided=guide)))

    def line(rows, partial=False):
        stats = _formal_answer_progress(rows, day, now)["r"]
        stats["partial"] = partial
        item = dict(family="word", id="word:test", units=[dict(ability="reading", answer_progress=stats)])
        receipts = [receipt(-48, "forgot"), receipt(0, "guessed"), receipt(100, "unsure")]
        return lesson_progress(item, receipts, now, study_day=day)[-1]

    same_day = formal(2)
    assert "暂无跨日" in line([same_day, formal(100)])
    assert "次日首道" in line([same_day, formal(6)])
    later = [same_day, formal(31, outcome, assisted, guided), formal(32)]
    assert line(later) == f"最近自评「猜对了」后 · 2 天后首道正式读音题 · 选读音 · {verdict}"
    assert "记录不全" in line(later, partial=True)
    assert "记录不全" in line([same_day, dict(formal(10), snapshot_json="{}"), formal(31)])


def test_voluntary_reading_actions_use_separate_receipts(learning_app):
    from kanamemory.browse_bank.progress import lesson_progress
    from kanamemory.learning_evidence import LearningEvidenceStore

    app = learning_app
    now = app._test_clock[0]
    evidence = LearningEvidenceStore(app.store)
    q = dict(target_id="word:test", ability="reading", kind="vocab_reading", input_mode="text",
             selection_reason="post_answer_reading_recheck")
    choice = dict(q, kind="vocab_reading_choice", input_mode="choice")
    for i, (question, result) in enumerate([(q, "incorrect"), (choice, "correct"), (q, "unresolved"),
                                            (dict(q, selection_reason="extra"), "correct"),
                                            (dict(q, target_id="word:other"), "correct"), (q, "correct")]):
        evidence.record_course_practice_exposure(f"reading-recheck:{i}", question, {"status": result},
                                                 now=now + timedelta(minutes=i))
    rev = app.store.read_revision()
    rows = app.store.queries.course_reading_rechecks(q["target_id"])
    assert lesson_progress(dict(family="word", id=q["target_id"]), rows, now + timedelta(minutes=4)) == (
        "读音短练（不计评分） · 写读音 0/1 · 选读音 1/1 · 未判定 1 次",)
    assert app.store.read_revision() == rev


def test_review_self_reports_are_matched_by_source_including_the_next_day_first_answer():
    from kanamemory.browse_bank.display import _answer_lines
    from kanamemory.browse_bank.service import _formal_answer_progress
    from kanamemory.learning_evidence import recheck_event_id

    start = datetime(2026, 1, 3, 7, tzinfo=timezone.utc)
    now = start + timedelta(days=3)

    def formal(name, hours, outcome="correct", kind="vocab_reading_choice"):
        return dict(question_id=name, unit_id="u", occurred_at_utc=(start + timedelta(hours=hours)).isoformat(),
                    outcome=outcome, assisted=False, snapshot_json=json.dumps({"kind": kind, "input_mode": "choice"}))

    def receipt(name, report, instant=start):
        return dict(event_id=recheck_event_id(name), occurred_at_utc=instant.isoformat(), snapshot_json=json.dumps({
            "selection_reason": "post_answer_reading_recheck", "reading_self_report": report}))

    rows = [formal("a", 0, "revealed"), formal("b", 1), formal("c", 25), formal("d", 26),
            formal("e", 36, kind="vocab_meaning"), formal("f", 37, "incorrect"), formal("g", 38)]
    checks = [receipt("other", "guessed"), receipt("b", "guessed"), receipt("c", "unsure"),
              receipt("d", "guessed", now + timedelta(days=1)), receipt("e", "guessed"),
              receipt("f", "guessed"), receipt("g", "typo")]
    stats = _formal_answer_progress(rows, datetime.date, now, rechecks=checks)["u"]
    assert stats["uncertain"] == 2 and stats["correct"] == 5
    lines = _answer_lines(stats)
    assert "其中 2 次自评猜对或不确定" in lines[0]
    assert lines[-2].endswith("作答正确（自评「猜对了」）")
    assert lines[-1] == "第 2 题首次无提示答对（自评「猜对了」） · 次日首题无提示答对（自评「选对了但不确定」）"
    rows.append(formal("h", 39, "revealed"))
    stats = _formal_answer_progress(rows, datetime.date, now, rechecks=checks)["u"]
    assert "after_reveal_report" not in stats
    assert not any("自评" in line for line in _answer_lines(_formal_answer_progress(rows, datetime.date, now)["u"]))


@pytest.mark.parametrize("change,report,reason", [
    ({}, None, "未答对"),
    ({}, "forgot", "自评完全忘了"),
    ({}, "confused", "自评记混了"),
    ({}, "typo", None),
    ({"category": "spelling"}, None, None),
    ({"reading_correct": 1}, None, None),
    ({"outcome": "revealed"}, None, "查看了答案"),
    ({"outcome": "correct", "rating": 3}, "guessed", None),
    ({"kind": "vocab_audio_word"}, None, None),
])
def test_reading_filter_does_not_turn_spelling_or_typing_into_a_reading_error(change, report, reason):
    from kanamemory.browse_bank.service import _last_word_check
    row = dict(ability="reading", kind="vocab_reading", rating=1, outcome="incorrect", category=None,
               reading_correct=None, assisted=False, translated=False)
    actual = _last_word_check(dict(row, **change), report)
    assert actual == (f"上次读音 · {reason}" if reason else None)


@pytest.mark.parametrize("kind", ["vocab_audio_word", "vocab_audio_meaning"])
def test_listening_filter_needs_confirmed_playback_even_on_a_miss(kind):
    from kanamemory.browse_bank.service import _last_word_check
    row = dict(ability="listening", kind=kind, rating=1, outcome="incorrect", played=False,
               previewed=False, assisted=False, translated=False)
    assert _last_word_check(row, None) is None
    assert _last_word_check(dict(row, outcome="revealed"), None) is None
    assert _last_word_check(dict(row, played=True), None) == "上次听词 · 未答对"
    assert _last_word_check(dict(row, played=True, kind="grammar_audio_meaning"), None) is None


@pytest.mark.parametrize("case,reason", [
    ("wrong", "未答对"), ("hint", "用提示后答对"), ("translation", "展开中文后答对"),
    ("correct", None), ("paused", None), ("retracted", None),
])
def test_meaning_filter_tracks_only_the_last_formal_answer_and_never_writes(learning_app, case, reason):
    from kanamemory.learning_evidence import LearningEvidenceStore
    from support.learning_store_fixtures import START, item, question, ready

    app = learning_app
    learning = app.learning_store
    cid = "word:test-records"
    learning.enroll(item(cid, family="word", title="会議", reading="かいぎ", meaning="会议",
                         abilities=["understanding"]), now=START)
    when = ready(learning, cid)
    later = when + timedelta(days=90)
    records = ReadOnlyRecordsService(app.store, learning, None)

    def grade(qid, instant, state):
        q = question(cid, qid, kind="vocab_meaning", prompt="会議", family="word",
                     choices=["会议", "校长"], answer="会议")
        learning.append_questions(q, now=instant)
        if state == "translation":
            learning.save_draft(qid, {}, translation_opened=True)
        correct = state not in ("wrong", "paused", "retracted")
        learning.submit(qid, "会议" if correct else "校长", correct, assisted=state == "hint", now=instant)
        learning.finalize(qid, 3 if correct and state != "hint" else 1, now=instant)

    grade("old", when, "wrong")
    grade("new", later, case)
    assert records.load_page(status_filter="词义待确认", now=when).matched_course_ids == (cid,)
    if case == "paused":
        learning.set_suspended(cid, "understanding", True)
    if case == "retracted":
        event = learning.practice_history(cid, "understanding")[-1]
        LearningEvidenceStore(app.store).retract("course:" + event["event_id"], "invalid", now=later)
    revision = app.store.read_revision()
    filtered = records.load_page(status_filter="词义待确认", now=later, query="会议", offset=50)
    assert records.word_check_counts(now=later) == ((("词义待确认", 1),) if reason else ())
    assert filtered.matched_course_ids == ((cid,) if reason else ())
    if reason:
        assert f"上次词义 · {reason}" in filtered.course_rows[0].button_text
    assert not records.load_page(status_filter="读音待确认", now=later).course_rows
    assert app.store.read_revision() == revision


    detail = records.course_item_detail(cid, now=later, browse_ids=(cid,), status_filter="词义待确认")
    lines = detail.abilities[0].answer_lines
    assert ("最近两次都选了同一个错误答案。" in lines) == (case in ("wrong", "paused"))
    assert ("上一次没答对，这次无提示答对了。" in lines) == (case == "correct")
    if reason:
        assert detail.progress_lines[0] == "上次词义 · " + reason
        assert ("对照这两个意思" in detail.progress_lines[1]) == (case == "wrong")
    else:
        assert not any("上次词义" in line for line in detail.progress_lines)
    plain = records.course_item_detail(cid, now=later)
    assert not any("对照这两个意思" in line for line in plain.progress_lines)
    assert app.store.read_revision() == revision


@pytest.mark.parametrize("case", ["repeat", "different", "correct", "hint", "paused", "retracted", "other"])
def test_spelling_filter_uses_the_last_use_answer_without_inventing_a_reading_error(learning_app, case):
    from kanamemory.learning_evidence import LearningEvidenceStore
    from support.learning_store_fixtures import START, item, question, ready

    app = learning_app
    learning = app.learning_store
    cid = "word:test-spelling"
    learning.enroll(item(cid, family="word", title="書く", reading="かく", meaning="写", abilities=["use"]), now=START)
    when = ready(learning, cid)
    later = when + timedelta(days=90)
    records = ReadOnlyRecordsService(app.store, learning, None)
    for qid, instant, state in (("old", when, "repeat"), ("new", later, case)):
        other = state == "other"
        kind = "vocab_usage" if other else "vocab_orthography"
        q = question(cid, qid, ability="use", kind=kind, prompt="かく", family="word",
                     choices=["書く", "聞く", "見る"], answer="書く")
        learning.append_questions(q, now=instant)
        correct = state in ("hint", "correct")
        text = "書く" if correct else "見る" if state == "different" else "聞く"
        learning.submit(qid, text, correct, assisted=state == "hint", now=instant)
        learning.finalize(qid, 3 if state == "correct" else 1, now=instant)
    assert records.load_page(status_filter="选写法待确认", now=when).matched_course_ids == (cid,)
    if case == "paused":
        learning.set_suspended(cid, "use", True)
    if case == "retracted":
        event = learning.practice_history(cid, "use")[-1]
        LearningEvidenceStore(app.store).retract("course:" + event["event_id"], "invalid", now=later)
    revision = app.store.read_revision()
    expected = case in ("repeat", "different", "hint")
    filtered = records.load_page(status_filter="选写法待确认", now=later)
    assert filtered.matched_course_ids == ((cid,) if expected else ())
    assert records.word_check_counts(now=later) == ((("选写法待确认", 1),) if expected else ())
    detail = records.course_item_detail(cid, now=later, browse_ids=(cid,), status_filter="选写法待确认")
    lines = detail.abilities[0].answer_lines
    if expected:
        assert detail.progress_lines[0] == "上次选写法 · " + ("用提示后答对" if case == "hint" else "未答对")
        assert ("错选项" in detail.progress_lines[1]) == (case == "repeat")
        assert any("选写法" in line for line in lines)
    else:
        assert not any("上次选写法" in line for line in detail.progress_lines)
    assert ("最近两次都选了同一个错误答案。" in lines) == (case in ("repeat", "paused"))
    assert ("最近两次都没答对，两次答案不同。" in lines) == (case == "different")
    assert ("上一次没答对，这次无提示答对了。" in lines) == (case == "correct")
    assert app.store.read_revision() == revision


@pytest.mark.parametrize("ability,change,report,partial,expected", [
    ("reading", "same_written", None, False, "只写不同的部分"),
    ("reading", "same_written", None, True, "先在心里读"),
    ("reading", "same_written", "forgot", False, "遮住"),
    ("reading", "same_choice", "confused", False, "记混"),
    ("listening", "same_choice", None, False, "先重听"),
    ("listening", None, None, False, "跟读一遍再看选项"),
    ("understanding", "different_misses", None, False, "本课例句"),
    ("understanding", "same_choice", None, True, "再对照选项"),
])
def test_direction_advice_uses_the_report_and_only_complete_pairs(ability, change, report, partial, expected):
    from kanamemory.browse_bank.service import _word_suggestion
    row = dict(ability=ability, outcome="incorrect", previewed=True)
    assert expected in _word_suggestion(row, report, dict(recent_change=change, partial=partial))


@pytest.mark.parametrize("case", [
    "once", "twice", "third", "retrieved", "other_task", "paused", "withdrawn_miss",
    "withdrawn_support", "assisted", "translated", "untrusted", "not_recall", "different_reading",
])
def test_recognizing_a_spelling_does_not_clear_a_recent_whole_word_miss(learning_app, monkeypatch, case):
    from kanamemory import learning_evidence
    from support.learning_store_fixtures import START, item, ready, question

    app = learning_app
    learning = app.learning_store
    cid = "word:pending-kana"
    lesson = item(cid, family="word", title="駅", reading="えき", meaning="车站", abilities=["use"])
    learning.enroll(lesson, now=START)
    start = ready(learning, cid)
    monkeypatch.setattr(learning_evidence, "reviewed_question", lambda q: case != "untrusted" or q["id"] != "one")
    records = ReadOnlyRecordsService(app.store, learning, None)
    label = "假名回忆待确认"
    miss = _kana_recall_snapshot(cid, "miss")
    if case == "not_recall":
        miss.pop("practice")
    if case == "different_reading":
        miss.update(answer="えん", accepted_answers=["えん"])
    learning.append_questions(miss, now=start)
    learning.submit("miss", "えぎ", False, now=start)
    learning.finalize("miss", 1, now=start)

    def spelling(key):
        return question(cid, key, ability="use", kind="vocab_orthography", prompt="えき",
                        family="word", choices=["駅", "道"], answer="駅")

    steps = [spelling("one")]
    if case != "once":
        steps.append(spelling("two"))
    if case == "third":
        steps.append(spelling("three"))
    if case == "retrieved":
        steps.append(_kana_recall_snapshot(cid, "retry"))
    if case == "other_task":
        steps[0]["kind"] = "vocab_usage"
    for index, q in enumerate(steps, 1):
        when = start + timedelta(days=90 * index)
        learning.append_questions(q, now=when)
        if case == "translated" and index == 1:
            learning.save_draft(q["id"], {}, translation_opened=True)
        learning.submit(q["id"], q["answer"], True, now=when, assisted=case == "assisted" and index == 1)
        learning.finalize(q["id"], 3, now=when)
    if case == "paused":
        learning.set_suspended(cid, "use", True)
    if case.startswith("withdrawn"):
        ev = learning.practice_history(cid, "use")[int(case == "withdrawn_support")]
        learning_evidence.LearningEvidenceStore(app.store).retract("course:" + ev["event_id"], "invalid", now=when)
    before = app.store.read_revision(), learning.get_unit(cid, "use")
    active = case in ("once", "twice")
    assert records.word_check_counts(now=when) == (((label, 1),) if active else ())
    page = records.load_page(status_filter=label, now=when)
    assert page.matched_course_ids == ((cid,) if active else ())
    detail = records.course_item_detail(cid, now=when, browse_ids=(cid,), status_filter=label)
    if active:
        assert detail.progress_lines[0] == f"上次假名回忆未答对 · 随后选写法答对 {len(steps)} 次"
        assert "自己写出" in detail.progress_lines[1]
        assert "えぎ" not in str(page) and "えぎ" not in str(detail)
    else:
        assert not any("随后选写法" in line for line in detail.progress_lines)
    if case in ("retrieved", "third"):
        assert records.word_check_counts(now=when - timedelta(days=1)) == ((label, 1),)
    assert before == (app.store.read_revision(), learning.get_unit(cid, "use"))


def _kana_recall_snapshot(cid, qid):
    from support.learning_store_fixtures import question
    practice = dict(schema_version=1, task_family="kana_reading_recall", context_id="station",
                    scaffold="retrieval", target_spans=[dict(start=0, end=2, quote="车站")],
                    background_ids=[], reviewed=True)
    return question(cid, qid, kind="vocab_recall", family="word", ability="use", input_mode="text",
                    strict=True, task="写出平假名读音。", prompt="车站", answer="えき",
                    accepted_answers=["えき"], choices=[], practice=practice)


@pytest.mark.parametrize("case", ["repeat", "different", "correct", "hint", "paused", "withdrawn", "ordinary",
                                  "spelling", "cued", "multiple", "guided"])
def test_marked_kana_retrieval_is_its_own_filter_without_creating_a_new_schedule(learning_app, case):
    from kanamemory.learning_evidence import LearningEvidenceStore
    from support.learning_store_fixtures import START, item, question, ready

    app = learning_app
    learning = app.learning_store
    cid = "word:form-review"
    learning.enroll(item(cid, family="word", title="駅", reading="えき", meaning="车站", abilities=["use"]), now=START)
    when = ready(learning, cid)
    later = when + timedelta(days=90)
    records = ReadOnlyRecordsService(app.store, learning, None)
    for qid, instant, state in (("old", when, "repeat"), ("new", later, case)):
        q = _kana_recall_snapshot(cid, qid)
        if state == "ordinary":
            q.pop("practice")
        elif state == "cued":
            q["practice"]["scaffold"] = "cued"
        elif state == "multiple":
            q["accepted_answers"].append("駅")
        elif state == "guided":
            q["guided"] = True
            with pytest.raises(ValueError, match="Guided questions"):
                learning.append_questions(q, now=instant)
            assert records.load_page(status_filter="假名回忆待确认", now=later).matched_course_ids == (cid,)
            return
        elif state == "spelling":
            q = question(cid, qid, ability="use", kind="vocab_orthography", prompt="えき", family="word",
                         choices=["駅", "道"], answer="駅")
        learning.append_questions(q, now=instant)
        correct = state in ("hint", "correct")
        answer = {"different": "えけ", "spelling": "道"}.get(state, "えき" if correct else "えぎ")
        learning.submit(qid, answer, correct, assisted=state == "hint", now=instant)
        learning.finalize(qid, 3 if state == "correct" else 1, now=instant)
    label = "假名回忆待确认"
    assert records.load_page(status_filter=label, now=when).matched_course_ids == (cid,)
    if case == "paused":
        learning.set_suspended(cid, "use", True)
    if case == "withdrawn":
        event = learning.practice_history(cid, "use")[-1]
        LearningEvidenceStore(app.store).retract("course:" + event["event_id"], "invalid", now=later)
    revision = app.store.read_revision()
    expected = case in ("repeat", "different", "hint")
    page = records.load_page(status_filter=label, now=later)
    assert page.matched_course_ids == ((cid,) if expected else ())
    assert not records.load_page(status_filter="读音待确认", now=later).course_rows
    counts = ((label, 1),) if expected else (("选写法待确认", 1),) if case == "spelling" else ()
    assert records.word_check_counts(now=later) == counts
    detail = records.course_item_detail(cid, now=later, browse_ids=(cid,), status_filter=label)
    assert "えぎ" not in str(detail) and "えけ" not in str(page)
    lines = detail.abilities[0].answer_lines
    if expected:
        assert detail.progress_lines[0] == "上次假名回忆 · " + ("用提示后答对" if case == "hint" else "未答对")
        assert ("只写不同的部分" in detail.progress_lines[1]) == (case == "repeat")
    else:
        assert not any("上次假名回忆" in s for s in detail.progress_lines)
    assert ("最近两次写的读音相同，和本课读音不同。" in lines) == (case in ("repeat", "paused"))
    assert ("最近两次都没答对，两次答案不同。" in lines) == (case == "different")
    assert ("上一次没答对，这次无提示答对了。" in lines) == (case == "correct")
    assert app.store.read_revision() == revision


def test_kana_recall_filter_ignores_malformed_or_non_reading_evidence():
    from kanamemory.browse_bank.service import _kana_recall_card, _last_word_check
    q = _kana_recall_snapshot("word:station", "last")
    row = dict(ability="use", content_id=q["target_id"], kind="vocab_recall", outcome="incorrect",
               snapshot_json=json.dumps(q), category=None, reading_correct=None)
    assert _last_word_check(row, None) == "上次假名回忆 · 未答对"
    current = {"id": q["target_id"], "reading": "えき"}
    for title, reading, prompt in (("朝ご飯", "あさごはん", "朝ご飯"), ("いずれ", "いずれ", "任何一个，常接「も」")):
        marked = dict(q, prompt=prompt, answer=reading, accepted_answers=[reading])
        marked["practice"] = dict(q["practice"], target_spans=[dict(start=0, end=len(prompt), quote=prompt)])
        assert _kana_recall_card(dict(row, snapshot_json=json.dumps(marked)),
                                 dict(current, title=title, reading=reading)) == (prompt, reading)
    assert _kana_recall_card(row, current) == ("车站", "えき")
    scoped = dict(q, task="写出该词（名词“车站”，非动词）对应的日语平假名读音。")
    cue, _ = _kana_recall_card(dict(row, snapshot_json=json.dumps(scoped)), current)
    assert "非动词" in cue and "车站" in cue
    leak = dict(q, task="写出读音「えき」。")
    assert not _kana_recall_card(dict(row, snapshot_json=json.dumps(leak)), current)
    assert not _kana_recall_card(row, dict(current, reading="あき"))
    assert not _kana_recall_card(row, dict(current, revision="changed"))
    assert _kana_recall_card(row, dict(current, revision="v1")) == ("车站", "えき")
    assert not _kana_recall_card(row, dict(current, personal_reading={"pending": True}))
    for change in (dict(prompt="车站（えき）"), dict(prompt_visible=False), dict(prompt="エキ"), dict(prompt="ｴｷ"),
                   dict(prompt="车站（ｴ・キ）"), dict(prompt="车站 · え…")):
        assert not _kana_recall_card(dict(row, snapshot_json=json.dumps(dict(q, **change))), current)
    for change in (dict(snapshot_json="bad"), dict(snapshot_json="{}"), dict(category="spelling"),
                   dict(snapshot_json=json.dumps(dict(q, guided=True))),
                   dict(content_id="other"), dict(reading_correct=1)):
        assert not _last_word_check(dict(row, **change), None)


@pytest.mark.parametrize("case,detail", [
    ("miss", "未答对"), ("hint", "用过提示"), ("translated", "用过提示"), ("revealed", "已看答案"),
    ("correct", "无提示答对"), ("different", None), ("missing", None), ("guided", None), ("spelling", None),
])
def test_kana_recall_followup_keeps_the_first_later_attempt_across_other_use_questions(case, detail):
    from kanamemory.browse_bank.display import _answer_lines
    from kanamemory.browse_bank.service import _formal_answer_progress
    start = datetime(2026, 1, 5, 10, tzinfo=timezone.utc)
    now = start + timedelta(days=3)

    def event(hours, state):
        q = _kana_recall_snapshot("word:station", f"recall-{hours}")
        if state == "other":
            q.update(kind="vocab_orthography", input_mode="choice", choices=["駅", "道"], answer="駅")
            q.pop("practice")
        elif state == "different":
            q.update(answer="あき", accepted_answers=["あき"])
        elif state == "guided":
            q["guided"] = True
        outcome = "revealed" if state == "revealed" else "incorrect" if state in ("miss", "spelling") else "correct"
        result = dict(outcome=outcome, presentation={"translation_opened": state == "translated"},
                      answered_text=q["answer"] if outcome == "correct" else "えぎ")
        if state == "missing":
            result.pop("presentation")
        if state == "spelling":
            result["error_category"] = "spelling"
        return dict(unit_id="u", question_id=q["id"], occurred_at_utc=(start + timedelta(hours=hours)).isoformat(),
                    snapshot_json=json.dumps(q), result_json=json.dumps(result),
                    assisted=state == "hint", outcome=outcome, rating=3 if outcome == "correct" else 1)

    rows = [event(0, "correct"), event(1, "miss"), event(24, "other"), event(48, case), event(49, "correct")]
    stats = _formal_answer_progress(rows, datetime.date, now)["u"]
    assert "えぎ" not in str(stats) and "えき" not in str(stats)
    assert not any("首道假名回忆" in line for line in _answer_lines(dict(stats, partial=True)))
    lines = [line for line in _answer_lines(stats) if "首道假名回忆" in line]
    assert lines == ([f"首次独立写对本课读音后 · 2 天后首道假名回忆 · {detail}"] if detail else [])
    for return_state, label in (("translated", "用过提示"), ("correct", "无提示答对"), ("revealed", "已看答案"),
                                ("different", None), ("missing", None), ("guided", None), ("miss", "未答对")):
        later = [*rows, event(72, "other"), event(73, return_state), event(74, "correct")]
        revisit = _formal_answer_progress(later, datetime.date, start + timedelta(days=4))["u"]
        expected = bool(label and detail and detail != "无提示答对")
        assert bool(revisit.get("kana_revisit")) == expected
        if expected:
            assert f"再做假名回忆 · 次日首题 · {label}" in _answer_lines(revisit)
        assert not any("再做假名回忆" in line for line in _answer_lines(dict(revisit, partial=True)))
    rows.pop(2)
    rows[2] = event(24, "correct")
    first_day = _formal_answer_progress(rows, datetime.date, now)["u"]
    assert any("次日首道假名回忆 · 无提示答对" in line for line in _answer_lines(first_day))


@pytest.mark.parametrize("case, expected", [
    ("correct", "无提示答对"), ("incorrect", "未答对"), ("translated", "用过提示"), ("help", "用过提示"),
    ("revealed", "看了答案"), ("spelling", "读音对应，写法待核对"), ("again", "答对后选了再学一次"),
    ("stale", None), ("missing", None), ("foreign", None), ("guided", None), ("ordinary", None),
])
def test_targeted_kana_retry_is_reported_separately_from_an_ordinary_success(case, expected):
    from kanamemory.browse_bank.display import _answer_lines
    from kanamemory.browse_bank.service import _formal_answer_progress
    now = datetime(2026, 1, 5, tzinfo=timezone.utc)
    item = dict(id="word:station", revision="v1", reading="えき")

    def event(key, state):
        q = _kana_recall_snapshot(item["id"], key)
        if state != "ordinary":
            q["selection_reason"] = "kana_recovery"
        if state == "stale":
            q["revision"] = "old"
        if state == "guided":
            q["guided"] = True
        outcome = state if state in ("revealed", "incorrect") else "incorrect" if state == "spelling" else "correct"
        result = dict(outcome=outcome, presentation={"translation_opened": state == "translated"},
                      answered_text="えき" if outcome == "correct" else "えぎ")
        if state == "missing":
            result.pop("presentation")
        if state == "spelling":
            result.update(reading_correct=True, spelling_correct=False, error_category="spelling")
        return dict(unit_id="u", question_id="other" if state == "foreign" else key, occurred_at_utc=now.isoformat(),
                    snapshot_json=json.dumps(q), result_json=json.dumps(result), assisted=state == "help",
                    outcome=outcome, rating=3 if outcome == "correct" and state != "again" else 1)

    rows = [event("retry", case), event("next", "ordinary")]
    stats = _formal_answer_progress(rows, datetime.date, now, item=item)["u"]
    lines = [line for line in _answer_lines(stats) if "上次整词读音回访" in line]
    assert lines == (["上次整词读音回访 · " + expected] if expected else [])
    assert "えぎ" not in str(stats)
    assert not any("整词读音回访" in s for s in _answer_lines(dict(stats, partial=True)))
    rows.append(event("later", "missing"))
    assert not _formal_answer_progress(rows, datetime.date, now, item=item)["u"].get("kana_recovery")


def test_recent_word_change_compares_only_the_last_pair_with_known_conditions():
    from kanamemory.browse_bank.display import _answer_lines
    from kanamemory.browse_bank.service import _formal_answer_progress
    from kanamemory.learning_evidence import recheck_event_id

    now = datetime(2026, 1, 5, tzinfo=timezone.utc)

    def answer(i, text="さかな", *, unit="u", kind="vocab_reading_choice", mode="choice", hint=False,
               presentation=None, outcome="incorrect", rating=3, extra=None, **changes):
        question = dict(family="word", target_id="sample", kind=kind, input_mode=mode, answer="さくら",
                        choices=["さくら", "さかな", "さとう"])
        question.update(changes)
        result = dict(answered_text=text, outcome=outcome, presentation=presentation or {})
        result.update(extra or {})
        return dict(question_id=str(i), unit_id=unit, occurred_at_utc=(now + timedelta(hours=i)).isoformat(),
                    snapshot_json=json.dumps(question), result_json=json.dumps(result),
                    assisted=hint, outcome=outcome, rating=rating)

    def summarize(*rows, reports=()):
        checks = [dict(event_id=recheck_event_id(str(i)), occurred_at_utc=now.isoformat(),
                       snapshot_json=json.dumps(dict(selection_reason="post_answer_reading_recheck",
                                                     reading_self_report=report))) for i, report in reports]
        stats = _formal_answer_progress(rows, datetime.date, now, rechecks=checks)["u"]
        assert "さかな" not in str(stats)
        assert not any("最近两次" in s for s in _answer_lines(dict(stats, partial=True)))
        return stats.get("recent_change")

    first, last = answer(-2), answer(0)
    correct = answer(0, "さくら", outcome="correct")
    assert summarize(first, answer(-1, unit="other"), last, answer(1)) == "same_choice"
    assert summarize(first, answer(0, "さとう")) == "different_misses"
    assert summarize(first, correct) == "after_miss"
    assert summarize(first, correct, reports=[(0, "guessed")]) is None
    assert summarize(first, correct, reports=[(-2, "typo")]) is None
    assert summarize(answer(-1, "さくら", outcome="correct"), correct, reports=[(-1, "unsure")]) == "after_unsure"
    assert summarize(answer(-1, hint=True), correct) == "after_supported"
    assert summarize(answer(-1, presentation={"translation_opened": True}), correct) == "after_supported"
    assert summarize(first, answer(0, "さくら", outcome="correct", rating=1)) is None
    typed = dict(kind="vocab_reading", mode="text")
    assert summarize(answer(-1, **typed), answer(0, **typed)) == "same_written"
    alternate = [answer(i, "さくじつ", **typed, answer="きのう") for i in (-1, 0)]
    comparison = _answer_lines(_formal_answer_progress(alternate, datetime.date, now)["u"])
    assert "最近两次写的读音相同，和题目要求的读音不同。" in comparison
    assert not any("错误读音" in s or "さくじつ" in s for s in comparison)
    reading = dict(revision="one", ability="reading")
    middle = answer(-1, **typed, **reading)
    assert summarize(answer(-2, **reading), middle, answer(0, **reading)) == "same_choice"
    assert summarize(answer(-2, outcome="revealed", **reading), middle,
                     answer(0, "さくら", outcome="correct", **reading)) == "after_revealed"
    for other in (answer(-1, **typed, revision="old", ability="reading"), answer(-1, **typed, **reading, guided=True),
                  answer(-1, **typed, **reading, target_id="elsewhere"), answer(-1, **typed, **reading, text="")):
        assert summarize(answer(-2, **reading), other, answer(0, **reading)) is None
    for change in (typed, dict(guided=True), dict(target_id="other"), dict(kind="vocab_meaning"),
                   dict(extra={"reading_correct": True}), dict(extra={"error_category": "spelling"}),
                   dict(answer="さとう"), dict(text=""), dict(text="missing"), dict(hint=True),
                   dict(extra={"presentation": None}), dict(family="grammar")):
        assert summarize(first, answer(-1, **change), last) is None
    listen = dict(kind="vocab_audio_word", presentation=dict(audio_used=True, options_before_audio=False))
    assert summarize(answer(-1, **listen), answer(0, **listen)) == "same_choice"
    for p in ({}, {"audio_used": True}, {"audio_used": False, "options_before_audio": False},
              {"audio_used": True, "options_before_audio": True}):
        assert summarize(answer(-1, **listen), answer(0, kind="vocab_audio_word", presentation=p)) is None


def test_small_kana_with_only_a_review_remains_browsable(learning_app):
    app = learning_app
    with ContentRepository(CONTENT) as repo:
        app.repo = repo
        kana = next(k for k in repo.kana_headers() if k["category"] == "small" and k["hiragana"])
        svc = ReadOnlyRecordsService(app.store, app.learning_store, repo)
        assert kana["id"] not in svc.all_kana_ids()
        app.store.record_review(kana["id"], "kana_romaji", "hiragana", 3,
                                now=app._test_clock[0] - timedelta(hours=2))
        revision = app.store.read_revision()
        assert kana["id"] in svc.all_kana_ids()
        for query in (kana["id"], kana["hiragana"]):
            page = svc.load_page(active_tab="kana", query=query)
            assert any(row.content_id == kana["id"] for row in page.kana_rows)
        assert svc.kana_detail(kana["id"]).cards
        assert app.store.read_revision() == revision


@pytest.mark.parametrize("action", ["recall", "spelling"])
@pytest.mark.parametrize("last", ["same", "different", "correct", "withdrawn"])
def test_record_advice_compares_the_same_task_across_the_other_use_direction(learning_app, action, last):
    from kanamemory.learning_evidence import LearningEvidenceStore
    from support.learning_store_fixtures import START, item, ready, question
    app, learning = learning_app, learning_app.learning_store
    cid = "word:alternating"
    learning.enroll(item(cid, family="word", title="駅", reading="えき", meaning="车站", abilities=["use"]), now=START)
    start = ready(learning, cid)
    records = ReadOnlyRecordsService(app.store, learning, None)
    for i in range(3):
        instant = start + timedelta(days=i * 90)
        recall = (action == "recall") == (i != 1)
        if recall:
            q = _kana_recall_snapshot(cid, f"attempt-{i}")
            wrong = ("えぎ", "えけ")
        else:
            q = question(cid, f"attempt-{i}", kind="vocab_orthography", family="word", ability="use",
                         prompt="えき", choices=["駅", "道", "山"], answer="駅")
            wrong = ("道", "山")
        learning.append_questions(q, now=instant)
        correct = i == 2 and last == "correct"
        text = q["answer"] if correct else wrong[int(i == 2 and last == "different")]
        learning.submit(q["id"], text, correct, now=instant)
        learning.finalize(q["id"], 3 if correct else 1, now=instant)
        if i == 1:
            label = "假名回忆待确认" if recall else "选写法待确认"
            assert records.word_check_counts(now=instant) == ((label, 1),)
    if last == "withdrawn":
        middle = learning.practice_history(cid, "use")[1]
        LearningEvidenceStore(app.store).retract("course:" + middle["event_id"], "invalid", now=instant)
    before = app.store.read_revision(), learning.history()
    action_name = "假名回忆" if action == "recall" else "选写法"
    label = action_name + "待确认"
    detail = records.course_item_detail(cid, now=instant, browse_ids=(cid,), status_filter=label)
    lines = detail.abilities[0].answer_lines
    assert "えぎ" not in str(detail)
    assert records.word_check_counts(now=instant) == (() if last == "correct" else ((label, 1),))
    if last == "withdrawn":
        assert not any("最近两次" in line for line in lines)
    else:
        comparison, = [line for line in lines if line.startswith(action_name + " · ")]
        if last == "same":
            assert ("本课读音不同" if action == "recall" else "同一个错误答案") in comparison
            assert ("只写不同的部分" if action == "recall" else "错选项") in detail.progress_lines[1]
        elif last == "different":
            assert "两次答案不同" in comparison
            assert ("逐拍核对" if action == "recall" else "本课例句") in detail.progress_lines[1]
        else:
            assert "这次无提示答对" in comparison
    assert (app.store.read_revision(), learning.history()) == before


def test_read_only_records_service_course_kana_and_history(learning_app):
    app = learning_app
    with ContentRepository(CONTENT) as repo:
        app.repo = repo
        t0 = app._test_clock[0] - timedelta(hours=2)
        item, active = _first_lesson_with_questions("grammar")
        app.learning_store.enroll(item, now=t0)
        app.learning_store.mark_instruction_exposed(item["id"], now=t0)
        intro = ReadOnlyRecordsService(app.store, app.learning_store, app.repo).course_item_detail(item["id"], now=t0)
        assert intro.progress_lines == ("规则讲解 · 已展示", "辨认含义 · 暂无独立答对记录")
        assert not any("待介绍" in ab.title_line or ab.schedule_line for ab in intro.abilities)
        app.learning_store.advance_instruction(item["id"], "intro_done", now=t0)
        app.learning_store.advance_instruction(item["id"], "guide_correct", now=t0)
        first_ab = item["abilities"][0]

        # Queue one real course question, submit it unrated, and archive it to exercise archived_attempts + history!
        kind, variant = next(((k, v) for k, v in active if learning_questions.KIND_ABILITIES.get(k) == first_ab), active[0])
        q = learning_questions.build_learning_question(item, kind, variant=variant)
        q["id"] = "q-ro-hist-1"
        app.learning_store.append_questions(q, now=t0 + timedelta(minutes=1))
        app.learning_store.submit(q["id"], q["answer"], True, outcome="correct", now=t0 + timedelta(minutes=2))
        archive_previous_rounds(app.store, now=t0 + timedelta(minutes=5))

        # Also complete one rated course event.
        q2 = learning_questions.build_learning_question(item, kind, variant=variant)
        q2["id"] = "q-ro-hist-2"
        app.learning_store.append_questions(q2, now=t0 + timedelta(minutes=6))
        app.learning_store.submit(q2["id"], q2["answer"], True, outcome="correct", now=t0 + timedelta(minutes=7))
        app.learning_store.finalize(q2["id"], 3, now=t0 + timedelta(minutes=8))

        app.learning_store.set_suspended(item["id"], first_ab, True)

        # Seed one kana review.
        kana_item = _reviewable_kana(app.repo)
        app.store.record_review(kana_item["id"], "kana_romaji", "hiragana", 3, now=t0)

        svc = ReadOnlyRecordsService(app.store, app.learning_store, app.repo)
        course_page = svc.load_page(active_tab="course", now=app._test_clock[0])
        assert any(r.content_id == item["id"] for r in course_page.course_rows)
        paused_page = svc.load_page(active_tab="course", status_filter="有暂停", now=app._test_clock[0])
        assert any(r.content_id == item["id"] for r in paused_page.course_rows)

        course_detail = svc.course_item_detail(item["id"], now=app._test_clock[0])
        assert course_detail.content_id == item["id"]
        assert any("已暂停" in ab.title_line for ab in course_detail.abilities)
        assert any(ab.latest_rating_line and "记住了" in ab.latest_rating_line for ab in course_detail.abilities)
        assert course_detail.progress_lines[0] == "规则讲解 · 已展示"
        lines, = [ab.answer_lines for ab in course_detail.abilities if ab.answer_lines]
        assert lines[0] == "无提示答对 1/1 次"
        assert lines[1].endswith(" 1/1")
        assert lines[-1] == "第 1 题首次无提示答对 · 待次日复测"

        kana_page = svc.load_page(active_tab="kana", query=kana_item["romaji"])
        assert any(r.content_id == kana_item["id"] for r in kana_page.kana_rows)
        kana_detail = svc.kana_detail(kana_item["id"])
        assert kana_detail.content_id == kana_item["id"]
        assert kana_detail.cards

        history_page = svc.load_page(active_tab="history")
        sources = {row.source_label for row in history_page.history_rows}
        assert "课程评分" in sources
        assert "假名评分" in sources
        assert "未评级作答" in sources

        arch_only = svc.load_page(active_tab="history", status_filter="未评级作答")
        assert arch_only.history_rows and all(r.source_label == "未评级作答" for r in arch_only.history_rows)


# ------------------------------------------------------------------ UI & strict read-only invariant tests


def _listening_snapshot(cid, qid, kind="vocab_audio_meaning", *, voice="えき", title="駅", meaning="车站"):
    from support.learning_store_fixtures import question
    answer = title if kind == "vocab_audio_word" else meaning
    return question(cid, qid, family="word", kind=kind, ability="listening", prompt="请听单词",
                    task="听后选一项。", audio_text=voice, choices=[answer, "山"], strict=True,
                    accepted_answers=[answer], answer=answer)


def test_listening_record_requires_the_exact_heard_lesson_and_one_answer():
    from kanamemory.browse_bank.service import _listening_recall_card
    cid = "word:station"
    item = dict(id=cid, reading="えき", revision="v1", title="駅")
    q = _listening_snapshot(cid, "q")

    def card(snapshot, current=item, played=True):
        return _listening_recall_card(dict(kind=snapshot["kind"], played=played, snapshot_json=json.dumps(snapshot)),
                                      current)

    assert card(q) == ("先听，再想本课词义。", "えき\n车站")
    assert not card(q, played=False)
    for change in (dict(reading="えぎ"), dict(revision="other"), dict(id="different"),
                   dict(personal_reading={"pending": True})):
        assert not card(q, dict(item, **change))
    for change in (dict(ability="reading"), dict(kind="vocab_meaning"), dict(choices=["车站"]),
                   dict(audio_text="駅（えき）"), dict(guided=True), dict(answer="未知"),
                   dict(accepted_answers=["车站", "山"], strict=False)):
        assert not card(dict(q, **change))
    spelling = _listening_snapshot(cid, "s", kind="vocab_audio_word")
    assert card(spelling) == ("先听，再想本课写法。", "えき")
    assert not card(spelling, dict(item, title="液"))


@pytest.mark.parametrize("kind", ["vocab_audio_meaning", "vocab_audio_word"])
def test_listening_recall_awaits_completion_and_discards_old_buttons_and_playbacks(learning_app, kind):
    import asyncio
    from support.learning_store_fixtures import START, item, ready
    app, store = learning_app, learning_app.learning_store
    cid = "word:heard"
    store.enroll(item(cid, family="word", title="駅", reading="えき", meaning="车站",
                      abilities=["listening"]), now=START)
    when = ready(store, cid)
    q = _listening_snapshot(cid, "first", kind)
    store.append_questions(q, now=when)
    store.save_draft("first", {"audio_ok": True, "options_before_audio": False})
    store.submit("first", "山", False, now=when)
    store.finalize("first", 1, now=when)
    app._test_clock[0] = when + timedelta(days=1)
    before = app.store.read_revision(), store.history()
    pending = []
    app.loop.create_task = pending.append

    def open_list():
        app.show_records_browse(active_tab="course", status_filter="听词待确认", query="车站")

    def press(caption):
        control = _button_by_text(app.body, caption)
        assert control, text_of(app.body)
        control.on_press(control)
        return control

    def covered():
        assert not any(t in text_of(app.body) for t in ("车站", "駅", "えき", "山", "上次听词"))

    app.platform.tts_ready = False
    open_list()
    assert "先听再想" not in text_of(app.body)
    app.platform.tts_ready = True
    open_list()
    initial = text_of(app.body)
    press("先听再想 · 本页 1 词")
    covered()
    assert "核对听到的词" not in text_of(app.body) and not pending
    app.platform.play.side_effect = [RuntimeError("failure"), None, None]
    old = press("播放单词")
    old.on_press(old)
    assert "正在播放" in text_of(app.body) and len(pending) == 1
    asyncio.run(pending.pop())
    covered()
    assert "播放未完成" in text_of(app.body) and "核对听到的词" not in text_of(app.body)
    press("重新播放")
    asyncio.run(pending.pop())
    covered()
    assert "重听" in text_of(app.body)
    verify = press("核对听到的词")
    assert "駅" in text_of(app.body) and "えき" in text_of(app.body) and "山" not in text_of(app.body)
    assert ("车站" in text_of(app.body)) == (kind == "vocab_audio_meaning")
    press("遮住再听")
    verify.on_press(verify)
    covered()
    app.platform.stop.reset_mock()
    press("返回记录列表")
    app.platform.stop.assert_called_once()
    asyncio.run(pending.pop())
    assert text_of(app.body) == initial and app.platform.play.await_count == 2
    assert all(call.args == ("えき",) for call in app.platform.play.await_args_list)

    async def late():
        started = asyncio.Event()
        finish = asyncio.Event()

        async def slow(text):
            started.set()
            await finish.wait()

        app.platform.play.side_effect = slow
        press("先听再想")
        press("播放单词")
        task = asyncio.create_task(pending.pop())
        await asyncio.wait_for(started.wait(), timeout=3)
        press("返回记录列表")
        press("先听再想")
        finish.set()
        await task
        covered()
        assert "播放单词" in text_of(app.body) and "核对听到的词" not in text_of(app.body)

    asyncio.run(late())
    assert (app.store.read_revision(), store.history()) == before


def test_listening_recall_stop_skip_and_interruption_never_unlock_another_word(learning_app):
    import asyncio
    from support.learning_store_fixtures import START, item, ready
    app, store = learning_app, learning_app.learning_store
    for i, (title, reading, meaning) in enumerate((("駅", "えき", "车站"), ("車", "くるま", "汽车"))):
        cid = "word:heard-" + str(i)
        store.enroll(item(cid, family="word", title=title, reading=reading, meaning=meaning,
                          abilities=["listening"]), now=START)
        when = ready(store, cid) + timedelta(minutes=i)
        q = _listening_snapshot(cid, "heard-" + str(i), voice=reading, title=title, meaning=meaning)
        store.append_questions(q, now=when)
        store.save_draft(q["id"], {"audio_ok": True, "options_before_audio": True})
        store.submit(q["id"], meaning, True, now=when)
        store.finalize(q["id"], 3, now=when)
    app._test_clock[0] = when + timedelta(days=1)
    before = app.store.read_revision(), store.history()
    app.platform.tts_ready = True
    pending = []
    app.loop.create_task = pending.append

    def press(caption):
        control = _button_by_text(app.body, caption)
        assert control, text_of(app.body)
        control.on_press(control)
        return control

    app.show_records_browse(active_tab="course", status_filter="听词待确认")
    press("先听再想 · 本页 2 词")
    press("播放单词")
    stop = press("停止播放")
    assert "核对听到的词" not in text_of(app.body)
    asyncio.run(pending.pop())
    app.platform.play.assert_not_awaited()
    press("播放单词")
    app._audio_serial += 1
    asyncio.run(pending.pop())
    assert "播放未完成" in text_of(app.body) and "核对听到的词" not in text_of(app.body)
    press("重新播放")
    app.platform.play.side_effect = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(pending.pop())
    assert "重新播放" in text_of(app.body) and "核对听到的词" not in text_of(app.body)
    app.platform.play.side_effect = None

    async def skip():
        started, finish = asyncio.Event(), asyncio.Event()

        async def blocked(text):
            assert text == "くるま"
            started.set()
            await finish.wait()

        app.platform.play.side_effect = blocked
        press("重新播放")
        task = asyncio.create_task(pending.pop())
        await asyncio.wait_for(started.wait(), timeout=3)
        press("下一个词")
        stop.on_press(stop)
        finish.set()
        await task
        assert "2/2" in text_of(app.body) and "核对听到的词" not in text_of(app.body)

    asyncio.run(skip())
    app.platform.play.side_effect = None
    press("播放单词")
    asyncio.run(pending.pop())
    app.platform.play.assert_awaited_with("えき")
    press("核对听到的词")
    assert "车站" in text_of(app.body) and "汽车" not in text_of(app.body)
    assert (app.store.read_revision(), store.history()) == before


def _visual_exercise(kind):
    reading = kind != "vocab_orthography"
    ability = "reading" if reading else "use"
    item = dict(id="word:make", family="word", revision="v1", title="作る", reading="つくる", meaning="制作",
                abilities=[ability], instruction={"title": "作る", "meaning": "制作"})
    if kind == "vocab_reading_choice":
        from support.learning_store_fixtures import question
        q = question(item["id"], family="word", kind=kind, prompt="作る", ability=ability, task="読み方",
                     answer="つくる", choices=["つくる", "くれる"], accepted_answers=["つくる"], strict=True)
        return item, q, "作る", "くれる"
    word, answer = ("作った", "つくった") if reading else ("つくった", "作った")
    wrong = "かった" if reading else "買った"
    prompt = f"昨日、夕飯を{word}。"
    start = prompt.index(word)
    meta = dict(schema_version=1, reviewed=True, context_id="dinner", background_ids=[],
                task_family="contextual_reading" if reading else "contextual_orthography",
                scaffold="retrieval" if reading else "recognition",
                target_spans=[dict(start=start, end=start + len(word), quote=word)])
    template = dict(prompt=prompt, task="标记部分怎么读？" if reading else "选出标记词的写法。",
                    choices=[] if reading else [answer, wrong], answer=answer, strict=True, accepted_answers=[answer],
                    feedback="隐藏反馈", input_mode="text" if reading else "choice", practice=meta)
    item["question_templates"] = {kind: [template]}
    return item, learning_questions.build_learning_question(item, kind, variant=0), f"昨日、夕飯を【{word}】。", wrong


@pytest.mark.parametrize("kind", ["vocab_reading_choice", "vocab_reading", "vocab_orthography"])
def test_visual_recall_only_from_current_visible_review(kind):
    from kanamemory.browse_bank.service import _visual_word_card
    item, q, cue, _ = _visual_exercise(kind)

    def card(snapshot, lesson=item):
        return _visual_word_card(dict(snapshot_json=json.dumps(snapshot), kind=kind, ability=q["ability"]), lesson)

    assert cue in card(q)[0] and card(q)[1] == q["answer"]
    for change in (dict(prompt_visible=False), dict(audio_only=True), dict(guided=True), dict(requires_audio=True),
                   dict(strict=False), dict(revision="old"), dict(target_id="other"), dict(ability="listening"),
                   dict(answer="別"), dict(prompt=q["prompt"] + q["answer"])):
        assert card(dict(q, **change)) is None
    assert card(q, dict(item, personal_reading={"pending": True})) is None
    if kind != "vocab_reading_choice":
        assert card(dict(q, variant=1)) is None
        assert card(dict(q, practice=dict(q["practice"], reviewed=False))) is None
    if kind != "vocab_reading":
        assert card(dict(q, choices=[q["answer"]] * 2)) is None


@pytest.mark.parametrize("kind", ["vocab_reading_choice", "vocab_reading", "vocab_orthography"])
def test_visual_sheet_retains_exact_form_and_keeps_draft_private(learning_app, kind):
    from support.learning_store_fixtures import START, ready
    app, store = learning_app, learning_app.learning_store
    item, q, cue, wrong = _visual_exercise(kind)
    cid = item["id"]
    store.enroll(item, now=START)
    when = ready(store, cid)
    store.append_questions(q, now=when)
    store.submit(q["id"], wrong, False, now=when)
    store.finalize(q["id"], 1, now=when)
    later = when + timedelta(days=1)
    app._test_clock[0] = later
    app.platform.tts_ready = True
    plays = []
    app.speak_reviewed_parts = lambda parts, pauses, *, current: plays.append((parts, pauses, current))
    before = app.store.read_revision(), store.history()
    status, focus = ("选写法待确认", "写法") if kind == "vocab_orthography" else ("读音待确认", "读音")
    app.show_records_browse(active_tab="course", status_filter=status, query="制作")
    initial = text_of(app.body)

    def press(caption):
        button = _button_by_text(app.body, caption)
        assert button is not None, text_of(app.body)
        button.on_press(button)
        return button

    press(f"遮住{focus}回想 · 本页 1 词")
    assert cue in text_of(app.body) and "不计分" in text_of(app.body)
    assert not any(s in text_of(app.body) for s in ("制作", wrong, q["answer"], "听本课读音", "听标记处读音", "隐藏反馈"))
    reveal = press(f"核对{focus}")
    assert q["answer"] in text_of(app.body) and wrong not in text_of(app.body)
    assert ("听本课读音" in text_of(app.body)) == (kind == "vocab_reading_choice")
    assert ("听标记处读音" in text_of(app.body)) == (kind == "vocab_reading")
    if kind != "vocab_orthography":
        listen = press("听本课读音" if kind == "vocab_reading_choice" else "听标记处读音")
        assert plays[0][:2] == ((q["answer"],), ()) and plays[0][2]()
    press("再遮一次")
    reveal.on_press(reveal)
    if kind != "vocab_orthography":
        listen.on_press(listen)
        assert len(plays) == 1 and not plays[0][2]()
    assert q["answer"] not in text_of(app.body)
    press("返回记录列表")
    assert text_of(app.body) == initial
    assert (app.store.read_revision(), store.history()) == before
    store.append_questions(dict(q, id="again"), now=later)
    store.save_draft("again", {"answer": wrong})
    page = ReadOnlyRecordsService(app.store, store, None).load_page(status_filter=status, now=later)
    assert not page.course_rows[0].spelling_recall and not page.course_rows[0].kana_recall


def test_visual_replay_needs_matching_inflected_audio_and_never_replaces_a_personal_reading(monkeypatch):
    from kanamemory.browse_bank.service import _visual_word_card, _visual_replay
    from kanamemory import question_support
    item, q, _, _ = _visual_exercise("vocab_orthography")
    row = dict(snapshot_json=json.dumps(q), kind=q["kind"], ability="use")
    card = _visual_word_card(row, item)
    for voice in ("つくる", "かった", "つくった"):
        monkeypatch.setattr(question_support, "course_answer_audio_text", lambda *a, **kw: voice)
        assert _visual_replay(item, row, None, card) == (voice if voice == "つくった" else "")
    for pending in (True, False):
        assert not _visual_replay(dict(item, personal_reading={"pending": pending}), row, None, card)


def test_written_reading_only_keeps_a_matching_sense_or_one_explicit_headword():
    from kanamemory.browse_bank.service import _visual_word_card
    item, _, _, _ = _visual_exercise("vocab_reading")

    def card(prompt, task, meaning="制作"):
        item["meaning"] = meaning
        item["question_templates"]["vocab_reading"] = [
            dict(prompt=prompt, task=task, choices=[], answer="つくる", strict=True,
                 accepted_answers=["つくる"], feedback="不显示", input_mode="text")]
        q = learning_questions.build_learning_question(item, "vocab_reading", variant=0)
        return _visual_word_card(dict(snapshot_json=json.dumps(q), kind="vocab_reading", ability="reading"), item)

    task = "只写句中「作る」在本课中的假名读法，不必写整句。"
    assert card("夕飯を作る。", task) == ("夕飯を【作る】。\n想想标记处的读音", "つくる")
    assert not card("作る？夕飯を作る。", task)
    assert not card("つくると読む作る。", task)
    sense = "本课义项：制作。写出日语假名读法。"
    assert card("作る", sense) == ("作る\n本课义项 · 制作", "つくる")
    assert card("作る", sense.replace("日语", "本课所学的")) == ("作る\n本课义项 · 制作", "つくる")
    assert not card("作る", sense, "另一词义")
    assert not card("作る", sense.replace("制作", "つくる"), "つくる")


def _meaning_snapshot(cid, qid, prompt):
    from support.learning_store_fixtures import question
    start = prompt.index("えき")
    meta = dict(schema_version=1, task_family="kana_form_meaning", reviewed=True,
                context_id="station", scaffold="recognition", background_ids=[],
                target_spans=[dict(start=start, end=start + 2, quote="えき")])
    return question(cid, qid, family="word", kind="vocab_meaning", prompt=prompt, practice=meta,
                    task=("句中" if prompt != "えき" else "") + "「えき」在本课中的意思是？",
                    choices=["车站", "公园"], answer="车站", strict=True, accepted_answers=["车站"])


def test_meaning_card_keeps_the_marked_occurrence_and_requires_the_current_reviewed_sense():
    from kanamemory.browse_bank.service import _meaning_recall_card
    cid = "word:station"
    q = _meaning_snapshot(cid, "q", "えきからえきまで。")
    item = dict(id=cid, reading="えき", revision="v1")

    def card(snapshot, current=item):
        return _meaning_recall_card(dict(snapshot_json=json.dumps(snapshot)), current)

    cue, answer = card(q)
    assert "【えき】からえきまで。" in cue and answer == "车站"
    for change in (dict(reading="えぎ"), dict(revision="v2"), dict(id="other"), dict(personal_reading={"pending": True})):
        assert card(q, dict(item, **change)) is None
    for change in (dict(guided=True), dict(kind="grammar_meaning"), dict(ability="use"), dict(audio_text="えき"),
                   dict(prompt_visible=False), dict(choices=["车站", "车站"]), dict(task="看选项，选车站"),
                   dict(practice=dict(q["practice"], reviewed=False)), dict(practice={}),
                   dict(choices=["车站", "公园"], accepted_answers=["车站", "公园"], strict=False)):
        assert card(dict(q, **change)) is None
    assert not card(_meaning_snapshot(cid, "q", "えき（车站）"))


def test_record_meaning_switch_uses_the_active_verb_form_without_guessing():
    from kanamemory.browse_bank.service import _formal_answer_progress, _meaning_recall_card
    from kanamemory.learning_questions import build_learning_question
    cid = "word:verb"
    item = dict(id=cid, family="word", revision="v1", title="作る", reading="つくる", meaning="制作",
                abilities=["understanding"], instruction={"title": "作る", "meaning": "制作"})
    forms = []
    for word, prompt in (("つくる", "つくる"), ("つくります", "朝ご飯をつくります。")):
        start = prompt.index(word)
        meta = dict(schema_version=1, task_family="kana_form_meaning", reviewed=True,
                    context_id=word, scaffold="recognition", background_ids=[],
                    target_spans=[dict(start=start, end=start + len(word), quote=word)])
        forms.append(dict(prompt=prompt, task=("句中" if prompt != word else "") + f"「{word}」在本课中的意思是？",
                          choices=["制作", "散步"], answer="制作", strict=True, accepted_answers=["制作"],
                          feedback="作る · 制作", input_mode="choice", practice=meta))
    item["question_templates"] = {"vocab_meaning": forms}
    now = datetime(2026, 1, 5, tzinfo=timezone.utc)
    rows = []
    for i in range(2):
        q = build_learning_question(item, "vocab_meaning", variant=i)
        rows.append(dict(unit_id="u", occurred_at_utc=(now - timedelta(days=1-i)).isoformat(),
                         outcome="correct", assisted=False, snapshot_json=json.dumps(q)))
    stats = _formal_answer_progress(rows, datetime.date, now, item=item)["u"]
    assert stats["meaning_followup"] == (1, "句中假名选义", "独立答对")
    prompt, answer = _meaning_recall_card(rows[-1], item)
    assert "朝ご飯をつくります。" in prompt and answer == "制作"
    rows[-1]["snapshot_json"] = json.dumps(dict(q, variant=0))
    assert not _meaning_recall_card(rows[-1], item)
    assert not _formal_answer_progress(rows, datetime.date, now, item=item)["u"]["meaning_followup"]


@pytest.mark.parametrize("reading", [None, "", "日本", "読音", "駅（えき）", "っか", "キャッ", "えーーき", "う" * 33])
def test_record_replay_never_uses_an_unsafe_reading(reading):
    from kanamemory.browse_bank.service import _recall_voice
    assert not _recall_voice(dict(reading=reading))


@pytest.mark.parametrize("sentence", [False, True])
def test_meaning_sheet_covers_the_query_choices_and_title_without_writing(learning_app, sentence):
    from kanamemory.browse_bank_runtime import records_state
    from support.learning_store_fixtures import START, item, ready
    app, store = learning_app, learning_app.learning_store
    cid = "word:station"
    store.enroll(item(cid, family="word", title="駅", reading="えき", meaning="车站",
                      abilities=["understanding"]), now=START)
    when = ready(store, cid)
    prompt = "えきまで歩く。" if sentence else "えき"
    q = _meaning_snapshot(cid, "first", prompt)
    store.append_questions(q, now=when)
    store.submit(q["id"], "公园", False, now=when)
    store.finalize(q["id"], 1, now=when)
    later = when + timedelta(days=1)
    app._test_clock[0] = later
    before = app.store.read_revision(), store.history()
    records = ReadOnlyRecordsService(app.store, store, None)
    detail = records.course_item_detail(cid, now=later, browse_ids=(cid,), status_filter="词义待确认")
    assert ("先读完整句" if sentence else "先只看假名") in detail.progress_lines[1]
    played = []
    app.platform.tts_ready = sentence
    app.speak_reviewed_parts = lambda parts, pauses, *, current: played.append((parts, pauses, current))
    app.show_records_browse(active_tab="course", status_filter="词义待确认", query="车站")
    initial = text_of(app.body)

    def press(caption):
        button = _button_by_text(app.body, caption)
        assert button is not None, text_of(app.body)
        button.on_press(button)
        return button

    old = _button_by_text(app.body, "上次词义")
    press("遮住词义回想 · 本页 1 词")
    old.on_press(old)
    assert prompt in text_of(app.body) and "不计分" in text_of(app.body)
    assert ("可能有同音词" in text_of(app.body)) is not sentence
    assert not any(s in text_of(app.body) for s in ("駅", "车站", "公园", "上次词义"))
    assert "听本课读音" not in text_of(app.body)
    reveal = press("核对词义")
    assert not played
    if sentence:
        listen = press("听本课读音")
        assert played[0][:2] == (("えき",), ()) and played[0][2]()
    else:
        assert "听本课读音" not in text_of(app.body)
    assert "駅" in text_of(app.body) and "车站" in text_of(app.body) and "公园" not in text_of(app.body)
    press("再遮一次")
    reveal.on_press(reveal)
    if sentence:
        listen.on_press(listen)
        assert not played[0][2]() and len(played) == 1
    assert "车站" not in text_of(app.body)
    press("返回记录列表")
    assert text_of(app.body) == initial and records_state(app).query == "车站"
    assert (app.store.read_revision(), store.history()) == before
    store.append_questions(_meaning_snapshot(cid, "again", prompt), now=later)
    assert records.load_page(status_filter="词义待确认", now=later).course_rows[0].meaning_recall
    store.save_draft("again", {"answer": "公园"})
    page = records.load_page(status_filter="词义待确认", now=later)
    assert page.course_rows[0].meaning_recall is None


def _grammar_meaning_snapshot(cid, qid):
    from support.learning_store_fixtures import question
    meta = dict(schema_version=1, reviewed=True, task_family="grammar_in_context", context_id="cause",
                scaffold="recognition", background_ids=[], target_spans=[dict(start=3, end=5, quote="から")])
    return question(cid, qid, family="grammar", prompt="雨ですから、休みます。", task="句中「から」对应本课的什么作用？",
                    strict=True, choices=["说明理由", "表示起点", "限定时间"], answer="说明理由", practice=meta)


def test_grammar_confirmation_only_replays_the_marked_sentence_without_a_second_grade(learning_app):
    from kanamemory.browse_bank.model import GRAMMAR_CHECK
    from support.learning_store_fixtures import START, item, ready
    app, store = learning_app, learning_app.learning_store
    cid = "grammar:cause"
    store.enroll(item(cid, title="から表示原因", abilities=["understanding"]), now=START)
    when = ready(store, cid)
    q = _grammar_meaning_snapshot(cid, "cause-first")
    store.append_questions(q, now=when)
    store.submit(q["id"], "表示起点", False, now=when)
    store.finalize(q["id"], 1, now=when)
    later = when + timedelta(days=1)
    app._test_clock[0] = later
    before = app.store.read_revision(), store.history()
    records = ReadOnlyRecordsService(app.store, store, None)
    assert not records.load_page(status_filter=GRAMMAR_CHECK, now=START).course_rows
    assert not records.load_page(status_filter="词义待确认", now=later).course_rows
    assert records.load_page(status_filter=GRAMMAR_CHECK, now=later).matched_course_ids == (cid,)
    assert records.check_shortcuts(later) == ((GRAMMAR_CHECK, 1, "课"),)
    app.show_cards = lambda *args, **kwargs: None
    app.show_progress = MethodType(KanaMemory.show_progress.__wrapped__, app)
    app.show_progress()
    old_link = _button_by_text(app.body, "语法选义待确认 · 1 课")
    app.show_progress()
    old_link.on_press(old_link)
    assert app.page == "progress"
    shortcut = _button_by_text(app.body, "语法选义待确认 · 1 课")
    shortcut.on_press(shortcut)
    assert app.page == "records_browse" and "上次语法选义" in text_of(app.body)
    detail = records.course_item_detail(cid, now=later, browse_ids=(cid,), status_filter=GRAMMAR_CHECK)
    assert detail.progress_lines[0] == "上次语法选义 · 未答对"
    app.show_records_browse(active_tab="course", status_filter=GRAMMAR_CHECK, query="原因")
    original = text_of(app.body)

    def press(caption):
        button = _button_by_text(app.body, caption)
        assert button is not None, text_of(app.body)
        button.on_press(button)
        return button

    old = _button_by_text(app.body, "上次语法选义")
    press("遮住语法含义回想 · 本页 1 句")
    old.on_press(old)
    assert "雨です【から】、休みます。" in text_of(app.body) and "不计分" in text_of(app.body)
    assert all(value not in text_of(app.body) for value in ("原因", "说明理由", "表示起点", "限定时间"))
    reveal = press("核对语法含义")
    assert "说明理由" in text_of(app.body) and "表示起点" not in text_of(app.body)
    assert "听本课读音" not in text_of(app.body)
    press("再遮一次")
    reveal.on_press(reveal)
    assert "说明理由" not in text_of(app.body)
    press("返回记录列表")
    assert text_of(app.body) == original and (app.store.read_revision(), store.history()) == before
    store.set_suspended(cid, "understanding", True)
    assert not records.load_page(status_filter=GRAMMAR_CHECK, now=later).course_rows
    store.set_suspended(cid, "understanding", False)
    next_q = _grammar_meaning_snapshot(cid, "cause-next")
    store.append_questions(next_q, now=later)
    store.save_draft(next_q["id"], {"answer": "说明理由"})
    assert records.load_page(status_filter=GRAMMAR_CHECK, now=later).course_rows[0].grammar_recall is None
    store.submit(next_q["id"], next_q["answer"], True, now=later)
    store.finalize(next_q["id"], 3, now=later)
    assert not records.load_page(status_filter=GRAMMAR_CHECK, now=later).course_rows
    assert not records.check_shortcuts(later)
    app.show_progress()
    assert GRAMMAR_CHECK not in text_of(app.body)


def test_grammar_check_reason_separates_actual_tasks_and_requires_a_current_snapshot():
    import json
    from kanamemory.browse_bank.progress import grammar_check_reason
    from kanamemory.browse_bank.service import _grammar_recall_card

    q = _grammar_meaning_snapshot("grammar:cause", "cause")
    miss = dict(correct=False, outcome="incorrect", answered_text="表示起点")

    def row(question=q, result=miss, **change):
        return dict(dict(content_id=q["target_id"], question_id=q["id"], revision=q["revision"],
                         snapshot_json=json.dumps(question), result_json=json.dumps(result),
                         outcome=result["outcome"], translated=False, assisted=False, rating=1), **change)

    assert grammar_check_reason(row()) and _grammar_recall_card(row())
    assert not grammar_check_reason(row(revision="new"))
    for sentence in (dict(q, task="这句话的意思是？"),
                     dict(q, task="", practice=dict(q["practice"], task_family="contextual_meaning"))):
        assert not grammar_check_reason(row(sentence))
    for patch in (dict(guided=True), dict(requires_audio=True), dict(prompt_visible=False),
                  dict(target_id="other"), dict(kind="vocab_meaning"), dict(input_mode="text")):
        assert not grammar_check_reason(row(dict(q, **patch)))
    for task in ("usage_judgment", "information_extraction", "nuance_contrast", "sentence_comprehension",
                 "tense_polarity_recognition"):
        assert not grammar_check_reason(row(dict(q, practice=dict(q["practice"], task_family=task))))
    assert not _grammar_recall_card(row(assisted=True))
    assert not _grammar_recall_card(row(translated=True))
    assert not grammar_check_reason(row(result=dict(miss, initial_diagnostic=True)))
    revealed = row(result=dict(outcome="revealed", correct=False))
    assert "查看了答案" in grammar_check_reason(revealed) and not _grammar_recall_card(revealed)
    correct = row(result=dict(outcome="correct", correct=True), rating=3)
    assert not grammar_check_reason(correct)
    assert "再学一次" in grammar_check_reason(dict(correct, rating=1))
    assert "展开中文" in grammar_check_reason(dict(correct, translated=True))
    assert "用提示" in grammar_check_reason(dict(correct, assisted=True))


def test_kana_recall_sheet_only_reveals_one_word_and_restores_the_same_filtered_list(learning_app):
    from kanamemory.browse_bank_runtime import records_state
    from support.learning_store_fixtures import START, item, ready
    app, store = learning_app, learning_app.learning_store
    for index, (word, kana, prompt) in enumerate((("駅", "えき", "车站"), ("車", "くるま", "汽车"))):
        cid = f"word:recall-list-{index}"
        store.enroll(item(cid, family="word", title=word, reading=kana, meaning=prompt, abilities=["use"]), now=START)
        when = ready(store, cid) + timedelta(minutes=index)
        q = _kana_recall_snapshot(cid, f"last-{index}")
        q.update(prompt=prompt, answer=kana, accepted_answers=[kana])
        q["practice"]["target_spans"][0]["quote"] = prompt
        store.append_questions(q, now=when)
        store.submit(q["id"], "あ", False, now=when)
        store.finalize(q["id"], 1, now=when)
    app._test_clock[0] = when + timedelta(days=1)
    before = app.store.read_revision()
    originals = store.history()

    def press(caption):
        button = _button_by_text(app.body, caption)
        assert button is not None, text_of(app.body)
        button.on_press(button)
        return button

    app.show_records_browse(active_tab="course", status_filter="假名回忆待确认", query="车")
    initial = text_of(app.body)
    old_row = _button_by_text(app.body, "上次假名回忆")
    old_filter = _button_by_text(app.body, "筛选记录")
    token = app._page_token
    press("遮住读音回想 · 本页 2 词")
    old_row.on_press(old_row)
    old_filter.on_press(old_filter)
    assert app._page_token == token
    assert "汽车" in text_of(app.body) and "车站" not in text_of(app.body)
    assert not any(word in text_of(app.body) for word in ("駅", "車", "くるま", "えき", "上次假名回忆"))
    stale = press("核对读音")
    assert "くるま" in text_of(app.body) and "えき" not in text_of(app.body)
    press("再遮一次")
    stale.on_press(stale)
    assert "くるま" not in text_of(app.body)
    advance = press("下一个词")
    advance.on_press(advance)
    assert "车站" in text_of(app.body) and "下一个词" not in text_of(app.body)
    press("核对读音")
    assert "えき" in text_of(app.body) and "くるま" not in text_of(app.body)
    press("返回记录列表")
    assert text_of(app.body) == initial and records_state(app).query == "车"
    app.show_records_browse(active_tab="course", status_filter="假名回忆待确认", query="えき")
    press("遮住读音回想 · 本页 1 词")
    assert "车站" in text_of(app.body) and "えき" not in text_of(app.body)
    old = _button_by_text(app.body, "核对读音")
    app.show_records_browse(active_tab="course", status_filter="全部状态", query="")
    old.on_press(old)
    assert "遮住读音回想" not in text_of(app.body)
    assert app.store.read_revision() == before and store.history() == originals


@pytest.mark.parametrize("state", ["rating", "reserved", "started"])
def test_kana_recall_sheet_skips_unfinished_ratings_and_reserved_checks(learning_app, state):
    from support.learning_store_fixtures import START, item, ready
    app, store = learning_app, learning_app.learning_store
    cid = "word:reserved"
    store.enroll(item(cid, family="word", title="駅", reading="えき", meaning="车站", abilities=["use"]), now=START)
    when = ready(store, cid)
    store.append_questions(_kana_recall_snapshot(cid, "first"), now=when)
    store.submit("first", "えぎ", False, now=when)
    store.finalize("first", 1, now=when)
    later = when + timedelta(days=2)
    store.append_questions(_kana_recall_snapshot(cid, "again"), now=later)
    if state == "started":
        store.save_draft("again", {"text": "え"})
    elif state == "reserved":
        unit = store.get_item(cid)["units"][0]["unit_id"]
        app.store.set_setting("retention_reservation_v1:" + unit, {"test_reservation": True})
    else:
        store.submit("again", "えぎ", False, now=later)
    model = ReadOnlyRecordsService(app.store, store, None).load_page(status_filter="假名回忆待确认", now=later)
    assert model.course_rows[0].kana_recall is None


def test_records_done_key_and_delayed_controls_stay_on_their_own_filter_page(learning_app, monkeypatch):
    from kanamemory.browse_bank.ui import pages
    from kanamemory.browse_bank_runtime import records_state
    from support.learning_store_fixtures import START, item, question, ready

    app = learning_app
    cid = "word:record-ime"
    app.learning_store.enroll(item(cid, family="word", title="手紙", reading="てがみ", meaning="信",
                                   abilities=["understanding"]), now=START)
    when = ready(app.learning_store, cid)
    app._test_clock[0] = when + timedelta(days=1)
    q = question(cid, "record-ime", kind="vocab_meaning", prompt="手紙", family="word",
                 choices=["信", "纸"], answer="信")
    app.learning_store.append_questions(q, now=when)
    app.learning_store.submit(q["id"], "纸", False, now=when)
    app.learning_store.finalize(q["id"], 1, now=when)
    drawn = []
    build = pages.build_records_browse_page

    def capture(*args, **kwargs):
        drawn.append(build(*args, **kwargs))
        return drawn[-1]

    monkeypatch.setattr(pages, "build_records_browse_page", capture)
    before = app.store.read_revision()
    app.show_records_browse(active_tab="course")
    old = drawn[-1]
    stale = _button_by_text(app.body, "手紙")
    old.filter_control.value = "词义待确认"
    old.filter_control.on_change(old.filter_control)
    query = drawn[-1].query_control
    query.value = "てがみ"
    query.on_confirm(query)
    assert "上次词义 · 未答对" in text_of(app.body)
    assert "复习时间不变" in text_of(app.body)
    token = app._page_token
    stale.on_press(stale)
    old.filter_control.value = "读音待确认"
    old.filter_control.on_change(old.filter_control)
    query.value = "古い"
    query.on_confirm(query)
    assert app._page_token == token and records_state(app).course_ids == (cid,)
    assert records_state(app).query == "てがみ" and records_state(app).status_filter == "词义待确认"
    last = drawn[-1]
    app.show_records_browse(active_tab="history")
    last.query_control.on_confirm(last.query_control)
    assert records_state(app).active_tab == "history" and records_state(app).query == ""
    app.heading = app.note = lambda value: u.label(value)
    app.mixed_label = lambda *args, **kwargs: u.label(" ".join(str(a) for a in args))
    app.show_cards = lambda *args, **kwargs: None
    app.show_progress = MethodType(KanaMemory.show_progress.__wrapped__, app)
    app.show_records_browse(query="无结果", active_tab="course", status_filter="读音待确认")
    app.show_progress()
    assert "读音待确认" not in text_of(app.body)
    old_link = _button_by_text(app.body, "词义待确认 · 1 词")
    app.show_progress()
    old_link.on_press(old_link)
    assert app.page == "progress"
    link = _button_by_text(app.body, "词义待确认 · 1 词")
    link.on_press(link)
    assert app.page == "records_browse" and "上次词义 · 未答对" in text_of(app.body)
    state = records_state(app)
    assert state.status_filter == "词义待确认" and not state.query and state.offset == 0
    assert state.course_ids == (cid,)
    # Back remounts retained widgets with a new page token. They must still work.
    from support.learning_fixtures import use_real_detail_back
    use_real_detail_back(app)
    app._view_key = None
    for name in ("show_progress", "show_records_browse", "show_records_browse_item_detail"):
        setattr(app, name, MethodType(getattr(KanaMemory, name), app))
    app.show_progress()
    link = _button_by_text(app.body, "词义待确认 · 1 词")
    link.on_press(link)
    retained = drawn[-1]
    row = _button_by_text(app.body, "上次词义")
    row.on_press(row)
    assert app.page == "records_browse_item_detail"
    assert "上次词义 · 未答对" in text_of(app.body)
    assert "再对照选项" in text_of(app.body)
    app.go_back()
    assert app.page == "records_browse"
    retained.query_control.value = "手紙"
    retained.query_control.on_confirm(retained.query_control)
    assert records_state(app).query == "手紙" and drawn[-1] is not retained
    app.go_back()
    assert app.page == "progress"
    link.on_press(link)
    assert app.page == "records_browse" and not records_state(app).query
    assert app.store.read_revision() == before


def test_question_bank_and_records_ui_flows_never_mutate_progress(learning_app):
    app = learning_app
    with ContentRepository(CONTENT) as repo:
        app.repo = repo
        app.show_progress = MethodType(KanaMemory.show_progress.__wrapped__, app)
        app.show_cards = lambda *args, **kwargs: None
        app.heading = lambda text: u.label(text)
        app.note = lambda text: u.label(text)
        app.mixed_label = lambda *args, **kwargs: u.label(" ".join(str(a) for a in args))
        t0 = app._test_clock[0] - timedelta(hours=1)
        # Works identically on both full packs (word + grammar) and demo (single grammar lesson).
        enrolled_item, _ = _first_lesson_with_questions()
        unenrolled_item = next(
            (
                it for it in learning_content.learning_items()
                if it["id"] != enrolled_item["id"] and learning_questions.practice_templates(it)
            ),
            enrolled_item,
        )

        # 0. Open an UNENROLLED lesson's question bank BEFORE enrolling it, verifying zero DB writes!
        rev_before_unenrolled = app.store.read_revision()
        app.show_question_bank_item(unenrolled_item["id"])
        assert app.page == "question_bank_item"
        assert app.store.read_revision() == rev_before_unenrolled
        assert app.learning_store.get_item(unenrolled_item["id"]) is None

        app.learning_store.enroll(enrolled_item, now=t0)
        kana_item = _reviewable_kana(app.repo)
        app.store.record_review(kana_item["id"], "kana_romaji", "hiragana", 3, now=t0)

        # Snapshot DB state before any read-only browsing.
        course_ids_before = app.store.queries.course_ids()
        stats_before = dict(app.store.stats())
        units_before = [
            (u["ability"], u["suspended"], u["review_count"], u["due_at_utc"])
            for u in app.learning_store.get_item(enrolled_item["id"])["units"]
        ]

        app.show_learning_detail(enrolled_item)
        direct = _button_by_text(app.body, "本课学习记录")
        assert direct is not None
        before = app.store.read_revision()
        direct.on_press(direct)
        assert app.page == "records_browse_item_detail"
        assert app.store.read_revision() == before

        # 1. Enter read-only Question Bank from 学习库.
        app.show_learning_library()
        bank_btn = _button_by_text(app.body, "学习题库（只读）")
        assert bank_btn is not None
        records_btn = _button_by_text(app.body, "学习记录浏览（只读）")
        assert records_btn is not None

        # Snapshot DB revision right before entering read-only Question Bank pages.
        rev_before_bank = app.store.read_revision()

        bank_btn.on_press(bank_btn)
        assert app.page == "question_bank_lessons"
        assert "只读浏览" in text_of(app.body)

        # Open an UNENROLLED lesson's question bank directly and toggle answer visibility.
        app.show_question_bank_item(unenrolled_item["id"])
        assert app.page == "question_bank_item"
        first_q_btn = _button_by_text(app.body, "#1 ·")
        assert first_q_btn is not None
        first_q_btn.on_press(first_q_btn)
        assert app.page == "question_bank_detail"
        assert "标准答案" in text_of(app.body)

        toggle_btn = _button_by_text(app.body, "收起答案与解析")
        assert toggle_btn is not None
        toggle_btn.on_press(toggle_btn)
        assert "标准答案" not in text_of(app.body)
        assert toggle_btn.text == "展开答案与解析"
        toggle_btn.on_press(toggle_btn)
        assert "标准答案" in text_of(app.body)

        # Verify zero DB writes occurred inside any read-only question bank page!
        assert app.store.read_revision() == rev_before_bank

        # Verify zero progress-mutating controls on question bank detail.
        forbidden = ("加入学习", "学习本课", "暂停此内容", "今天暂缓", "删除学习数据", "再学一次", "记住了")
        detail_btn_texts = [str(getattr(b, "text", "")) for b in _buttons(app.body)]
        assert not any(f in txt for txt in detail_btn_texts for f in forbidden)

        # 2. Enter read-only Learning Records from show_progress.
        app.show_progress()
        ro_rec_btn = _button_by_text(app.body, "学习记录浏览（只读）")
        assert ro_rec_btn is not None

        # Snapshot DB revision right before entering read-only Learning Records pages.
        rev_before_records = app.store.read_revision()
        ro_rec_btn.on_press(ro_rec_btn)
        assert app.page == "records_browse"

        # Course detail (read-only: no 暂停/恢复 buttons!)
        course_row_btn = _button_by_text(app.body, enrolled_item["title"])
        assert course_row_btn is not None
        course_row_btn.on_press(course_row_btn)
        assert app.page == "records_browse_item_detail"
        course_detail_btns = [str(getattr(b, "text", "")) for b in _buttons(app.body)]
        assert not any(bad in txt for txt in course_detail_btns for bad in ("暂停", "恢复", "删除", "重置"))

        # Kana tab + Kana detail (read-only: no 暂停/今天暂缓 buttons!)
        app.show_records_browse(active_tab="kana")
        assert app.page == "records_browse"
        app.show_records_browse_kana_detail(kana_item["id"])
        assert app.page == "records_browse_kana_detail"
        kana_detail_btns = [str(getattr(b, "text", "")) for b in _buttons(app.body)]
        assert not any(bad in txt for txt in kana_detail_btns for bad in ("暂停", "恢复", "暂缓", "删除"))

        # History tab
        app.show_records_browse(active_tab="history")
        assert app.page == "records_browse"
        assert "假名评分" in text_of(app.body)

        # 3. Hard invariant check: ZERO DB / progress / revision changes from ANY read-only browse page!
        assert app.store.read_revision() == rev_before_records
        assert app.store.queries.course_ids() == course_ids_before
        assert dict(app.store.stats()) == stats_before
        units_after = [
            (u["ability"], u["suspended"], u["review_count"], u["due_at_utc"])
            for u in app.learning_store.get_item(enrolled_item["id"])["units"]
        ]
        assert units_after == units_before
