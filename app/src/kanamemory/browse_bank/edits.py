"""Question bank commands. Only the learner store owns the mutable delta."""
from dataclasses import dataclass

from .. import question_delta as delta
from .service import _active_templates_for_item, _bank_question, QuestionBankLessonUnavailable, QuestionBankQuestionUnavailable


@dataclass(frozen=True)
class Editor:
    title: str
    entry: dict
    original: dict | None
    saved: dict | None

    @property
    def stale(self):
        return self.original is None or bool(self.saved and not delta.matches(self.original, self.saved))

    @property
    def question(self):
        return delta.project(self.original, self.saved) if not self.stale else self.original


class QuestionEdits:
    def __init__(self, bank, learning):
        self.bank = bank
        self.learning = learning
        self.store = learning.store

    def open(self, cid, entry):
        item = self.bank.get_item(cid)
        if item is None:
            raise QuestionBankLessonUnavailable(cid)
        q = _bank_question(item, entry)
        if not delta.eligible(q):
            raise ValueError("这道题已有独立的材料审核流程。")
        return Editor(item.get("title", cid), entry, q, self.store.get_setting(delta.key(q)))

    def page(self, rows):
        """Resolve the visible page in one catalogue read, even for many different lessons."""
        if not rows:
            return []
        wanted = {r["target_id"] for r in rows}
        items = {i["id"]: i for i in self.bank.snapshot_items() if i["id"] in wanted}
        return [self.existing(row, items=items) for row in rows]

    def existing(self, row, *, items=None):
        from ..learning_questions import template_fingerprint
        cid, kind, variant = delta.slot(row)
        item = items.get(cid) if items is not None else self.bank.get_item(cid)
        if item is not None:
            try:
                raw = next(raw for k, v, raw in _active_templates_for_item(item) if (k, v) == (kind, variant))
                entry = {"kind": kind, "variant": variant, "source_sha": template_fingerprint(raw)}
                q = _bank_question(item, entry)
                if delta.eligible(q):
                    return Editor(item.get("title", cid), entry, q, row)
            except (KeyError, ValueError, StopIteration):
                pass
        return Editor(cid, {}, None, row)

    def save(self, editor, values, *, disabled=False):
        """Save the complete form. Omitting a field restores its installed value."""
        if editor.stale:
            raise ValueError("原题已变化，请先核对并移除旧修改。")
        return self._commit(editor, delta.prepare(editor.original, values, disabled))

    def set_disabled(self, editor, disabled=True):
        if editor.stale or type(disabled) is not bool:
            raise ValueError("无法改变这道题的停用状态。")
        row = dict(editor.saved, disabled=disabled) if editor.saved else delta.prepare(editor.original, {}, disabled)
        return self._commit(editor, row if disabled or row and row["changes"] else None)

    def restore(self, editor):
        return self._commit(editor, None)

    def _commit(self, editor, row):
        original = editor.original
        name = delta.key(editor.saved or original)
        if original is not None and not editor.stale:
            current = self.open(original["target_id"], editor.entry)
            if delta.baseline(current.original) != delta.baseline(original):
                raise QuestionBankQuestionUnavailable("原题已变化，请重新打开。")
        return self.learning.save_question_delta(name, editor.saved, row, None if editor.stale else original)
