"""Build optional recall cards from a historical snapshot and supplied lesson.

No queries or writes. Keep the original question and its presentation flags
even when the current catalogue has a different active template.
"""
from __future__ import annotations

import kanamemory.learning_questions as learning_questions
import kanamemory.question_support as question_support
from ..question_presentation import question_presentation
from ..reading_reflection import REPORTS
from .progress import action_snapshot, grammar_check_reason


def grammar_recall_card(row, *, fact=False):
    """Reconstruct the reviewed question without exposing the previous choice or clues."""
    from ..course_line.gap_feedback import grammar_recheck, grammar_record_recall
    if not grammar_check_reason(row, fact=fact):
        return None
    if row["outcome"] == "correct":
        check = grammar_record_recall(action_snapshot(row), action_snapshot(row, "result_json"))
    elif row["outcome"] == "incorrect" and not row["assisted"] and not row["translated"]:
        check = grammar_recheck(action_snapshot(row), action_snapshot(row, "result_json"))
    else:
        return None
    if fact:
        if not check or check.focus != "细节":
            return None
        return check.sentence + "\n" + action_snapshot(row)["task"], check.answer
    if check:
        return f"{check.sentence}\n想想{check.title.removeprefix('选')}", check.answer
    return None


def last_word_check(row, report):
    """Describe only what happened on the last formal answer, without assigning a cause."""
    reading = row["ability"] == "reading"
    if reading:
        if row["kind"] not in ("vocab_reading", "vocab_reading_choice"):
            return None
        label = "上次读音"
    elif row["ability"] == "listening":
        if row["kind"] not in ("vocab_audio_meaning", "vocab_audio_word") or not row["played"]:
            return None
        label = "上次听词"
        if row["previewed"] and row["outcome"] == "correct":
            return label + " · 提前看选项后答对"
    elif row["ability"] == "use":
        if row["kind"] == "vocab_recall":
            snapshot = action_snapshot(row)
            if (not question_support.is_single_reading_recall(snapshot)
                    or snapshot.get("target_id") != row["content_id"]):
                return None
            if row["outcome"] == "incorrect" and (report == "typo" or row["category"] == "spelling"
                                                  or row["reading_correct"] == 1):
                return None
            label = "上次假名回忆"
            if "after_spelling" in row.keys():
                return f"{label}未答对 · 随后选写法答对 {row['after_spelling']} 次"
            if row["outcome"] == "incorrect" and report in ("forgot", "confused"):
                return label + " · 自评" + REPORTS[report]
        elif row["kind"] == "vocab_orthography":
            label = "上次选写法"
        else:
            return None
    elif row["ability"] != "understanding" or row["kind"] != "vocab_meaning":
        return None
    else:
        label = "上次词义"
    if row["outcome"] == "revealed":
        return label + " · 查看了答案"
    if reading and row["outcome"] == "incorrect":
        if report == "typo" or row["category"] == "spelling" or row["reading_correct"] == 1:
            return None
        if report in ("forgot", "confused"):
            return label + " · 自评" + REPORTS[report]
    if row["outcome"] == "incorrect":
        return label + " · 未答对"
    if row["translated"]:
        return label + " · 展开中文后答对"
    if row["assisted"]:
        return label + " · 用提示后答对"
    if reading and row["kind"] == "vocab_reading_choice" and report in ("guessed", "unsure"):
        return label + " · 自评" + REPORTS[report]
    if row["rating"] == 1:
        return label + " · 再学一次"
    return None


def safe_recall_prompt(prompt, title, reading, *, marked_sentence=False):
    """Hide the complete reading in a headword, a reviewed sentence or a gloss."""
    import re
    from unicodedata import normalize
    from ..kana_orthography import kana_sound_key

    text = normalize("NFKC", prompt)
    given = "".join(ch for ch in text if "ぁ" <= ch <= "ゖ" or "ァ" <= ch <= "ヶ" or ch == "ー")
    if not given:
        return True
    target, clue = kana_sound_key(reading), kana_sound_key(given)
    if not target or not clue:
        return False
    if target in clue:
        if not marked_sentence:
            return False
        # In 午後は晴れ, は and れ are separated by the actual target kanji.
        # Punctuation and whitespace must still not conceal a spelt-out reading.
        for run in re.split("[一-鿿々]+", text):
            kana = re.sub("[^ぁ-ゖァ-ヶー]", "", run)
            if kana and target in (kana_sound_key(kana) or ""):
                return False
    # An original headword can include okurigana. In a Chinese gloss, accept only
    # separate usage hints that share no kana with the answer.
    if (prompt == title or marked_sentence) and any("一" <= ch <= "鿿" for ch in prompt):
        return True
    return any("一" <= ch <= "鿿" for ch in prompt) and set(clue).isdisjoint(target)


def kana_recall_card(row, item):
    """Replay only the public cue from the last reviewed question, with today's exact reading."""
    from ..question_presentation import has_public_prompt, recall_input_cue
    snapshot = action_snapshot(row)
    prompt, reading = snapshot.get("prompt"), item.get("reading")
    if (not question_support.is_single_reading_recall(snapshot) or snapshot.get("target_id") != item.get("id")
            or (item.get("revision") and snapshot.get("revision") != item["revision"])
            or not has_public_prompt(snapshot) or item.get("personal_reading", {}).get("pending")
            or not isinstance(prompt, str) or not prompt.strip() or not reading or reading != snapshot.get("answer")
            or ("variant" in snapshot and not learning_questions.matches_current_word_template(item, snapshot))
            or not safe_recall_prompt(prompt, item.get("title"), reading)):
        return None
    # Preserve sense restrictions from the original task without copying the result.
    cue = recall_input_cue(snapshot)
    task = cue[0] if cue else snapshot.get("task")
    if not isinstance(task, str) or any("ぁ" <= ch <= "ヿ" or "ｦ" <= ch <= "ﾟ" for ch in task):
        return None
    if task and task not in ("读音 · 只写平假名", "读音 · 假名", "写出平假名读音。"):
        prompt += "\n" + task
    return prompt, reading


def visual_word_card(row, item):
    """Look back in the original direction. Never derive a surface from a lemma."""
    from ..question_presentation import has_public_prompt, marked_spelling_prompt
    q = action_snapshot(row)
    kind, title, answer = q.get("kind"), item.get("title"), q.get("answer")
    if (kind != row["kind"] or q.get("family") != "word" or q.get("ability") != row["ability"]
            or q.get("strict") is not True or q.get("guided") or not has_public_prompt(q) or q.get("requires_audio")
            or not q.get("target_id") or q["target_id"] != item.get("id")
            or not q.get("revision") or q["revision"] != item.get("revision")
            or item.get("personal_reading", {}).get("pending") or not recall_voice(item)
            or not isinstance(title, str) or not title or not isinstance(answer, str) or not answer):
        return None
    if kind == "vocab_orthography" and row["ability"] == "use":
        marked = marked_spelling_prompt(q)
        kanji = {ch for ch in answer if "一" <= ch <= "鿿"}
        if (not marked or not kanji or not kanji.isdisjoint(q["prompt"])
                or not learning_questions.matches_current_word_template(item, q)
                or not learning_questions.has_single_choice_answer(q)):
            return None
        return marked[0] + "\n想想标记处的写法", answer
    if row["ability"] != "reading" or not recall_voice({"reading": answer}):
        return None
    prompt = q.get("prompt")
    if (not isinstance(prompt, str) or not any("一" <= ch <= "鿿" for ch in title)
            or not safe_recall_prompt(prompt, title, answer, marked_sentence=kind == "vocab_reading")):
        return None
    if kind == "vocab_reading_choice":
        if (q.get("input_mode") == "choice" and q.get("task") == "読み方" and prompt == title
                and answer == item["reading"] and not question_presentation(q)["folded_hint"]
                and ("variant" not in q or learning_questions.matches_current_word_template(item, q))
                and learning_questions.has_single_choice_answer(q)):
            return title, answer
        return None
    if (kind != "vocab_reading" or q.get("input_mode") not in ("text", "typing", "free_text")
            or q.get("choices") or not learning_questions.matches_current_word_template(item, q)
            or not learning_questions.grade_learning_answer(q, answer).get("correct")):
        return None
    return _written_reading_card(q, item)


def _written_reading_card(q, item):
    """Use the visible task's own sense or occurrence, never infer a missing span."""
    prompt, answer, title, task = q["prompt"], q["answer"], item["title"], q.get("task")
    view = question_presentation(q)
    if view["folded_hint"] or "【" in prompt or "】" in prompt:
        return None
    meta = q.get("practice")
    meaning = item.get("meaning")
    sense = (isinstance(meaning, str) and bool(meaning.strip())
             and task in (f"本课义项：{meaning}。写出日语假名读法。", f"本课义项：{meaning}。写出本课所学的假名读法。"))
    if meta is None and answer == item["reading"]:
        if prompt == title and sense and safe_recall_prompt(meaning, None, answer):
            return f"{title}\n本课义项 · {meaning}", answer
        if (task == f"只写句中「{title}」在本课中的假名读法，不必写整句。"
                and prompt != title and prompt.find(title) == prompt.rfind(title) >= 0):
            return prompt.replace(title, f"【{title}】") + "\n想想标记处的读音", answer
        return None
    if (not isinstance(meta, dict) or meta.get("reviewed") is not True or meta.get("schema_version") != 1
            or meta.get("task_family") != "contextual_reading" or meta.get("scaffold") != "retrieval"):
        return None
    spans = view["target_spans"]
    if len(spans) != 1 or spans != meta.get("target_spans"):
        return None
    span = spans[0]
    word = span["quote"]
    focused = meta.get("coverage_scope") == "focused" and meta.get("assessed_ids") == [item["id"]]
    if focused and prompt == word == title and task == "写出假名读法。" and answer == item["reading"]:
        if isinstance(meaning, str) and meaning.strip() and safe_recall_prompt(meaning, None, answer):
            return f"{title}\n本课义项 · {meaning}", answer
        return None
    if focused and sense and word != prompt and any("一" <= ch <= "鿿" for ch in word):
        if not safe_recall_prompt(meaning, None, answer):
            return None
        marked = prompt[:span["start"]] + "【" + word + "】" + prompt[span["end"]:]
        return f"{marked}\n本课义项 · {meaning}\n想想标记处的读音", answer
    if (not any("一" <= ch <= "鿿" for ch in word)
            or task not in ("标记部分怎么读？", f"只写「{word}」在本课中的假名读法。",
                            f"只写句中「{word}」在本课中的假名读法，不必写整句。")):
        return None
    marked = prompt[:span["start"]] + "【" + word + "】" + prompt[span["end"]:]
    return marked + "\n想想标记处的读音", answer


def meaning_recall_card(row, item):
    """Use only a reviewed public prompt from the current lesson version."""
    from ..question_presentation import context_meaning_prompt, kana_meaning_prompt
    q = action_snapshot(row)
    if (q.get("guided") or q.get("family") != "word" or q.get("ability") != "understanding"
            or not q.get("target_id") or q["target_id"] != item.get("id")
            or not q.get("revision") or q["revision"] != item.get("revision")
            or item.get("personal_reading", {}).get("pending")):
        return None
    prompt = kana_meaning_prompt(q)
    if not prompt:
        prompt = context_meaning_prompt(q)
        if (not prompt or not learning_questions.has_single_choice_answer(q)
                or not learning_questions.matches_current_word_template(item, q)):
            return None
        cue, sentence, _word = prompt
        return f"{sentence}\n{cue.replace('选', '想想', 1)}", q["answer"]
    if not prompt or not learning_questions.has_single_choice_answer(q):
        return None
    cue, sentence, word = prompt
    answer = q["answer"]
    if answer in sentence or answer in cue:
        return None
    if "variant" in q and not learning_questions.matches_current_meaning(item, q):
        return None
    if word != item.get("reading") and (word == sentence or "variant" not in q):
        return None
    if word == sentence:
        return f"{word}\n想想本课词义（可能有同音词）", answer
    return f"{sentence}\n{cue.replace('选', '想想', 1)}", answer


def recall_voice(item):
    """Only the lemma's own kana, never the user's response, sentence or translation."""
    from ..kana_orthography import kana_sound_key
    reading = item.get("reading")
    if (not isinstance(reading, str) or not reading or len(reading) > 32
            or not all("ぁ" <= ch <= "ゖ" or "ァ" <= ch <= "ヺ" or ch == "ー" for ch in reading)):
        return ""
    key = kana_sound_key(reading)
    if not key or key[0] in "ぁぃぅぇぉっゃゅょゎゕゖー" or key.endswith("っ") or "っっ" in key or "ーー" in key:
        return ""
    return reading


def visual_replay(item, row, kana, spelling):
    """Never substitute the dictionary reading for the form marked in the sentence."""
    voice = recall_voice(item)
    if not voice or item.get("personal_reading", {}).get("pending"):
        return ""
    if kana:
        if kana[1] == voice:
            return voice
        if row["kind"] == "vocab_reading" and not item.get("personal_reading"):
            return recall_voice({"reading": kana[1]})
    if spelling:
        from ..question_presentation import reviewed_kana_span
        q = action_snapshot(row)
        span = reviewed_kana_span(q, "contextual_orthography")
        if not span:
            return ""
        if spelling[1] == item.get("title") and span["quote"] == voice:
            return voice
        if item.get("personal_reading"):
            return ""
        approved = question_support.course_answer_audio_text(q, lookup_item=lambda _: item)
        if approved == span["quote"] and approved != voice:
            return recall_voice({"reading": approved})
    return ""


def _reviewed_word_stimulus(q, item, voice):
    """Allow an exact current headword or a final full stop, never a sentence or a gloss."""
    meta = q.get("practice")
    if (q["kind"] != "vocab_audio_meaning" or "variant" not in q or item.get("personal_reading")
            or item.get("ai_generated") or item.get("personal_revision") or not isinstance(meta, dict)
            or meta.get("task_family") != "audio_meaning_choice" or meta.get("reviewed") is not True
            or meta.get("coverage_scope") != "focused" or meta.get("assessed_ids") != [item["id"]]):
        return False
    audio = q.get("audio_text")
    return audio == voice + "。" or (
        isinstance(audio, str) and audio == item.get("title") and 0 < len(audio) <= 32
        and all("一" <= c <= "鿿" or "ぁ" <= c <= "ゖ" or "ァ" <= c <= "ヺ" or c in "ー々" for c in audio)
    )


def listening_recall_card(row, item):
    """Replay only the original word stimulus. Reveal the lesson reading after listening."""
    q = action_snapshot(row)
    voice = recall_voice(item)
    if (not voice or not row["played"] or item.get("personal_reading", {}).get("pending")
            or q.get("guided") or q.get("family") != "word" or q.get("ability") != "listening"
            or not q.get("target_id") or q["target_id"] != item.get("id")
            or not q.get("revision") or q["revision"] != item.get("revision")
            or q.get("input_mode") != "choice"
            or q.get("kind") not in ("vocab_audio_meaning", "vocab_audio_word")
            or q["kind"] != row["kind"] or not learning_questions.has_single_choice_answer(q)):
        return None
    if "variant" in q and not learning_questions.matches_current_word_template(item, q):
        return None
    if q.get("audio_text") != voice and not _reviewed_word_stimulus(q, item, voice):
        return None
    if q["kind"] == "vocab_audio_word":
        if q["answer"] != item.get("title"):
            return None
        return "先听，再想本课写法。", voice
    if "variant" not in q and item.get("meaning") and q["answer"] != item["meaning"]:
        return None
    return "先听，再想本课词义。", f"{voice}\n{q['answer']}"


def sentence_recall_card(row, item):
    from ..course_line.gap_feedback import heard_sentence_recheck

    q = action_snapshot(row)
    if (not row["current_evidence"] or not row["played"] or row["previewed"] or row["translated"]
            or row["outcome"] != "incorrect" or row["assisted"] or row["rating"] != 1
            or item.get("personal_revision") or item.get("ai_generated")
            or q.get("id") != row["question_id"] or q.get("kind") != row["kind"]
            or not learning_questions.matches_current_word_template(item, q)):
        return None
    check = heard_sentence_recheck(q, action_snapshot(row, "result_json"))
    if check:
        return check.title, check.answer
    return None
