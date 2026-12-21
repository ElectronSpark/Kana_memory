"""Pure question cue and control explanations shared by practice and results."""
from .question_presentation import (
    CONTEXT_CHOICE, CONTEXT_WORD_BANK, has_public_prompt, heard_scene_goal, question_presentation,
    kana_meaning_cue, response_instruction, writing_cue,
)


def instruction_view(question, known_ids=None):
    """What a question page shows of the task: (cue, its text role, the Chinese hint, whether it is folded).

    The one place that decides it (question_presentation); the ordinary
    question page and the practice decks (design 12 N12) lay it out with
    instruction_layout. With known_ids, kanji words of the cue the learner has
    not learned carry inline kana (question_readings rule 8); the stored task
    is unchanged.
    """
    presentation = question_presentation(question)
    text, role = response_instruction(question, presentation)
    public = has_public_prompt(question)
    hint = presentation["folded_hint"]
    if public and not hint and (cue := kana_meaning_cue(question)):
        return cue, "ui", "", False
    if not public:
        from .question_kinds.grammar_audio_meaning import shown_before_answer
        if not shown_before_answer(question, text):
            text = {
                "vocab_audio_word": "听音 · 选词",
                "vocab_audio_meaning": "听音 · 选义",
                "listening_comprehension": "听句 · 选答案",
            }.get(question.get("kind"), "听句 · 选义")
            role = "ui"
        hint = ""
    if text and public and known_ids is not None:
        from .question_readings import instruction_label
        source = presentation["instruction"]
        if text == source:
            text = instruction_label(question, text, known_ids) or text
        elif source == question.get("task") and question.get("kind") in ("grammar_transform", "controlled_sentence_production"):
            annotated = instruction_label(question, source, known_ids)
            if annotated:
                rendered = writing_cue(question, source, annotated=annotated)
                if rendered:
                    text = rendered[0]
    if public and text == question.get("task") and (pair := _sound_gaps(question)):
        text, role = pair, "ui"
    return text, role, hint, bool(hint and presentation.get("fold_hint"))


def _sound_gaps(question):
    """Attach the two displayed slot numbers to the author's own paired sound task."""
    if (question.get("kind") != "pronunciation_application" or question.get("input_mode") != "multi_cloze"
            or question.get("requires_audio") or question.get("audio_text") or question.get("guided")):
        return None
    task, spec = question.get("task"), question.get("multi_cloze")
    meta = question.get("practice")
    if (not isinstance(task, str) or not isinstance(spec, dict) or not isinstance(meta, dict)
            or meta.get("task_family") != "sound_multi_gap" or meta.get("reviewed") is not True
            or meta.get("schema_version") != 1 or not isinstance(spec.get("slots"), list)
            or len(spec["slots"]) != 2):
        return None
    first, _, second = task.partition(" · ")
    if (not first or len(first) > 12 or second not in ("拍", "总拍数")
            or not all(isinstance(slot, dict) and slot.get("quote") == f"（{n}）"
                       for n, slot in enumerate(spec["slots"], 1))):
        return None
    return f"① {first}　② 总拍数"


def listening_choice_cue(question):
    """Repeat only a public question or a known action after the optional short reply."""
    text, _, _, _ = instruction_view(question)
    if question.get("kind") == "vocab_audio_word" and text == "听音 · 选词":
        return "现在选听到的词。"
    if question.get("kind") == "vocab_audio_meaning" and text == "听音 · 选义":
        return "现在选听到的词义。"
    if question.get("kind") == "listening_comprehension":
        if text.startswith("听句子回答："):
            return "请选择 · " + text.removeprefix("听句子回答：")
        if text == "听句 · 选词义":
            return "现在选句中关键词的意思。"
    if question.get("kind") == "grammar_audio_meaning":
        from .question_kinds.grammar_audio_meaning import turn_cue
        if (cue := turn_cue(question)) and text.startswith(cue):
            return cue
        if text == "听句 · 选读音":
            return "现在选听到的读音。"
        goal = heard_scene_goal(text)
        if goal == "选作用":
            return "现在选关键表达的作用。"
        if goal == "选义":
            return "现在选关键表达的意思。"
        if goal:
            return "请选择 · " + goal
        if text == "听对话 · 选第二句的表达含义":
            return "现在选第二句中关键表达的意思。"
    return "现在按原题选答案。"


def context_choice_help(question):
    """Control instructions only. Never look at the sentence, answers or hints."""
    if not has_public_prompt(question) or question.get("kind") != "vocab_context_choice":
        return None
    mode, task = question.get("input_mode", "choice"), question.get("task")
    if mode == "choice" and task == CONTEXT_CHOICE:
        return "读句子，选最合适的一项。点选后直接提交。"
    if mode == "multi_cloze" and task == CONTEXT_WORD_BANK:
        return "按编号选词，选完一处会跳到下一处。点编号可重选，填完再提交。"
    return None


def single_gap_help(parts, cue):
    """Show the location of a confirmed single blank without any lesson text or solution."""
    if not parts or not isinstance(cue, str) or cue.partition(" · ")[0] != "补一处":
        return None
    from .question_presentation import gap_line_parts
    before, _, after = gap_line_parts(parts)
    punctuation = " \t\n。、「」『』！？!?，,.…"
    left, right = before.strip(punctuation), after.strip(punctuation)
    if not left and not right:
        if not before and after in ("。", "！", "？", "!", "?"):
            if "\n" in parts[0] or "\n" in parts[2]:
                return "填有空格的那一行。只写括号里的话，不用抄说话人或句末标点。"
            return "只写括号里的话，不用输入句末标点。"
        return None
    if left and right:
        example, missing = "○（　）□", "△"
    elif left:
        example, missing = "○△（　）", "□"
    else:
        example, missing = "（　）△□", "○"
    return f"只输入空缺部分。例如把「{example}」补成「○△□」，只填「{missing}」。"


def _writing_help(question, cue):
    """Describe only an established scope. The examples use no lesson or answer text."""
    from .question_presentation import local_transform_cue, marked_rewrite_scope, recall_input_cue, response_operation

    if (not cue or question.get("choices") or question.get("options")
            or any(question.get(k) for k in ("guided", "personal_rubric", "ai_generated"))):
        return None
    kind = question.get("kind")
    if kind == "vocab_recall":
        recall = recall_input_cue(question)
        if not recall or recall[0] != cue:
            return None
        if cue == "写本课词 · 假名":
            return "用假名写出本课学的完整单词。注意长音、促音和小假名。"
        if cue == "写本课词":
            return "根据提示写出本课学的完整单词。"
        if cue.startswith("写本课词 · 汉字或假名"):
            return "写出本课学到的日语词或表达。动词用词典形，不用另造句。"
        if cue.startswith(("读音 · ", "写本课代词 · ")):
            return "根据提示写出整个词。长音、促音和小假名也要写全，不用输入中文释义。"
        return None
    if kind in ("vocab_reading", "vocab_usage"):
        if response_operation(question) != "word_reading" or cue != response_instruction(question)[0]:
            return None
        if cue == "写标记处的假名 · 保留句中词尾":
            return "按句中写法读。比如标记是「○ました」，就把「ました」也写进读音里，不用改回原形。"
        if cue.startswith("读音 · 标记处假名"):
            return "只写标记里的读音。比如「【○】です」只写○的假名，后面的「です」不用写。"
        if cue.startswith("读音 · 整词假名"):
            return "从头到尾写出整个词的假名。词尾已有假名时，也要一起输入。"
        return None
    if kind == "targeted_correction":
        from .question_kinds.grammar_production import CORRECTION_CUE, CORRECTION_LOCAL_CUE
        if cue in (CORRECTION_LOCAL_CUE, CORRECTION_LOCAL_CUE + "（只改动词）"):
            return "例如把「○【△】□」里的△改成◇，可以只写「◇」，也可以写「○◇□」。"
        if cue in (CORRECTION_CUE, CORRECTION_CUE + "（只改动词）"):
            return "改完后写出整句。例如把「○△□」里的△换成◇，输入「○◇□」。"
        return None
    if kind not in ("grammar_transform", "controlled_sentence_production"):
        return None
    if response_operation(question) == "write_sentence":
        if kind == "grammar_transform":
            return "改完后写出整句。例如把「○△□」里的△换成◇，输入「○◇□」。"
        return "按题目要求把词连成完整的一句。需要的助词和句尾也要写。"
    local = local_transform_cue(question)
    if local:
        if local[1] == "只写改后的部分":
            return "只写替换进去的部分。例如把「○△□」里的△换成◇，只输入「◇」。"
        if local[1] == "只写地点和助词":
            return "写出地点，再接上助词。比如「○＋助词＋动作」，只写「○＋助词」，不用打加号。"
        if local[1] == "只写动词到句尾":
            return "从改后的动词写到句尾，后面的请求或提问等表达也要写。动词前面的部分不用抄。"
        if local[1] == "写整个名词短语":
            return "把修饰语和中心名词一起写出来。比如「○修饰△」，两部分都要写。"
        if local[1] == "短语或完整 B 句均可":
            return "可以只写题目指定的词和助词，也可以写改后的整句。不用输入 A 的话或「B：」。"
        if local[1] in ("只写动词", "只写动词 · 汉字或平假名", "只写动词 · 平假名", "只写动词的て形"):
            return "写出变化后的整个动词，词尾也要写。动词以外的部分不用抄。"
    if marked := marked_rewrite_scope(question):
        return marked[1]
    return None


def control_help(question, cue):
    """Explain only the visible controls. No example is drawn from the current exercise."""
    if not has_public_prompt(question) or question.get("requires_audio"):
        return None
    mode = question.get("input_mode")
    if mode in ("text", "typing", "free_text"):
        return _writing_help(question, cue)
    if mode == "choice" and isinstance(cue, str) and not question.get("guided"):
        if question.get("kind") == "vocab_reading_choice" and cue == "选读音":
            # Generated from the lesson and known-word pool, without authored practice metadata.
            from .word_sound_questions import READING_TASK
            if (question.get("task") == READING_TASK and question.get("family") == "word"
                    and question.get("ability") == "reading" and not question.get("ai_generated")
                    and not question.get("personal_rubric")):
                return "在假名选项里找这个词的读音。点一项就提交，不用打字。"
        meta = question.get("practice")
        if isinstance(meta, dict) and meta.get("reviewed") is True and meta.get("schema_version") == 1:
            if question.get("kind") == "vocab_meaning":
                if cue in ("选义", "选本课词义"):
                    return "选这个词或表达的意思。点一项就提交，不用打字。"
                if cue == "选义 · 标记处" or cue.startswith(("选本课词义 ·「", "选句中词义 ·「")):
                    return "看前后文，选标记词的意思。点一项就提交，不用翻译整句。"
            if question.get("kind") in ("grammar_meaning", "reading_comprehension") and cue == "选句意":
                return "选能说明整句话意思的一项，注意句尾。点一项就提交。"
    if mode == "choice" and question.get("kind") == "grammar_meaning" and cue:
        from .question_presentation import grammar_context_focus, nuance_instruction, usage_judgment_cue
        if cue == usage_judgment_cue(question):
            return "先判断说法是否合适，再读逗号后的理由。两部分都符合才点选，点一次就提交。"
        if cue == "这两句在语气或用法上有什么区别？" and nuance_instruction(question):
            return "按原顺序比较前后两句。选一项能说明两句差别的说法，点一次就提交。"
        if cue.endswith((" · 两处合看", " · 看 B 的话")):
            view = question_presentation(question)
            if cue == response_instruction(question, view)[0] and grammar_context_focus(question, view):
                if cue.endswith(" · 两处合看"):
                    return "把两处标记连起来理解。只选一项说明它们合起来的意思或作用，点一次就提交。"
                return "先读 A 的话，再看 B 怎样回应。只选一项说明 B 说的标记部分，点一次就提交。"
    if mode == "choice" and cue in ("选填空", "选填空 · 否定", "选填空 · 过去", "选填空 · 否定・过去"):
        from .question_presentation import choice_gap_parts
        if choice_gap_parts(question):
            return "在心里把选项放进（　）里读一遍。只选空缺部分，点选后直接提交。"
    if mode == "multi_cloze":
        if cue and cue == _sound_gaps(question):
            return "先按 ① 的要求选一项，再选 ② 的总拍数。点编号可改填，填完再提交。"
        spec = question.get("multi_cloze")
        slots = spec.get("slots") if isinstance(spec, dict) else None
        if isinstance(slots, list) and 2 <= len(slots) <= 6 and cue == f"选填空 · {len(slots)} 处":
            return "选完一处会跳到下一空，点编号可改填。「撤销 ②」只清空第 ② 处。填完再提交。"
    if mode == "reorder" and question.get("kind") in ("grammar_reorder", "vocab_usage"):
        from .word_blocks import requires_all_blocks
        if cue == "重排 · 第一个词块已给出":
            return "句首已固定。依次点下方词块填空，文字相同的词块也各用一次。「撤回末项」只退回最后选的一块。"
        if cue in ("重排 · 另组一句", "重排 · 不用变形") and requires_all_blocks(question):
            lead = "上面是例句。用下方词块另组一句。" if cue == "重排 · 另组一句" else "按中文意思排成一句话。"
            return lead + "每块用一次，用完再提交。点错时用「撤回末项」。"
        if cue == "重排 · 另组一句":
            return "上面是例句。用下方词块另组一句，点错时用「撤回末项」。"
        if cue == "重排 · 按动词类别":
            return "按箭头从左到右，依次点选对应类别的动词。点错时用「撤回末项」。"
        if cue == "重排 · 拼出て形":
            return "按上面的变形规则，依次点选词块，拼出一个动词的て形。点错时用「撤回末项」。"
        if cue in ("重排", "重排 · 不用变形"):
            return "按顺序点词块，排好后点提交。点错时用「撤回末项」退回最后一块。"
    return context_choice_help(question)
