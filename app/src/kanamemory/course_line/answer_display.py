"""The result of a course answer (作答结果) and its detail page: every fixed text and the display models
(design 13).

Pure: no Toga, no store, no app object. What shared builders make from the
app (the answer's control with its speaker, the near-miss block, the learner's
notes, the rows of the detail page) is not part of these models: the outer
layer builds it and hands it to the page.
"""
from __future__ import annotations

from dataclasses import dataclass

from .answer_model import AnswerAction, AnswerActionKind

FEEDBACK_PAGE = "learning_feedback"
FEEDBACK_TITLE = "作答结果"
RECHECK_SAVED = "查看读音短练"
DETAIL_PAGE = "learning_feedback_detail"
DETAIL_TITLE = "详细"
TRANSFER_REASON = "两个练过的词出现了相似的变形错误。这次换个词再试。"
TRANSFER_DISPUTED = "已分开看待这两次错误。原评分和复习时间不变。"


EXPLAIN = {
    'wait': '这一项已让过几次，先回来练。',
    'weak': '最近这项练习有些吃力，换个机会再试。',
    'unseen_reading': '这次不看提示，试试能否自己读出这个词。',
    'unseen_listening': '这次先听日语，确认能否听出意思。',
    'recent_exposure': '和刚才的内容隔开几题再练。',
    'low_load': '先用背景较熟悉的短句。',
    'due': '这项已到复习时间。',
}


def practice_reason(current, *, day0=False, early=False, started=False):
    """Explain an observed dispatch decision without quoting content or diagnosing a weakness."""
    if day0:
        return "这是今天学过的内容。再练一次，看看离开讲解后还能否认出来。"
    if early:
        return "你开启了加练，这次在通常的复习时间前练习。"
    question = current.get("question") or {}
    if current.get("bridge_reason") and not started:
        if current["bridge_reason"] in EXPLAIN:
            return EXPLAIN[current["bridge_reason"]]
    reason = question.get("selection_reason")
    if reason == "low_load":
        return EXPLAIN[reason]
    focus = current.get("word_focus")
    if focus in ("weak", "hard", "recovering", "support", "persistent") and not started and not reason:
        direction = {"understanding": "词义", "reading": "读音", "use": "用法",
                     "listening": "听辨"}.get(question.get("ability"), "这个方向")
        if focus == "persistent":
            return f"隔天再练{direction}时仍有困难，今天先确认一次。其他方向分开安排。"
        if focus == "support":
            return f"最近两次练{direction}时都看了答案。这次试试自己想起来。"
        if focus == "recovering":
            return f"上次已经答对了。这次再确认一下{direction}，答稳后会减少加练。"
        return f"最近练{direction}时有几次不太顺，先练这一项。这个词的其他方向分开安排。"
    if current.get("backlog_review") and not started and not reason:
        return "这项复习已经等了一周。先补一题，再穿插其他内容。"
    first = current.get("service_reason") == "first_ability_check" and current.get("protected_unassessed_ability")
    prefix = "这个方向还没有正式评分。" if first else ""
    if reason == "listening_background_wait":
        return prefix + "复测句里的词或语法还需要确认。这次先练另一题。"
    if reason == "listening_background_practice":
        return prefix + "这句里的词或语法还需要确认。先听大意，听不清可以重听。"
    if reason == "listening_sentence_change":
        return prefix + "另一句在课程里出现过。这次换一句听，练习同一项任务。"
    if reason == "listening_part_change":
        return prefix + "另一段里有一句在课程里出现过。这次换段内容听，练习同一项任务。"
    if reason == "later_day_grammar":
        return prefix + "上次独立答对了。这次换一句，看看还能不能认出同一条语法。"
    if reason == "background_reading":
        return prefix + "和另一题相比，待确认的词义和读音总数相同。先练读音待确认较少的一题。"
    if reason == "background_word":
        return prefix + "先练这道语法题，因为其中待确认的词义和读音合计较少。"
    if first:
        return "这节课已经学过，这个方向还没有正式评分。先做一次，看看能否独立完成。"
    if reason == "grammar_transfer":
        return TRANSFER_DISPUTED if (current.get("draft") or {}).get("transfer_disputed") else TRANSFER_REASON
    if reason == "segment_followup":
        return "这次只补上次写法不同的那一段，先把这一处练熟。"
    if reason == "kana_recovery":
        return "上次写的假名和本课的整词读音不同。中间两题已答对，再试一次。"
    if reason == "word_sentence_change":
        return "上次答对了这个词。这次保留同一词形，换个句子再试一次。"
    if reason == "later_day_word":
        return "上次独立答对了这个词。隔天换个句子，看看还记不记得。"
    if reason == "reading_alone":
        return "上次在句子里写对了读音。这次单独看词，试试能否想起读法。"
    if reason == "reading_in_context":
        return "上次单独看词写对了读音。这次放进句子里，再读一次这个词。"
    if reason == "reading_context_return":
        return "句子里和单独看词时都写对了读音。这次换一句再试。"
    if reason == "requested_again":
        return "上次答对后，你选了「再学一次」。这次再巩固一下。"
    if reason == "change_after_misses":
        return "前两次用同一种问法都没答对。换一种问法，练同一个知识点。"
    if reason == "check_another_form":
        return "前两次都独立答对了。换一种问法，看看还能不能想起来。"
    if reason == "reading_before_choices":
        return "连续两次选对了读音。先自己读一遍，再看选项。本题仍按选择题计分。"
    if reason == "reading_uncertain":
        return "上次选对了，但你说还不确定。这次换组选项，再确认一下读音。"
    if reason == "cued_step":
        return "这次题面会给一点提示，试着自己写出来。"
    if reason == "after_cue":
        return "你已经借助题面提示答对过。这次试试独立回想。"
    if reason == "context_retrieval":
        return "这次换个句子，试试换了语境还能不能想起来。"
    if reason == "meaning_in_context":
        return "之前单独看假名答对了。这次放进句子里，再认一次词义。"
    if reason == "meaning_alone":
        return "之前在句子里认对了这个词。这次单独看词，试试还能不能想起意思。"
    priority = current.get("dispatch_priority")
    if not isinstance(priority, (tuple, list)) or not priority or type(priority[0]) is not int:
        return current.get("queue_note") if not started else None
    if priority[0] == 1 and started and current.get("result") is None:
        return "上次的输入已保留。接着做完这道题，提交后再评分。"
    if priority[0] == 2:
        return "今天的短间隔复习已到时间。隔一会儿再试，看看还能否想起来。"
    if priority[0] == 3:
        if current.get("early_recent") is True:
            return "这项练习刚开始复习，前两周会提前确认是否还记得。评分仍按本次作答记录。"
        if current.get("recent_review") is True:
            return "这项内容最近才开始复习，下一次练习已经到期。"
        anchor = current.get("operation_group_anchor_id")
        question_id = (current.get("question") or {}).get("id")
        if anchor and question_id:
            if current.get("operation_group_resume") is True:
                return "这道复习题上次已经打开，继续完成它。"
            if anchor != question_id and current.get("operation_group_resume") is False:
                return "这道题已到期，和上一题的操作相同。放在一起练，少切换一次。"
        return current.get("queue_note") or "已到复习时间。即使上次答对，也会隔一段时间再练。"
    if current.get("queue_note") and not started:
        return current["queue_note"]
    return None


# What a submit is refused with, under the answer controls
NEED_AUDIO = "请先成功播放题目。"
NEED_ANSWER = "请先作答。"
NEED_COMPLETE = "请完成作答。"
BUSY_SUBMIT = "数据库正忙，答案尚未提交，请稍后再点提交。"
BUSY_RATING = "数据库正忙，评级尚未保存。请稍后再点一次。"
# 作答结果
NEEDS_TEACHING = "先补学这项内容，再安排独立练习。"
PROBE_REDUCED_NOTE = "还有待测项，暂不展开讲解。"
STRUCTURE_WORD = "把带句号「。」的词块放在最后。本次不调整单词复习。"
STRUCTURE_OTHER = "把带句号「。」的词块放在最后。本次不调整复习。"
SPELLING_UNRESOLVED = "本次不调整读音复习。"
ASK_AI = "问 AI"
DETAIL = "详细"
SAVE_AND_CONTINUE = "保存并继续"
RATINGS = (("再学一次", "again"), ("有些困难", "hard"), ("记住了", "good"), ("很轻松", "easy"))
# 详细
BACK_TO_RESULT = "返回结果"
# How the answer of a result page is shown
ANSWER_LABEL = "label"            # the answer as text / furigana block
ANSWER_COMPARISON = "comparison"  # the right spelling against the entered one
ANSWER_SEQUENCE = "sequence"      # the learner's accepted pitch contour
ANSWER_PITCH = "pitch"            # the pitch diagram, revealed


@dataclass(frozen=True)
class AnswerButton:
    """A button of the result pages: its caption and what it does."""

    caption: str
    action: AnswerAction


@dataclass(frozen=True)
class LocalChoice:
    """One local contrast, never submitted as a course answer."""

    title: str
    sentence: str
    answer: str
    options: tuple[str, ...]
    solution: str
    focus: str = ""
    contrast_note: str = ""
    context_hint: str = ""


@dataclass(frozen=True)
class OrderRecall:
    prefix: str
    pieces: tuple[str, ...]
    examples: tuple[str, ...]
    other_starts: tuple[str, ...] = ()
    full_bank: tuple[str, ...] = ()


@dataclass(frozen=True)
class CorrectionRecall:
    original: str
    example: str


@dataclass(frozen=True)
class FeedbackModel:
    """The page 作答结果 of one answer. A text that is None is not shown."""

    page: str
    title: str
    question: dict                  # the question answered (the builders of the handed-in rows read it)
    result: dict                    # the result as this page shows it (the verdict is drawn from it)
    structure_error: object         # what the verdict says about the order of the blocks, or None
    answer_kind: str                # ANSWER_LABEL, ANSWER_COMPARISON, ANSWER_SEQUENCE or ANSWER_PITCH
    answer_text: str | None         # ANSWER_LABEL: the answer as a result shows it
    answer_role: str                # the text role of the answer and of the entered answer
    entered: object                 # what the learner entered, as stored
    asked: str | None               # the Japanese the question was about, when the page would not show it
    asked_role: str | None
    needs_teaching: str | None
    entered_shown: str | None       # the entered answer as its row shows it
    diagnosis: str | None           # what the pitch judge says about the entered answer
    known_wrong: str | None         # answer-overlay known-wrong note, shown before near_miss / explanation
    explanation: str | None
    option_notes: str | None        # reviewed per-option notes, shown after explanation and before personal notes
    tutor: AnswerButton
    detail: AnswerButton
    unresolved: str | None          # why this answer does not count
    ratings: tuple[AnswerButton, ...] | None   # 再学一次, 有些困难, 记住了, 很轻松 — or None: only ``save``
    save: AnswerButton | None       # 保存并继续
    reduced: bool = False           # probe-first reduced word result page: verdict, own answer, note and ratings
    reduced_note: str | None = None  # why the full explanation is withheld while another probe remains
    extra_option_notes: str | None = None  # non-selected/non-correct option notes, collapsed behind a toggle button
    practice_hint: str | None = None  # suggested check from this answer's saved component evidence
    reading_recheck: AnswerButton | None = None   # optional, separate reading recognition check
    asked_highlights: tuple[dict, ...] = ()        # proper sub-span target_spans mapped onto ``asked``
    explanation_highlights: tuple[dict, ...] = ()  # proper sub-span target_spans mapped onto line 0 of ``explanation``
    reply_label: str | None = None
    reply_example: tuple[str, str] | None = None
    recall_prompt: tuple[str, str] | None = None  # public task and stimulus only, no second submission
    substitution_checks: tuple[LocalChoice, ...] = ()
    expression_reading: LocalChoice | None = None
    meaning_recheck: LocalChoice | None = None
    spelling_recheck: LocalChoice | None = None
    correction_recall: CorrectionRecall | None = None
    accepted_order: str | None = None
    order_recall: OrderRecall | None = None
    reply_alternate: str = ""
    pause_retry: AnswerButton | None = None
    accepted_gap: str | None = None


@dataclass(frozen=True)
class DetailModel:
    """The page 详细 of the answer just shown (everything between its title and its button is handed-in rows)."""

    page: str
    title: str
    item_title: str
    title_role: str
    back: AnswerButton


def detail_model(item: dict) -> DetailModel:
    """The model of 详细 for the lesson ``item`` of the question answered."""
    role = "study" if item.get("family") == "word" or item.get("domain") == "expression" else "ui"
    return DetailModel(page=DETAIL_PAGE, title=DETAIL_TITLE, item_title=item["title"],
                       title_role=role, back=AnswerButton(BACK_TO_RESULT, AnswerAction(AnswerActionKind.BACK)))
