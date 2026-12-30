"""Non-grading self-checks for isolated review and optional in-drill lessons."""
from .. import ui_components as u
from ..answer_furigana import furigana_cells
from ..furigana_ui import furigana_block
from ..verb_drill.surface import box, footer, note
from ..verb_drill.ui import button
from .lesson_reviews import LessonReviews, example_courses, full_forms, protected_courses
from .runtime import DrillHost

LABELS = {"clipping": "简称截取", "shift": "语境第二义", "compound": "复合词",
          "derivation": "同词巩固 · 五段て形"}


def open_preview(app, checks, *, evidence, back):
    """Use only with selfcheck.load output and explicit session-local confirmations."""
    checks = tuple(checks)
    return _open(app, lambda: tuple(c for c in checks if c.available(evidence)), back)


def lesson_button(screen):
    """Only the application can supply an independent, profile-bound capability."""
    app = screen.app
    access = getattr(app, "_katakana_reviews", None)
    if not isinstance(access, LessonReviews):
        return None

    def visible():
        if getattr(app, "_katakana_reviews", None) is not access:
            return ()
        return access.visible(screen.practice)

    def visit():
        if screen.attached() and app.page == "verb_track":
            if not _open(app, visible, screen.home, screen.practice):
                screen.home()

    if visible():
        control = button("规律讲解与自查 · 不计分", visit)
        u.describe_android(control, "规律讲解与自查，不计分，无需输入")
        return control


def _open(app, visible, back, practice=None):
    choices = visible()
    if not choices:
        return None
    view = _Preview(app, visible, back, practice)
    view.previous = view.host.mount(view)
    view.menu(choices)
    return view


class _Preview:
    def __init__(self, app, visible, back, practice):
        self.app = app
        self.host = DrillHost(app)
        self.visible, self.back, self.practice = visible, back, practice
        self.previous = None
        self.frame = None

    def active(self, frame):
        return (self.host.attached(self) and frame is self.frame
                and self.app.page in ("verb_track", "verb_chapter"))

    def leave(self):
        self._review_observation = None
        self.host.mount(self.previous)
        self.back()

    def menu(self, visible=None):
        self._review_observation = None
        if visible is None:
            visible = self.visible()
        if not visible:
            return self.leave()
        frame = self.frame = object()
        self.on_back = lambda: self.active(frame) and self.leave()
        body = [note("先自己想一想，再看答案。无需输入，不计分。")]
        for check in visible:
            label = LABELS[check.rule]
            action = button(label, lambda c=check: self.active(frame) and self.show(c))
            u.describe_android(action, label + "，打开自查，不计分")
            body.append(action)
        title = "规律讲解与自查" if self.practice else "片假名自查 · 预览"
        self.app.screen("verb_track", title, *body, footer("返回专项" if self.practice else "返回", self.on_back))

    def show(self, check, reveal=False, *, observation=None):
        self._review_observation = None
        if check not in self.visible():
            return self.menu()
        if self.practice:
            self.practice.shown_examples.update(example_courses(check, self.practice))
        frame = self.frame = object()
        self.on_back = lambda: self.active(frame) and self.menu()
        if check.readings:
            segments = [dict(surface=s, reading=r) for s, r in furigana_cells(check.prompt, check.readings)]
            prompt = furigana_block(self.app, segments, size=20)[0]
        else:
            prompt = note(check.prompt, 20, "ink")
        body = [note(LABELS[check.rule] + " · 不计分", role="chip"), prompt]
        if reveal:
            answer = note(check.answer, 20, "ink", bold=True)
            u.describe_android(answer, "参考答案，" + check.answer)
            u.announce_changes(answer, heading=True)
            body.append(box(answer, note(check.why, 17), role="mint"))
            if self.practice and check.explanation:
                body.extend([note("回看规律", 16, "ink", bold=True), note(check.explanation, 17)])
            body.append(footer("返回自查", self.on_back))
        else:
            from .review_signals import observe
            reader = observe(self, check, "separated")
            body.append(footer("看答案和理由", lambda: self.active(frame)
                               and self.show(check, True, observation=reader)))
        self.app.screen("verb_chapter", check.title, *body)
        if self.practice:
            # The prompt alone may already spell the answer out in morae.
            shown = protected_courses(check, self.practice) if reveal else full_forms(
                self.practice, check.title, check.prompt, "".join(r for _, _, r in check.readings))
            self.practice.protect(shown)
        if reveal:
            self._review_observation = observation
