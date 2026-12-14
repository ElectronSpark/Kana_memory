"""Optional operation continuity among nearby, already queued course reviews."""
from dataclasses import dataclass, field

from fsrs import State

from .study_lines import line_of


SETTING = "course_operation_groups_v1"
GROUP_SIZE = 4
LOOKAHEAD = 4
MAX_DUE_DISTANCE_SECONDS = 15 * 60
MAX_DEFERRALS = GROUP_SIZE - 1


def enabled(store):
    return store.get_setting(SETTING, False) is True


def device_inputs(app):
    from .answer_input import system_japanese_enabled
    return bool(getattr(getattr(app, "platform", None), "tts_ready", False)), system_japanese_enabled(app.store)


def review_position(question_id, priority, draft, resume):
    """The displayed review can acquire a draft or a result while away from the frozen head."""
    if resume is not None and resume.question_id == question_id:
        return priority[0] in (0, 1, 3) and (not draft or isinstance(draft, dict))
    return priority[0] == 3 and not draft


def _operation(question):
    mode = question.get("input_mode", question.get("response"))
    if not isinstance(mode, str):
        return None
    kind = question.get("kind")
    audio = question.get("audio_text")
    has_audio = isinstance(audio, str) and bool(audio.strip())
    hidden = (question.get("prompt_visible") is False
              or any(question.get(key) for key in ("audio_only", "has_hidden_transcript", "requires_audio")))
    if mode == "choice":
        if has_audio:
            return "listen_choice"
        from .learning_questions import LISTENING_KINDS
        return None if hidden or (isinstance(kind, str) and kind in LISTENING_KINDS) else "choice"
    if has_audio or hidden:
        return None
    if mode in {"reorder", "multi_cloze"}:
        return mode
    if mode in {"text", "typing", "free_text"}:
        if kind == "vocab_reading":
            return "word_reading"
        if kind == "vocab_recall":
            from .learning_practice_policy import practice_metadata_view
            meta = practice_metadata_view(question)
            if meta is not None and meta["task_family"] == "kana_reading_recall" and meta["scaffold"] == "retrieval":
                return "word_reading"
        from .question_presentation import response_operation
        return response_operation(question)
    return None


@dataclass(frozen=True)
class Review:
    question_id: str
    content_id: str
    operation: str
    line: str
    due: float


def review(head, *, resume=None, audio_ready=None, system_japanese=None):
    """A mature review or the same review being resumed before final rating."""
    head = head or {}
    priority = head.get("dispatch_priority", ())
    if head.get("type") != "question" or head.get("recent_unit") or len(priority) != 2:
        return None
    question, item = head["question"], head["content"]
    question_id = question["id"]
    returning = resume is not None and resume.question_id == question_id
    if (not review_position(question_id, priority, head.get("draft"), resume)
            or (head.get("result") is not None and not returning)):
        return None
    if item.get("stage") != "done" or head.get("protected_unassessed_ability"):
        return None
    unit = next((unit for unit in item.get("units", ()) if unit and unit.get("ability") == question.get("ability")),
                None)
    if (unit is None or unit.get("suspended")
            or (unit.get("scheduler_state") or {}).get("state") != State.Review.value):
        return None
    operation = _operation(question)
    if operation == "listen_choice" and audio_ready is False:
        return None
    if operation in {"word_reading", "fill_gap", "write_sentence"} and system_japanese is not None:
        from .answer_input import available
        if not available(question, system_japanese=system_japanese):
            return None
    line = line_of(item.get("family"), item.get("domain"))
    if operation and line:
        # Draft and feedback priorities contain no due time. Keep the original
        # review distance for the group boundary, never write it to the queue.
        due = resume.due if returning and priority[0] in (0, 1) else priority[1]
        candidate = Review(question_id, item["id"], operation, line, due)
        if not returning or candidate == resume:
            return candidate
    return None


def _response_bucket(operation, result):
    """Only observable actions on the second question. A wrong answer need not be a mis-tap."""
    if (not isinstance(result, dict) or result.get("initial_diagnostic")
            or result.get("diagnostic_needs_teaching")):
        return None
    outcome, view = result.get("outcome"), result.get("presentation")
    if outcome not in ("correct", "incorrect", "revealed") or not isinstance(view, dict):
        return None
    if operation == "listen_choice" and view.get("audio_used") is not True:
        return None
    if outcome == "revealed":
        return 3
    if (result.get("correct") is not (outcome == "correct") or type(result.get("assisted")) is not bool
            or result.get("revealed")):
        return None
    if operation == "listen_choice" and type(view.get("options_before_audio")) is not bool:
        return None
    if (result["assisted"] or view.get("translation_opened") or
            (operation == "listen_choice" and view["options_before_audio"])):
        return 2
    return 0 if outcome == "correct" else 1


@dataclass
class OperationSample:
    """In-memory counts for this sitting. No text, timings or completed question IDs."""

    pending: tuple[str, bool, str] | None = None
    previous: tuple[bool, str] | None = None
    counts: dict[bool, tuple[int, int, int]] = field(default_factory=dict)
    # (trial, switched) -> unassisted right, unassisted wrong, helped, revealed
    responses: dict[tuple[bool, bool], tuple[int, int, int, int]] = field(default_factory=dict)
    # None means the visible controls did not offer an explanation.
    help_opened: bool | None = None
    instructions: dict[tuple[bool, bool], tuple[int, int]] = field(default_factory=dict)

    def interrupt(self):
        self.pending = self.previous = None
        self.help_opened = None

    def note_instruction(self, question_id, opened):
        if self.pending and self.pending[0] == question_id:
            self.help_opened = self.help_opened is True or opened is True

    def show(self, review, trial):
        if review is None:
            self.interrupt()
            return
        row = review.question_id, trial, review.operation
        if self.pending is not None and self.pending != row:
            self.interrupt()
        self.pending = row

    def complete(self, question_id, *, result=None):
        if not self.pending or self.pending[0] != question_id:
            self.interrupt()
            return
        _, trial, operation = self.pending
        self.pending = None
        help_opened, self.help_opened = self.help_opened, None
        total, pairs, changes = self.counts.get(trial, (0, 0, 0))
        if self.previous is not None and self.previous[0] == trial:
            pairs += 1
            switched = self.previous[1] != operation
            changes += int(switched)
            key = trial, switched
            if help_opened is not None:
                opened, offered = self.instructions.get(key, (0, 0))
                self.instructions[key] = opened + int(help_opened), offered + 1
            bucket = _response_bucket(operation, result)
            if bucket is not None:
                values = list(self.responses.get(key, (0, 0, 0, 0)))
                values[bucket] += 1
                self.responses[key] = tuple(values)
        self.counts[trial] = total + 1, pairs, changes
        self.previous = trial, operation


@dataclass(frozen=True)
class Preference:
    anchor: Review
    operation: str
    used: tuple[str, ...]
    scope: frozenset[str] | None
    resume: Review | None = None
    audio_ready: bool | None = None
    system_japanese: bool | None = None

    def eligible(self, head):
        return review(head, resume=self.resume, audio_ready=self.audio_ready, system_japanese=self.system_japanese)

    def accepts(self, candidate):
        if self.resume is not None:
            return candidate == self.resume
        return candidate.operation == self.operation and candidate.content_id not in self.used

    def comparable(self, candidate):
        scope = self.scope
        return (candidate is not None and candidate.line == self.anchor.line
                and 0 <= candidate.due - self.anchor.due <= MAX_DUE_DISTANCE_SECONDS
                and (scope is None or (candidate.content_id in scope) == (self.anchor.content_id in scope)))


@dataclass
class CourseOperationGroup:
    """One native study round's transient grouping and deferral counts."""

    scope: frozenset[str] | None = None
    operation: str | None = None
    used: tuple[str, ...] = ()
    pending: Review | None = None
    deferred: dict[str, int] = field(default_factory=dict)
    _revision: int = field(default=0, init=False)

    def preview_token(self, store):
        """A pause, a new round with identical order or a different focus can leave SQLite unchanged."""
        from .practice_round import course_order_token
        return course_order_token(store), self._revision, store.read_revision()

    def interrupt(self, *, keep_pending=False):
        self._revision += 1
        self.operation, self.used = None, ()
        if not keep_pending:
            self.pending = None

    def prefer(self, anchor, scope, *, audio_ready=None, system_japanese=None):
        scope = None if scope is None else frozenset(scope)
        if self.scope != scope:
            self.interrupt()
            self.scope = scope
        if anchor is None:
            self.interrupt()
            return None
        if self.pending is not None:
            if self.pending.question_id != anchor.question_id:
                return Preference(anchor, self.pending.operation, (), scope, self.pending,
                                  audio_ready, system_japanese)
            return None
        if (not self.operation or len(self.used) >= GROUP_SIZE
                or self.deferred.get(anchor.question_id, 0) >= MAX_DEFERRALS):
            return None
        if anchor.operation == self.operation and anchor.content_id not in self.used:
            return None
        return Preference(anchor, self.operation, self.used, scope,
                          audio_ready=audio_ready, system_japanese=system_japanese)

    def show(self, candidate, anchor_id):
        self._revision += 1
        if self.pending is None or self.pending.question_id != candidate.question_id:
            if anchor_id != candidate.question_id:
                self.deferred[anchor_id] = self.deferred.get(anchor_id, 0) + 1
        self.pending = candidate

    def complete(self, question_id):
        review = self.pending
        self.pending = None
        if review is None or review.question_id != question_id:
            self.interrupt()
            return
        self._revision += 1
        if review.operation != self.operation or review.content_id in self.used or len(self.used) >= GROUP_SIZE:
            self.operation, self.used = review.operation, ()
        self.used += (review.content_id,)
