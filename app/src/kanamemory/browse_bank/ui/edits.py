"""Forms shared by native Android and desktop. No learner-store access."""
import kanamemory.ui_components as u
from ...question_delta import FIELDS, fields
from .pages import _pagination_rows


def changes(rows, total, offset, limit, category, on_filter, on_move, on_open, on_export):
    children = [u.row(*(u.button(label, lambda _w, i=i: on_filter(i), selected=category == i,
                                flex=1, compact=True) for i, label in enumerate(("全部", "已修改", "已停用"))))]
    if not total:
        children.append(u.label("这里还没有题目。打开题目详情，点「修改本题」即可修改或停用。", color=u.MUTED))
    for editor, status, kind in rows:
        q = editor.question or {}
        summary = (q.get("prompt") or q.get("audio_text") or "原题已移除").replace("\n", " ")[:52]
        title = f"{editor.title} · {kind} · {status}\n{summary}"
        children.append(u.button(title, lambda _w, saved=editor.saved: on_open(saved),
                                 multiline=True, start_aligned=True))
    if total > limit:
        children.extend(_pagination_rows(range_text=f"{offset + 1}–{offset + len(rows)} / {total}",
                        has_previous=offset > 0, has_next=offset + limit < total,
                        previous_offset=offset-limit, next_offset=offset+limit, on_move=on_move))
    if on_export:
        children.extend([u.label("只导出全部题目修改及停用状态，不含学习记录。", size=13, color=u.MUTED),
                         u.button("导出全部增量 · JSON", lambda _w: on_export())])
    return children


def editor_form(editor, on_save, on_restore):
    saved = editor.saved
    children = [u.label(editor.title, size=19, bold=True, text_role="study")]
    if editor.stale:
        children.append(u.label("原题已更新或移除。旧修改没有应用，可先导出留存。"))
        if saved["disabled"]:
            children.append(u.label("原设置为停用。"))
        for k, v in saved["changes"].items():
            children.append(u.label(FIELDS[k] + " · " + (" / ".join(v) if isinstance(v, list) else v)))
        children.append(u.button("移除旧修改", lambda _w: on_restore()))
        return children
    q = editor.question
    disabled = u.toga.Switch("停用本题", value=bool(saved and saved["disabled"]))
    children.extend([u.label("仅影响本机课程练习。已作答的题和草稿保留原样。", size=13, color=u.MUTED),
                     disabled])
    editable = fields(q)
    if "prompt" not in editable:
        children.append(u.label(q.get("audio_text") or q["prompt"], text_role="study"))
    if "answer" not in editable:
        children.append(u.label("结构化题目保留原题面和判分规则。", size=13, color=u.MUTED))
    controls = {}
    for name in editable:
        label = FIELDS[name]
        raw = q.get(name, "")
        if name == "accepted_answers":
            raw = [v for v in raw if v != q["answer"]]
        if isinstance(raw, list):
            label += " · 每行一项"
            raw = "\n".join(raw)
        children.append(u.label(label, size=14, bold=True))
        if saved and name in saved["changes"]:
            base = editor.original[name]
            children.append(u.label("原题 · " + (" / ".join(base) if isinstance(base, list) else base),
                                    size=13, color=u.MUTED))
        control = u.toga.MultilineTextInput(value=raw, placeholder=FIELDS[name],
                    style=u.Pack(height=110 if name in ("choices", "feedback") else 72, margin_bottom=6))
        controls[name] = (control, raw)
        children.append(control)

    def save(_widget):
        values = {}
        for name, (control, initial) in controls.items():
            text = (control.value or "").replace("\r\n", "\n")
            if text == initial:
                if name in (saved or {}).get("changes", {}):
                    values[name] = ([v for v in q[name] if v != q["answer"]]
                                    if name == "accepted_answers" else q[name])
                continue
            values[name] = ([s.strip() for s in text.splitlines() if s.strip()]
                            if name in ("choices", "accepted_answers") else text.strip())
        if "answer" in values and "accepted_answers" in controls and "accepted_answers" not in values:
            values["accepted_answers"] = [v for v in q["accepted_answers"] if v != q["answer"]]
        on_save(values, bool(disabled.value))

    children.append(u.button("保存修改", save, primary=True))
    if saved:
        children.append(u.button("恢复原题并启用", lambda _w: on_restore(), compact=True))
    return children


def restore_dialog():
    return u.toga.ConfirmDialog("移除本题修改？", "本地修改和停用状态将一并移除。")
