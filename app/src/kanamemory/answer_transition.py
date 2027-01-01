"""One visible attempt, scoped to the native host. No answer keys or grade inference."""

from .interaction_policy import QUESTIONS, RESULT_ROUTE


def _walk(nodes):
    for node in nodes:
        yield node
        yield from _walk(node.get("children", ()))


def _static_verdict(nodes, identity):
    """Retain focus-readable text, without replaying a live region on restore."""
    for item in nodes:
        if item.get("id") == identity and item.get("style", "").startswith("result_"):
            item = {k: v for k, v in item.items() if k != "live"}
        elif item.get("children") and not item.get("choiceBank"):
            item = dict(item, children=list(_static_verdict(item["children"], identity)))
        yield item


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


def _matches_review(group, state):
    # An incorrect review can contain both a selected error and a reference.
    if state not in {"correct", "incorrect"}:
        return False
    wrong = any(row["style"] == "review_incorrect" for row in group["children"])
    return wrong == (state == "incorrect")


class AnswerTransition:
    def __init__(self):
        self.reset()

    def reset(self):
        self.pending = self.shown = None
        self.banks = ()
        self.repeatable = set()
        self.review = None

    def snapshot(self):
        return self.review[1] if self.review else None

    def restore(self, token, review):
        self.reset()
        if review:
            self.review = (token, review)

    def press(self, route, token, control):
        # Replay, backspace and kana keys can refresh the view but cannot
        # publish a grade. Do not replace a pending asynchronous submission.
        if control in self.repeatable:
            return
        self.pending = None
        if route in QUESTIONS and not control.startswith("@") and self.review is None:
            group = next((g for g in self.banks if any(
                b.get("id") == control and b.get("enabled") for b in g["children"])), None)
            if self.shown and self.banks and group is None:
                return  # In-place choice retry belongs to the bank, not its toolbar.
            self.pending = (route, token, control, group)

    def project(self, route, token, page, *, restored=False):
        """Return a one-shot signal only after the engine publishes a fresh verdict."""
        signal = None
        self.banks = ()
        self.repeatable = set()
        if route in QUESTIONS:
            self.banks = tuple(n for n in _walk(page.dock) if n.get("choiceBank"))
            self.repeatable = {n["id"] for nodes in (page.body, page.dock) for n in _walk(nodes)
                               if n.get("repeatable") and "id" in n}
        verdict = (token, page.verdict_id, page.verdict) if page.verdict else None
        if not verdict and route == "learning_feedback" and self.shown and self.shown[0] == token:
            # A local exercise hides the result without remounting the course page.
            # Keep its history private until the verdict is visible again.
            self.pending = None
            return None
        if restored or (verdict and verdict == self.shown):
            self.pending = None
        repeated = self.shown and not self.pending and self.shown[0] == token and self.shown[2] == page.verdict
        if verdict and page.verdict_id and (restored or repeated):
            page.body = list(_static_verdict(page.body, page.verdict_id))
            page.dock = list(_static_verdict(page.dock, page.verdict_id))
        self.shown = verdict
        if self.review and (self.review[0] != token or not page.review_allowed
                            or not _matches_review(self.review[1], page.verdict)):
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
