"""Pure display, filtering, validation and provenance rules for examples (design 13, S7.2)."""
from __future__ import annotations

from copy import deepcopy

from .model import (
    LEXICAL_STATUS_LABELS,
    BackgroundHintModel,
    EditorFieldSpec,
    EditorFormModel,
    EditorPreviewValidation,
    ExampleSourceEntry,
    ExampleSourcesModel,
    HintRowModel,
    LexicalAssociationAudit,
    LexicalProvenanceModel,
    LexicalSourceCredit,
    LexicalSourcesModel,
    LexicalTranslationAudit,
    SentenceSourceItem,
)

_HINT_NAMES = {"meaning": "词义", "reading": "读法", "rule": "用法"}


def title_highlight(item: dict, text: str) -> list[dict]:
    """Highlight the word title itself when a fallback sentence has no reference spans."""
    title = item.get("title", "") if item.get("family") == "word" else ""
    start = text.find(title) if title else -1
    return [{"start": start, "end": start + len(title), "quote": title}] if start >= 0 else []


def authored_example_order(item: dict) -> dict[str, int]:
    """Ordered rank map of a lesson's own authored introductory examples.

    Preserves primary teaching priority: instruction.example first, then item.examples
    and instruction.examples in authored order, so shorter later examples never push
    the primary examples off the intro card.
    """
    order: dict[str, int] = {}
    if not isinstance(item, dict):
        return order
    instruction = item.get("instruction", {})
    primary = instruction.get("example", "") if isinstance(instruction, dict) else ""
    if isinstance(primary, str) and primary.strip():
        order.setdefault(primary, len(order))
    sources = (
        item.get("examples", []),
        instruction.get("examples", []) if isinstance(instruction, dict) else [],
    )
    for examples in sources:
        if not isinstance(examples, list):
            continue
        for example in examples:
            text = example.get("text", "") if isinstance(example, dict) else ""
            if isinstance(text, str) and text.strip():
                order.setdefault(text, len(order))
    return order


def select_intro_card_examples(
    item: dict,
    entries: list[dict],
    *,
    limit: int,
    is_background_known,
    other_targets,
    authored_only: bool = False,
) -> tuple[list[dict], list[dict]]:
    """Choose card examples without leaking unannotated expansion sentences.

    1. Authored lesson examples (instruction.example, examples[0..]) always rank first in
       their authored order (immune to higher progress scores on uncurated expansion rows).
    2. When ``authored_only=True`` (first-contact intro cards) and the lesson has authored
       examples in ``entries``, return only authored examples passing ``is_background_known``
       (never pad or fall back to expansion sentences that may contain unannotated later words).
    3. Otherwise (detail pages filling remaining slots up to ``limit``, or synthetic/custom
       catalogues with no authored example in ``entries``), admit non-authored examples only
       when they have explicit background references and every referenced item is known.
    """
    intro_order = authored_example_order(item)
    authored: list[tuple[int, int, dict]] = []
    others: list[dict] = []
    for index, entry in enumerate(entries):
        rank = intro_order.get(entry.get("text", ""))
        if rank is not None:
            authored.append((rank, index, entry))
        else:
            others.append(entry)
    authored.sort(key=lambda row: (row[0], row[1]))

    shown: list[dict] = []
    excluded: list[dict] = []
    for _, _, entry in authored:
        if is_background_known(entry):
            if not limit or len(shown) < limit:
                shown.append(entry)
        else:
            excluded.append(entry)
    if authored and authored_only:
        return (shown[:limit] if limit else shown), excluded
    if limit and len(shown) >= limit:
        return shown[:limit], excluded

    for entry in others:
        if limit and len(shown) >= limit:
            break
        targets = other_targets(entry)
        if targets and is_background_known(entry):
            shown.append(entry)
        else:
            excluded.append(entry)
    return (shown[:limit] if limit else shown), excluded


def build_hint_rows(hints: list[dict], *, already_shown=()) -> list[HintRowModel]:
    if isinstance(already_shown, str):
        already_shown = (already_shown,)
    shown = {text.strip() for text in already_shown}
    surface = any(h.get("surface") for h in hints)
    rows: list[HintRowModel] = []
    for hint in hints:
        if not hint.get("text") or hint["text"].strip() in shown or (surface and hint["kind"] == "reading"):
            continue
        name = "基本形读法" if hint.get("scope") == "lemma" else _HINT_NAMES.get(hint["kind"], "")
        rows.append(
            HintRowModel(
                caption=name + "：" + hint["text"],
                fragment={"kind": "example_hint", "hint": deepcopy(hint)},
            )
        )
    return rows


def build_background_hints(example_id: str, reference: dict, refs: list[dict]) -> list[BackgroundHintModel]:
    """Build at most 2 non-overlapping lexical background support lines."""
    rows: list[BackgroundHintModel] = []
    seen: set[str] = set()
    for ref in sorted(refs, key=lambda r: r["spans"][0]["start"]):
        if (
            ref["target_id"] == reference["target_id"]
            or ref["target_id"] in seen
            or ref["target"].get("family") != "word"
            or any(
                a["start"] < b["end"] and b["start"] < a["end"]
                for a in ref["spans"]
                for b in reference["spans"]
            )
        ):
            continue
        surface = ref.get("hint", {}).get("rule", "")
        support = [
            (
                surface
                if h["kind"] == "reading" and ref.get("surface_hint")
                else ("基本形读法：" + h["text"] if h.get("scope") == "lemma" else h["text"])
            )
            for h in ref["hints"]
            if h["kind"] in {"meaning", "reading"}
        ]
        if support:
            quote = "／".join(dict.fromkeys(s["quote"] for s in ref["spans"]))
            support = [value for value in support if value != quote]
            if not support:
                continue
            caption = quote + " · " + " · ".join(dict.fromkeys(support))
            rows.append(
                BackgroundHintModel(
                    caption=caption,
                    study_end=len(quote),
                    fragment={
                        "kind": "example_background_hint",
                        "example_id": example_id,
                        "reference": deepcopy(ref),
                        "displayed_support": deepcopy(support),
                    },
                )
            )
            seen.add(ref["target_id"])
            if len(rows) == 2:
                break
    return rows


def resolve_detail_selection(
    refs: list[dict],
    reference_id: str | None,
    choices,
) -> tuple[dict | None, list[dict], list[str] | None, list[dict]]:
    """Resolve active reference, linked overlap choices and remaining visible candidates."""
    linked = [r for r in refs if r["id"] in (choices or ())]
    if len(linked) == 1:
        reference_id = linked[0]["id"]
    resolved_choices = [r["id"] for r in linked] if len(linked) > 1 else None
    selected = next((r for r in refs if r["id"] == reference_id), refs[0] if refs else None)
    pool = linked if resolved_choices else refs
    candidates = [
        r
        for r in pool
        if (not selected or r["id"] != selected["id"]) and not r.get("library_unavailable")
    ]
    return selected, linked, resolved_choices, candidates


def filter_redundant_explanation(
    example: dict,
    selected: dict,
    hints: list[dict],
    translation_values: tuple[str, ...],
) -> str:
    """Omit legacy redundant default word explanations and already-shown lines."""
    explanation = "" if selected.get("personal_withdrawal_id") else selected.get("explanation", "")
    shown = {
        *(value.strip() for value in translation_values),
        *(h["text"].strip() for h in hints),
    }
    focus = "／".join(s["quote"] for s in selected["spans"])
    default_word = focus + "：" + selected["target"].get("meaning", "") + "。" + example.get("translation", "")
    if selected["target"].get("family") == "word" and explanation == default_word:
        return ""
    return "\n".join(line for line in explanation.splitlines() if line.strip() not in shown)


def build_editor_form(item: dict, existing: dict | None) -> EditorFormModel:
    is_word = item["family"] == "word"
    raw_fields = [
        ("text", "日文例句", existing["text"] if existing else ""),
        ("translation", "中文意思", existing.get("translation", "") if existing else ""),
        ("focus", "要强调的片段", ""),
        ("meaning", "简短词义提示", item.get("meaning", "") if is_word else ""),
        ("reading", "当前词的读法提示", item.get("reading", "") if is_word else ""),
        ("rule", "本例表达的用法提示", ""),
        ("explanation", "本例的解释", ""),
    ]
    specs = tuple(
        EditorFieldSpec(
            key=key,
            caption=caption,
            value=value,
            study_role=key in {"text", "focus", "reading"},
            readonly=bool(existing and key in {"text", "translation"}),
        )
        for key, caption, value in raw_fields
    )
    return EditorFormModel(
        title=item["title"],
        screen_title="添加例句" if not existing else "添加关联",
        fields=specs,
        is_existing=existing is not None,
    )


def validate_editor_preview(values: dict[str, str], existing: dict | None) -> EditorPreviewValidation:
    merged = dict(values)
    if existing:
        merged.update(text=existing["text"], translation=existing.get("translation", ""))
    text = merged.get("text", "")
    translation = merged.get("translation", "")
    focus = merged.get("focus", "")
    if not text.strip() or (not existing and not translation.strip()) or not focus.strip():
        return EditorPreviewValidation(ok=False, error="请填写日文、中文意思和要强调的片段。")
    starts: list[int] = []
    cursor = 0
    while focus and (index := text.find(focus, cursor)) >= 0:
        starts.append(index)
        cursor = index + 1
    if not starts:
        return EditorPreviewValidation(ok=False, error="强调片段必须与例句中的文字完全一致。")
    if not any(merged.get(k, "").strip() for k in ("meaning", "rule")):
        return EditorPreviewValidation(ok=False, error="请补充一条简短词义或用法提示。")
    return EditorPreviewValidation(
        ok=True,
        starts=tuple(starts),
        text=text,
        translation=translation,
        focus=focus,
    )


def build_sentence_source_items(pending_rows: list[dict], source_rows: list[dict]) -> tuple[SentenceSourceItem, ...]:
    items: list[SentenceSourceItem] = []
    for pending in pending_rows:
        status = "读法、调号待核" if pending["reading_pending"] else "调号待核"
        items.append(
            SentenceSourceItem(
                kind="pending",
                title=pending["surface"] + " · " + status,
                note=pending["reason"],
            )
        )
    for source in source_rows:
        items.append(
            SentenceSourceItem(
                kind="source",
                title=source["title"],
                note=source.get("note") or "",
                url=source.get("url") or "",
            )
        )
    return tuple(items)


def build_lexical_source_credit(source: dict) -> LexicalSourceCredit:
    credit = " · ".join(dict.fromkeys(x for x in (source.get("attribution"), source.get("license")) if x))
    links: list[tuple[str, str, str]] = []
    for key, title in (("attribution_url", "原资料"), ("license_url", "许可说明")):
        url = source.get(key)
        if isinstance(url, str) and url.startswith(("https://", "http://")):
            links.append((title, url, source.get("text", "")))
    return LexicalSourceCredit(credit_text=credit or None, links=tuple(links))


def format_lexical_association_caption(
    word_form: str,
    meaning: str,
    status: str,
    resolved_reading,
) -> str:
    label = word_form + (" · " + meaning if meaning else "")
    if status == "uncertain":
        label += "（关联待核）"
    elif not resolved_reading:
        label += "（具体读法待核）"
    return label


def build_lexical_sources_model(identity: str, example: dict) -> LexicalSourcesModel:
    review, source = example["review"], example["payload"]
    jp = review["japanese"]
    current_text = example["text"]
    translations: list[LexicalTranslationAudit] = []
    for decision in review["translations"]:
        original = source.get("translations", [])[decision["index"]]
        corrected = decision.get("text") if decision.get("text") and decision["text"] != original["text"] else None
        translations.append(
            LexicalTranslationAudit(
                status_heading="原译文 · " + LEXICAL_STATUS_LABELS[decision["status"]],
                original_text=original["text"],
                corrected_text=("修正：" + corrected) if corrected else None,
                reason=decision.get("reason") or None,
                credit=build_lexical_source_credit(original),
            )
        )
    associations = tuple(
        LexicalAssociationAudit(
            caption="关联 · " + LEXICAL_STATUS_LABELS[link["status"]] + " · " + link["reason"],
            reading_pending_note=bool(
                link["status"] in {"confirmed", "corrected"} and not link.get("resolved_reading")
            ),
        )
        for link in review["associations"]
    )
    verify_urls = tuple(
        url for url in review.get("sources", []) if isinstance(url, str) and url.startswith(("https://", "http://"))
    )
    return LexicalSourcesModel(
        review_fragment={
            "kind": "lexical_review",
            "example_id": identity,
            "review": deepcopy(review),
            "original": deepcopy(source),
        },
        notes=review.get("notes") or None,
        jp_status_heading="原始日语 · " + LEXICAL_STATUS_LABELS[jp["status"]],
        original_jp=source["text"],
        jp_reason=jp.get("reason") or None,
        current_jp=current_text if current_text != source["text"] else None,
        reviewed_zh_text=review["chinese_translation"]["text"],
        reviewed_zh_source_jp=current_text,
        order_translation_explicit=example.get("order_translation"),
        zh_reason=review["chinese_translation"].get("reason") or None,
        translations=tuple(translations),
        associations=associations,
        source_credit=build_lexical_source_credit(source),
        ai_generated_note=source.get("content_origin") == "ai_generated",
        verify_urls=verify_urls,
    )


def build_lexical_provenance_model(snapshot: dict, *, shown_review_pair=None) -> LexicalProvenanceModel:
    source = snapshot["original"]
    reviewed = snapshot.get("reviewed_text")
    translations = tuple(
        (
            "原译文" + (" · " + tr["language"] if tr.get("language") else ""),
            tr["text"],
            build_lexical_source_credit(tr),
        )
        for tr in source.get("translations", [])
    )
    zh = snapshot.get("chinese_translation") or None
    verify_urls = tuple(
        url for url in snapshot.get("sources", []) if isinstance(url, str) and url.startswith(("https://", "http://"))
    )
    return LexicalProvenanceModel(
        review_id=snapshot["review_id"],
        fragment={"kind": "lexical_provenance", "snapshot": deepcopy(snapshot)},
        original_jp=source["text"],
        original_credit=build_lexical_source_credit(source),
        reviewed_jp=reviewed if reviewed and reviewed != source["text"] else None,
        translations=translations,
        chinese_translation=zh,
        show_review_rows=bool(zh and reviewed and (reviewed, zh) != shown_review_pair),
        notes=snapshot.get("notes") or None,
        verify_urls=verify_urls,
    )


def build_example_sources_model(
    example: dict,
    *,
    sentence_items: tuple[SentenceSourceItem, ...],
    learning_sources_map: dict[str, dict],
    local_review_ids: set[str],
) -> ExampleSourcesModel:
    snapshots = example.get("lexical_provenance", [])
    snapshot_ids = {snapshot["review_id"] for snapshot in snapshots}
    identities = dict.fromkeys([
        *example.get("source_ids", []),
        *example.get("lexical_review_ids", []),
        *(snapshot["review_id"] for snapshot in snapshots),
    ])
    entries: list[ExampleSourceEntry] = []
    for key in identities:
        if key in example.get("lexical_review_ids", []) or key in snapshot_ids:
            if key in local_review_ids:
                entries.append(ExampleSourceEntry(kind="lexical_button", title="词库例句 · 审校与来源", key=key))
            elif key not in snapshot_ids:
                entries.append(ExampleSourceEntry(kind="lexical_label", title="词库例句来源：" + key, key=key))
            continue
        source = learning_sources_map.get(key, {"title": key})
        entries.append(
            ExampleSourceEntry(
                kind="source",
                title=source.get("title", key),
                key=key,
                url=source.get("url") or "",
            )
        )
    remaining_snapshots = tuple(s for s in snapshots if s["review_id"] not in local_review_ids)
    return ExampleSourcesModel(
        sentence_items=sentence_items,
        entries=tuple(entries),
        provenance_snapshots=remaining_snapshots,
        shown_review_pair=(example["text"], example.get("translation", "")),
        is_local_only=not example.get("source_ids") and not snapshots,
    )
