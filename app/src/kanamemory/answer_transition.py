"""One visible attempt, scoped to the native host. No answer keys or grade inference."""

from .interaction_policy import QUESTIONS, RESULT_ROUTE


def _groups(nodes):
    for node in nodes:
        if node.get("choiceBank"):
            yield node
        else:
            yield from _groups(node.get("children", ()))


def _review(group, pressed, state, reference):
    """Copy visible captions only. No original IDs, actions, hotkeys or answer handlers."""
    rows = []
    for item in group["children"]:
        style, description = "review", ""
        if item.get("id") == pressed:
            style = "review_" + state
            description = "你的选择，" + ("正确，" if state == "correct" else "错误，")
        elif (state == "incorrect" and reference and item["text"] == reference
              and sum(b["text"] == reference for b in group["children"]) == 1):
            style, description = "review_correct", "参考答案，"
        rows.append({**{k: item[k] for k in ("text", "study", "height", "choiceRuby", "size") if k in item},
                     "kind": "button", "style": style, "description": description + item["text"], "enabled": False})
    return {"kind": "grid", "columns": group["columns"], "choiceBank": True, "children": rows}


class AnswerTransition:
    def __init__(self):
        self.reset()

    def reset(self):
        self.pending = self.shown = None
        self.banks = ()
        self.review = None

    def snapshot(self):
        return self.review[1] if self.review else None

    def restore(self, token, review):
        self.reset()
        if review:
            self.review = (token, review)

    def press(self, route, token, control):
        self.pending = None
        if route in QUESTIONS and not control.startswith("@") and self.review is None:
            group = next((g for g in self.banks if any(
                b.get("id") == control and b.get("enabled") for b in g["children"])), None)
            self.pending = (route, token, control, group)

    def project(self, route, token, page, *, restored=False):
        """Return a one-shot signal only after the engine publishes a fresh verdict."""
        signal = None
        self.banks = tuple(_groups(page.dock)) if route in QUESTIONS else ()
        verdict = (token, page.verdict_id, page.verdict) if page.verdict else None
        if restored or (verdict and verdict == self.shown):
            self.pending = None
        self.shown = verdict
        if self.review and self.review[0] != token:
            self.review = None
        if not page.verdict:
            self.review = None
            if self.pending and self.pending[:2] != (route, token):
                self.pending = None
            return None
        if self.pending:
            origin, _, control, group = self.pending
            self.pending = None
            if route == RESULT_ROUTE.get(origin) and page.verdict in {"correct", "incorrect"}:
                signal = page.verdict
                retry = any(b.get("enabled") for g in self.banks for b in g["children"])
                if group and page.review_allowed and not retry:
                    self.review = (token, _review(group, control, signal, page.reference))
        if self.review and self.review[0] == token:
            # In-place quizzes already own a bank. Do not duplicate it.
            if self.banks:
                page.dock = [self.review[1] if node is self.banks[0] else node for node in page.dock]
            else:
                page.dock = [self.review[1], *page.dock]
        return signal
