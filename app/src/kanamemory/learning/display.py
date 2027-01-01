"""Pure presentation builders for kana intro, hubs, and learning settings views."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence, Set
import re
from typing import Any

from ..card_quote_readings import drop_kana_echo
from ..content_availability import AVAILABLE, state_text
from ..library_search import LIBRARY_TABS, LessonQuery, items_by_tab
from .model import (
    ALL_LIBRARIES,
    EXAM_COMMON_CATEGORY,
    EXAM_COMMON_TRACK,
    STUDY_ORIENTATION_TITLE,
    BatchSizePickerModel,
    KanaFamiliarityOption,
    KanaFamiliarityPageModel,
    KanaIntroExampleModel,
    KanaIntroPageModel,
    KanaIntroWaitModel,
    KindGroupSwitchModel,
    LearningDependenciesPageModel,
    LearningDetailPageModel,
    LearningLibraryPageModel,
    LearningReferencesPageModel,
    LearningSettingsPageModel,
    LibraryEntryRowModel,
    LibraryTabCountModel,
    LibraryUnavailableRowModel,
    PromptSettingsPageModel,
    SettingsHubPageModel,
    UnverifiedReferenceModel,
    WordSensePickerModel,
)

KANA_SPAN_RE = re.compile(r"[ぁ-ゖァ-ヺー]+")


def build_kana_familiarity_model(
    *,
    script_label: str,
    prompt: str,
    handwriting_audio_text: str | None,
) -> KanaFamiliarityPageModel:
    ranges = tuple((m.start(), m.end()) for m in KANA_SPAN_RE.finditer(prompt))
    options = (
        KanaFamiliarityOption(level="new", caption="初学", primary=True),
        KanaFamiliarityOption(level="some", caption="有印象", primary=False),
        KanaFamiliarityOption(level="familiar", caption="已熟悉", primary=False),
    )
    return KanaFamiliarityPageModel(
        script_label=script_label,
        prompt=prompt,
        study_ranges=ranges,
        audio_text=handwriting_audio_text,
        options=options,
    )


def build_kana_intro_model(
    data: Mapping[str, Any],
    *,
    familiarity_level: str,
    diagram: Any,
) -> KanaIntroPageModel:
    example_model = None
    example = data.get("example")
    if example and familiarity_level != "some":
        example_model = KanaIntroExampleModel(
            heading_text=drop_kana_echo(f"{example['form']}（{example['reading']}）"),
            speak_text=example["reading"] or example["form"],
            speak_label="朗读例词：" + example["form"],
            meaning=example["meaning"],
        )
    return KanaIntroPageModel(
        title="快速回顾" if familiarity_level == "some" else "初次学习",
        symbol=data["symbol"],
        subtitle=data["script_label"] + " · " + data["romaji"],
        audio_label=data.get("audio_label") if data.get("audio_text") else None,
        audio_text=data.get("audio_text") or None,
        diagram=diagram if familiarity_level != "some" else None,
        note=data.get("note") or None,
        example=example_model,
    )


def build_kana_intro_wait_model(due_text: str) -> KanaIntroWaitModel:
    return KanaIntroWaitModel(due_text=due_text)


LEARNING_STEPS_CHOICES: tuple[tuple[str, str], ...] = (
    ("standard", "标准（1分 · 10分，约 2 次）"),
    ("reinforced", "加强（1分 · 10分 · 30分，约 3 次）"),
    ("deep", "深度（1分 · 10分 · 30分 · 2小时，约 4 次）"),
    ("custom", "自定义 · 调度器设置"),
)
_LEARNING_STEPS_LABEL_TO_CODE = {label: code for code, label in LEARNING_STEPS_CHOICES}
_LEARNING_STEPS_CODE_TO_LABEL = {code: label for code, label in LEARNING_STEPS_CHOICES}


def learning_steps_code(label: str | None) -> str:
    return _LEARNING_STEPS_LABEL_TO_CODE.get(str(label or ""), "deep")


WORD_INTAKE_CHOICES = {"off": "关闭", "normal": "自动（同时 1–4 个新词）",
                       "short": "时间紧（同时最多 2 个新词）"}


def word_intake_code(label: str | None) -> str:
    return next((mode for mode, name in WORD_INTAKE_CHOICES.items() if name == label), "off")


def _timing_text(timing):
    count, setup, response, audio = timing
    return (f"{count} 道完整计时 · 可核对用时 {(setup + response + audio) / 1000:.1f} 秒"
            f"（题面准备 {setup / 1000:.1f} 秒、作答区间 {response / 1000:.1f} 秒、"
            f"音频调用 {audio / 1000:.1f} 秒）。")


def _operation_details_text(timing=None, exit_reason=None):
    if timing:
        yield _timing_text(timing)
        yield "作答区间含看题和停顿。因分组推迟的等待另计。"
    if exit_reason:
        yield f"离开原因 · {exit_reason}"


def operation_baseline_text(value, experience_labels, trial=None):
    if not value:
        return ""
    total, pairs, changes = value["counts"]
    lines = [f"已存对照 · 关闭分组时完成 {total} 题，{pairs} 对相邻题中切换 {changes} 次。"]
    lines.extend(_operation_details_text(value.get("timing"), value.get("exit_reason")))
    archived = value.get("trial")
    trial = archived or trial
    if trial:
        phase = "已存" if archived else "本轮"
        lines.append(f"关闭分组（已存） → 开启分组（{phase}）")
        lines.extend(_operation_details_text(trial.get("timing"), trial.get("exit_reason")))

        def compare(label, before, after):
            def fraction(n, count):
                return f"{n}/{count}" if count else "暂无样本"
            if before[1] or after[1]:
                lines.append(f"{label} · {fraction(*before)} → {fraction(*after)}")

        _, trial_pairs, trial_changes = trial["counts"]
        compare("切换次数／相邻题对", (changes, pairs), (trial_changes, trial_pairs))
        if pairs and trial_pairs:
            old_share, new_share = changes / pairs, trial_changes / trial_pairs
            lines.append(f"切换占比 · {old_share:.1%} → {new_share:.1%}")
        else:
            lines.append("两轮都要有相邻题，才能比较操作切换占比。")
        compare("展开「怎么答」", value["instructions"], trial["instructions"])
        compare("键入需修改", value["checks"], trial["checks"])
        before, after = value["responses"], trial["responses"]
        compare("未用提示答对", (before[0], sum(before[:2])), (after[0], sum(after[:2])))
        for i, label in enumerate(("用提示", "看答案"), start=2):
            if before[i] or after[i]:
                compare(label, (before[i], sum(before)), (after[i], sum(after)))
        old, new = value["experiences"], trial["experiences"]
        for i, label in enumerate(experience_labels):
            if old[i] or new[i]:
                compare(f"自评「{label}」", (old[i], sum(old)), (new[i], sum(new)))
        if "waits" in trial:
            finished, longest_ms, interrupted = trial["waits"]
            if finished:
                lines.append(f"分组推迟后已出题 {finished} 次，最长等了 {longest_ms / 1000:.1f} 秒（含答题时间）。")
            elif not interrupted:
                lines.append("开启分组期间未观察到推迟。")
            if interrupted:
                lines.append(f"另有 {interrupted} 次未出题或中断，不计入等待时长。")
        if pairs and trial_pairs and trial_changes * pairs < changes * trial_pairs:
            lines.append("这轮切换较少。再对照独答、误触和最长等待，看看是否更顺手。")
        lines.append("每对只看后一题。自评只算主动填写的题，没填不代表没误触。题目难度可能不同。")
        return "\n".join(lines)
    right, wrong, helped, revealed = value["responses"]
    if right + wrong:
        lines.append(f"未用提示答对 {right}/{right + wrong} 题")
    if helped or revealed:
        lines.append(f"用提示 {helped} 题，看答案 {revealed} 题")
    for label, (n, count) in (("展开「怎么答」", value["instructions"]), ("键入时需补填或修改", value["checks"])):
        if count:
            lines.append(f"{label} {n}/{count} 题")
    tags = [f"{tag} {n} 次" for tag, n in zip(experience_labels, value["experiences"]) if n]
    if tags:
        lines.append("自评 · " + "、".join(tags))
    return "\n".join(lines)


def _operation_comparison(counts, responses=None, instructions=None, input_checks=None, experiences=None,
                          difficulties=None, recognition=None, waits=None, timing=None):
    if not counts:
        return ()
    rows = []
    for mode, label in ((False, "关闭时"), (True, "开启时")):
        if mode in counts:
            total, pairs, changes = counts[mode]
            comparison = f"{pairs} 对相邻题中切换 {changes} 次" if pairs else "还没有相邻题"
            rows.append(f"{label}完成 {total} 题，{comparison}。")
            if timing:
                rows.extend(_operation_details_text(timing.get(mode)))
            if mode and waits:
                finished, longest_ms, unknown = waits
                if finished:
                    rows.append(f"因分组推迟后已出题 {finished} 次，最长等了 {longest_ms / 1000:.1f} 秒。"
                                "从第一次让其他题先出算起，含中间的答题时间。")
                if unknown:
                    rows.append(f"另有 {unknown} 次推迟后尚未出题或中途打断，不计入等待时长。")
            for changed, name in ((True, "跨日换句"), (False, "其他选义")):
                for (trial, later, options, stem, choices), values in sorted((recognition or {}).items()):
                    if trial != mode or changed != later:
                        continue
                    correct, attempts, total_ms = values
                    speed = f"，答对时平均 {total_ms / correct / 1000:.1f} 秒" if correct else ""
                    length = (f"题干 {stem * 10 + 1}–{stem * 10 + 10} 字，"
                              f"{options} 个选项共 {choices * 20 + 1}–{choices * 20 + 20} 字")
                    rows.append(f"语法选义 · {name} · 独立答对 {correct}/{attempts} 题{speed}（{length}）。")
            for switched, name in ((False, "继续同操作"), (True, "换操作后")):
                values = (responses or {}).get((mode, switched))
                right, wrong, helped, revealed = values or (0, 0, 0, 0)
                parts = []
                if right + wrong:
                    parts.append(f"未用提示答对 {right}/{right + wrong} 题")
                if helped:
                    parts.append(f"用提示 {helped} 题")
                if revealed:
                    parts.append(f"看答案 {revealed} 题")
                usage = (instructions or {}).get((mode, switched))
                if usage:
                    parts.append(f"展开「怎么答」{usage[0]}/{usage[1]} 题")
                checked = (input_checks or {}).get((mode, switched))
                if checked:
                    parts.append(f"键入时需补填或修改 {checked[0]}/{checked[1]} 题")
                if parts:
                    rows.append(name + " · " + "，".join(parts))
                tags = [f"{label} {n} 次" for (trial, change, label), n in (experiences or {}).items()
                        if (trial, change) == (mode, switched) and n]
                if tags:
                    rows.append(name + " · 自评 · " + "、".join(tags))
            if difficulties:
                details = [(n, before, after, tag) for (trial, before, after, tag), n in difficulties.items()
                           if trial == mode and n]
                for n, before, after, tag in sorted(details, key=lambda row: (-row[0], *row[1:]))[:3]:
                    rows.append(f"{before} → {after} · {tag} {n} 次")
                if len(details) > 3:
                    rows.append(f"另有 {len(details) - 3} 种情况。这里只列本轮自报次数最多的三种。")
    if recognition:
        rows.append("选义从题面显示计到点选，只看未中断、没用提示的复习题。时间含读题和看选项，仅供本轮参考，不影响复习安排。")
    if experiences:
        rows.append("自评只计主动填写的题。误触或没看懂怎么答不会改变原评分。")
    if instructions:
        rows.append("「怎么答」只统计有这个按钮的后一道题。同题多次展开只计一次，不算提示。")
    if input_checks:
        rows.append("只看尝试提交文字的后一题。判分前因空白或格式问题需要修改，同题只计一次。")
    if responses:
        rows.append("每对只看后一题。提前看听力选项或展开中文也算用提示。结果不明的题不列入答题统计。")
    return tuple(rows)


def build_learning_settings_model(
    kind_groups: Mapping[str, Set[str]],
    kind_labels: Mapping[str, str],
    registry_kind_labels: Mapping[str, str],
    enabled_kinds: Set[str],
    *,
    system_japanese: bool,
    batch_sizes: Mapping[str, int],
    size_ranges: Mapping[str, tuple[int, int]],
    learning_steps_preset: str | None = None,
    group_course_operations: bool = False,
    operation_counts: Mapping[bool, tuple[int, int, int]] | None = None,
    operation_responses: Mapping[tuple[bool, bool], tuple[int, int, int, int]] | None = None,
    operation_instructions: Mapping[tuple[bool, bool], tuple[int, int]] | None = None,
    operation_input_checks: Mapping[tuple[bool, bool], tuple[int, int]] | None = None,
    operation_experiences: Mapping[tuple[bool, bool, str], int] | None = None,
    operation_difficulties: Mapping[tuple[bool, str, str, str], int] | None = None,
    operation_recognition: Mapping[tuple[bool, bool, int, int, int], tuple[int, int, int]] | None = None,
    operation_waits: tuple[int, int, int] | None = None,
    operation_timing: Mapping[bool, tuple[int, int, int, int] | None] | None = None,
    word_intake_mode: str | None = None,
    grammar_first: bool = False,
    non_typing_only: bool = False,
) -> LearningSettingsPageModel:
    groups: list[KindGroupSwitchModel] = []
    for title, kinds in kind_groups.items():
        names = [kind_labels.get(kind, label) for kind, label in registry_kind_labels.items() if kind in kinds]
        summary = "、".join(names) if (names and names != [title]) else None
        if kinds == {"vocab_audio_meaning"}:
            summary = "听一个词，选中文意思。可以只开这一项，先不听整句。"
        groups.append(
            KindGroupSwitchModel(
                title=title,
                enabled=bool(kinds & enabled_kinds),
                member_summary=summary,
            )
        )

    def make_picker(family: str, heading: str) -> BatchSizePickerModel:
        low, high = size_ranges[family]
        return BatchSizePickerModel(
            family=family,
            heading=heading,
            items=tuple(str(n) for n in range(low, high + 1)),
            selected=str(batch_sizes[family]),
        )

    steps_picker = None
    if learning_steps_preset is not None:
        selected_label = _LEARNING_STEPS_CODE_TO_LABEL.get(
            learning_steps_preset,
            _LEARNING_STEPS_CODE_TO_LABEL["deep"],
        )
        steps_picker = BatchSizePickerModel(
            family="learning_steps",
            heading="新内容当日复习步骤",
            items=tuple(label for code, label in LEARNING_STEPS_CHOICES
                        if code != "custom" or learning_steps_preset == "custom"),
            selected=selected_label,
        )

    return LearningSettingsPageModel(
        groups=tuple(groups),
        system_japanese=bool(system_japanese),
        word_picker=make_picker("word", "每批新词汇数"),
        grammar_picker=make_picker("grammar", "每批新语法数"),
        orientation_title=STUDY_ORIENTATION_TITLE,
        learning_steps_picker=steps_picker,
        group_course_operations=group_course_operations,
        operation_comparison=_operation_comparison(operation_counts, operation_responses, operation_instructions,
                                                  operation_input_checks, operation_experiences, operation_difficulties,
                                                  operation_recognition, operation_waits, operation_timing),
        grammar_first=grammar_first,
        non_typing_only=non_typing_only,
        word_intake_picker=(None if word_intake_mode is None else BatchSizePickerModel(
            "word_intake", "新词穿插（试用）", tuple(WORD_INTAKE_CHOICES.values()),
            WORD_INTAKE_CHOICES.get(word_intake_mode, WORD_INTAKE_CHOICES["off"]),
        )),
    )


def build_prompt_settings_model(prefs: Mapping[str, Any]) -> PromptSettingsPageModel:
    return PromptSettingsPageModel(
        furigana=bool(prefs.get("furigana", False)),
        number=bool(prefs.get("number", False)),
    )


def build_settings_hub_model(version: str, build_number: int) -> SettingsHubPageModel:
    return SettingsHubPageModel(version=version, build_number=build_number)


LIBRARY_STAGE_LABELS = {
    "intro": "初次学习",
    "guide": "跟着做",
    "bridge": "待独立练习",
    "check": "学习中",
    "done": "已加入复习",
}


def build_learning_library_model(
    loaded: Sequence[dict[str, Any]],
    *,
    family: str,
    offset: int,
    query: str,
    category: str,
    library: str,
    titles: Mapping[str, str],
    availability: Any,
    core_library_id: str,
    enrolled_ids: Set[str],
    get_item_state: Callable[[str], Mapping[str, Any] | None],
    title_role_fn: Callable[[Mapping[str, Any]], str],
) -> LearningLibraryPageModel:
    def library_label(item: Mapping[str, Any]) -> str:
        if item["id"].startswith("local:"):
            return "个人材料"
        provider = availability.catalogue.provider(item["id"])
        if provider is None and availability.available(item["id"]):
            provider = core_library_id
        return titles.get(provider, "不可用的库") if provider else "不可用的库"

    search = LessonQuery(query)
    tabs = items_by_tab(loaded)
    all_items = tabs[family] if family in tabs else [item for item in loaded if item.get("family") == family]

    def selection(tab_items: Sequence[dict[str, Any]], cat: str, lib: str) -> dict[str, Any]:
        states = {
            item["id"]: availability.state_of(item["id"], {"dictionary_only": item.get("dictionary_only") is True})
            for item in tab_items
        }
        multiple = len(titles) > 1 or any(st != AVAILABLE for st in states.values())
        labels = {item["id"]: library_label(item) for item in tab_items} if multiple else {}
        library_names = [ALL_LIBRARIES, *dict.fromkeys(labels.values())]
        chosen_lib = lib if lib in library_names else ALL_LIBRARIES
        tracks = [EXAM_COMMON_CATEGORY] if any(item.get("curriculum_track") == EXAM_COMMON_TRACK for item in tab_items) else []
        categories = ["全部主题", *tracks, *dict.fromkeys(item.get("category", "基础") for item in tab_items)]
        chosen_cat = cat if cat in categories else "全部主题"
        found = [
            item
            for item in tab_items
            if (
                chosen_cat == "全部主题"
                or item.get("category", "基础") == chosen_cat
                or chosen_cat == EXAM_COMMON_CATEGORY and item.get("curriculum_track") == EXAM_COMMON_TRACK
            )
            and search.matches(item)
            and (chosen_lib == ALL_LIBRARIES or labels.get(item["id"]) == chosen_lib)
        ]
        return {
            "states": states,
            "multiple": multiple,
            "labels": labels,
            "library_names": library_names,
            "library": chosen_lib,
            "categories": categories,
            "category": chosen_cat,
            "found": found,
        }

    shown = selection(all_items, category, library)
    states, multiple, labels = shown["states"], shown["multiple"], shown["labels"]
    library_names, chosen_library = shown["library_names"], shown["library"]
    categories, chosen_category = shown["categories"], shown["category"]
    found_all = shown["found"]
    unavailable = [item for item in found_all if states[item["id"]] != AVAILABLE]
    items = [item for item in found_all if states[item["id"]] == AVAILABLE]
    if chosen_category == EXAM_COMMON_CATEGORY:
        items.sort(key=lambda item: item.get("priority", 3))

    count_line = f"共 {len(items)} 项 · 已加入 {sum(item['id'] in enrolled_ids for item in items)} 项" + (
        f" · 不可用 {len(unavailable)} 项" if unavailable else ""
    )
    other_tabs: list[LibraryTabCountModel] = []
    for other in (tab for tab in LIBRARY_TABS if search and tab != family):
        chosen = selection(tabs[other], chosen_category, chosen_library)
        count = sum(chosen["states"][item["id"]] == AVAILABLE for item in chosen["found"])
        if count:
            other_tabs.append(LibraryTabCountModel(family=other, label=f"{LIBRARY_TABS[other]}里有 {count} 项"))

    next_item = next((item for item in items if item["id"] not in enrolled_ids), None)
    clamped_offset = max(0, min(offset, ((len(items) - 1) // 12) * 12)) if items else 0
    page_slice = items[clamped_offset : clamped_offset + 12]
    page_fragment = {
        "kind": "learning_library_page",
        "family": family,
        "query": query,
        "category": chosen_category,
        "offset": clamped_offset,
        "ordered_ids": [item["id"] for item in page_slice],
    }

    entry_rows: list[LibraryEntryRowModel] = []
    for item in page_slice:
        st = get_item_state(item["id"])
        status = "尚未加入" if not st else LIBRARY_STAGE_LABELS.get(st.get("stage"), "学习中")
        meaning_text = item.get("meaning", item.get("instruction", {}).get("summary", ""))
        btn_text = (
            item["title"]
            + "\n"
            + meaning_text
            + " · "
            + status
            + (" · 所属库：" + labels[item["id"]] if multiple else "")
        )
        study_len = len(item["title"]) if (title_role_fn(item) == "study" and item["title"]) else 0
        entry_rows.append(
            LibraryEntryRowModel(
                item=item,
                button_text=btn_text,
                study_title_length=study_len,
                reading=item.get("reading") or "",
                meaning=meaning_text,
                displayed_status=status,
                library_label=labels[item["id"]] if multiple else "",
                feedback_fragment={
                    "kind": "learning_library_entry",
                    "target_id": item["id"],
                    "item_snapshot": item,
                    "displayed_status": status,
                },
            )
        )

    unavail_rows: list[LibraryUnavailableRowModel] = []
    for item in unavailable[:50]:
        st_text = state_text(states[item["id"]])
        unavail_rows.append(
            LibraryUnavailableRowModel(
                text=item.get("title", item["id"])
                + " · "
                + st_text
                + (" · 所属库：" + labels[item["id"]] if multiple else ""),
                feedback_fragment={
                    "kind": "learning_library_entry",
                    "target_id": item["id"],
                    "displayed_status": st_text,
                },
            )
        )

    return LearningLibraryPageModel(
        family=family,
        query=query,
        categories=tuple(categories),
        category=chosen_category,
        library_names=tuple(library_names),
        library=chosen_library,
        multiple_libraries=multiple,
        show_all_words_button=family == "word",
        count_line=count_line,
        other_tab_counts=tuple(other_tabs),
        next_item=next_item,
        page_feedback_fragment=page_fragment,
        entries=tuple(entry_rows),
        has_previous=bool(clamped_offset),
        has_next=clamped_offset + 12 < len(items),
        previous_offset=clamped_offset - 12,
        next_offset=clamped_offset + 12,
        unavailable_heading=(
            f"暂不可用 {len(unavailable)} 项（学习记录保留，不能加入或练习）" if unavailable else None
        ),
        unavailable_rows=tuple(unavail_rows),
        exposed_summary_items=tuple({"id": item["id"], "abilities": ["understanding"]} for item in page_slice),
        matched_ids=tuple(str(item["id"]) for item in items),
    )


def build_detail_page_model(
    item: dict[str, Any],
    *,
    title_role: str,
    verified_teaching: bool,
    enrolled: bool,
    position_line: str | None = None,
    previous_content_id: str | None = None,
    next_content_id: str | None = None,
) -> LearningDetailPageModel:
    notice = None
    if not verified_teaching:
        notice = (
            "学习材料尚不完整。"
            if item.get("instruction_status") == "instruction_missing"
            else "待核验草稿 · 可预览，暂不作为正式教案。"
        )
        if item.get("instruction_status") == "instruction_missing" and item["id"].startswith("local:ai:"):
            notice = "待核验草稿 · 学习材料尚不完整。"
    page_title = "读音规则" if item.get("domain") == "pronunciation" else "单词" if item["family"] == "word" else "语法"
    return LearningDetailPageModel(
        page_title=page_title,
        item=item,
        title_role=title_role,
        unverified_notice=notice,
        has_dependencies=bool(item.get("depends_on")),
        verified_teaching=verified_teaching,
        enrolled=enrolled,
        action_label="继续学习" if enrolled else "学习这一用法",
        position_line=position_line,
        previous_content_id=previous_content_id,
        next_content_id=next_content_id,
    )


def build_references_page_model(
    item: Mapping[str, Any],
    known_sources: Mapping[str, Mapping[str, Any]],
) -> LearningReferencesPageModel:
    entries = [known_sources.get(key, {"title": key}) for key in item.get("source_ids", [])]
    ref_lines = tuple(
        entry.get("title", "") + ("\n" + entry["url"] if entry.get("url") else "") for entry in entries
    )
    extra_urls = tuple(dict.fromkeys(item.get("source_urls", [])))
    return LearningReferencesPageModel(
        item_title=item["title"],
        reference_lines=ref_lines,
        extra_urls=extra_urls,
    )


def build_dependencies_page_model(item: Mapping[str, Any], plan: Mapping[str, Any]) -> LearningDependenciesPageModel:
    prereqs = tuple(p for p in plan["items"] if p["id"] != item["id"])
    return LearningDependenciesPageModel(
        heading="先理解这些内容，再学习「" + item["title"] + "」。",
        prerequisites=prereqs,
        unresolved=bool(plan["unresolved"]),
    )


def build_word_sense_picker_model(word: Mapping[str, Any], sense_items: Sequence[dict[str, Any]]) -> WordSensePickerModel:
    return WordSensePickerModel(form=word["form"], sense_items=tuple(sense_items))


def related_item_caption(item: Mapping[str, Any]) -> str:
    """Concise caption for a related knowledge-point link on a result detail page."""
    title = str(item.get("title") or "").strip()
    reading = str(item.get("reading") or "").strip()
    if item.get("family") == "word" and reading and reading != title:
        return f"{title}（{reading}）"
    return title


def build_unverified_reference_model(
    item: Mapping[str, Any],
    return_caption: str,
    *,
    page: str = "learning_prerequisite",
) -> UnverifiedReferenceModel:
    missing = item.get("instruction_status") == "instruction_missing"
    return UnverifiedReferenceModel(
        page=page,
        title="学习材料尚不完整" if missing else "材料待核验",
        body="学习材料尚不完整。" if missing else "材料尚待核验，仅可预览草稿。",
        preview_label="查看材料" if missing else "预览草稿",
        return_label=return_caption,
    )
