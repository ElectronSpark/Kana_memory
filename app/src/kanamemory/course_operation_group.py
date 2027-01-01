"""Optional operation continuity among nearby, already queued course reviews."""
from dataclasses import dataclass, field
from time import monotonic_ns

from fsrs import State

from .study_lines import line_of


SETTING = "course_operation_groups_v1"
BASELINE = "course_operation_baseline_v1"
EXPERIENCES = ("操作顺手", "没看懂怎么答", "误触了", "切换费力")
# Includes the first review. The search horizon is independent of this cap.
GROUP_SIZE = 3
LOOKAHEAD = 4
MAX_DUE_DISTANCE_SECONDS = 15 * 60
MAX_DEFERRALS = GROUP_SIZE - 1
OPERATION_LABELS = {
    "choice": "点选", "listen_choice": "听后点选", "reorder": "排词块", "multi_cloze": "多空",
    "word_reading": "写读音", "fill_gap": "补一处", "write_sentence": "写整句",
}


def enabled(store):
    return store.get_setting(SETTING, False) is True


def operation_totals(sample, *, grouped):
    """Aggregate completed pairs only. Never persist individual questions or timestamps."""
    if not sample or grouped not in sample.counts:
        return None
    total, pairs, changes = sample.counts[grouped]
    if not pairs:
        return None

    def combine(values, size):
        same, changed = (values.get((grouped, switched), (0,) * size) for switched in (False, True))
        return [a + b for a, b in zip(same, changed)]

    return {**({"waits": list(sample.wait_summary())} if grouped else {}),
            "counts": [total, pairs, changes], "instructions": combine(sample.instructions, 2),
            "checks": combine(sample.input_checks, 2), "responses": combine(sample.responses, 4),
            "experiences": [sum(sample.experiences.get((grouped, switched, tag), 0) for switched in (False, True))
                            for tag in EXPERIENCES]}


def validate_baseline(value):
    if value is None:
        return
    if isinstance(value, dict) and "trial" in value:
        trial = value["trial"]
        if not isinstance(trial, dict) or "waits" not in trial:
            raise ValueError("分组试用记录格式不正确。")
        waits = trial["waits"]
        if (not isinstance(waits, list) or len(waits) != 3
                or any(type(n) is not int or not 0 <= n <= 2**53 - 1 for n in waits)
                or (not waits[0] and waits[1])):
            raise ValueError("分组等待记录格式不正确。")
        _validate_totals({k: v for k, v in trial.items() if k != "waits"})
        value = {k: v for k, v in value.items() if k != "trial"}
    _validate_totals(value)


def _validate_totals(value):
    if isinstance(value, dict):
        from .practice_round import EXIT_REASONS

        if "exit_reason" in value and value["exit_reason"] not in EXIT_REASONS:
            raise ValueError("离开原因无效。")
        if "timing" in value:
            timing = value["timing"]
            counts = value.get("counts")
            if (not isinstance(timing, list) or len(timing) != 4
                    or any(type(n) is not int or not 0 <= n <= 2**53 - 1 for n in timing)
                    or not isinstance(counts, list) or not counts or type(counts[0]) is not int
                    or not 0 < timing[0] <= counts[0]):
                raise ValueError("操作对照用时格式不正确。")
        value = {key: item for key, item in value.items() if key not in ("timing", "exit_reason")}
    lengths = {"counts": 3, "instructions": 2, "checks": 2, "responses": 4, "experiences": 4}
    if (not isinstance(value, dict) or value.keys() != lengths.keys()
            or any(not isinstance(value[k], list) or len(value[k]) != n
                   or any(type(x) is not int or not 0 <= x <= 1_000_000 for x in value[k])
                   for k, n in lengths.items())):
        raise ValueError("操作对照记录格式不正确。")
    total, pairs, changes = value["counts"]
    if (not 0 < pairs < total or changes > pairs
            or any(not a <= b <= pairs for a, b in (value["instructions"], value["checks"]))
            or sum(value["responses"]) > pairs or sum(value["experiences"]) > pairs
            or value["experiences"][-1] > changes):
        raise ValueError("操作对照记录的题数不一致。")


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
    """Session aggregates only. Keep a displaced head only until shown or interrupted."""

    pending: tuple[str, bool, str] | None = None
    previous: tuple[bool, str] | None = None
    counts: dict[bool, tuple[int, int, int]] = field(default_factory=dict)
    # (trial, switched) -> unassisted right, unassisted wrong, helped, revealed
    responses: dict[tuple[bool, bool], tuple[int, int, int, int]] = field(default_factory=dict)
    # None means the visible controls did not offer an explanation.
    help_opened: bool | None = None
    instructions: dict[tuple[bool, bool], tuple[int, int]] = field(default_factory=dict)
    # None until a typed submission is attempted. A refusal is not a graded error.
    input_returned: bool | None = None
    input_checks: dict[tuple[bool, bool], tuple[int, int]] = field(default_factory=dict)
    experience: str | None = None
    experiences: dict[tuple[bool, bool, str], int] = field(default_factory=dict)
    difficulties: dict[tuple[bool, str, str, str], int] = field(default_factory=dict)
    # Group by mode, sentence change, option count and comparable text lengths.
    recognition: dict[tuple[bool, bool, int, int, int], tuple[int, int, int]] = field(default_factory=dict)
    reading_size: tuple[int, int, int] | None = None
    clock_started: bool = False
    clock: tuple[int, int, int, bool] | None = None
    elapsed: tuple[bool, int] | None = None
    waiting_head: tuple[str, int] | None = None
    waits: int = 0
    longest_wait_ms: int = 0
    incomplete_waits: int = 0
    # Completed uninterrupted observations: sample count, preparation, response, audio.
    timing: dict[bool, tuple[int, int, int, int]] = field(default_factory=dict)
    preparing_ns: int | None = None
    shown_ns: int | None = None
    audio_ns: int | None = None
    played_ns: int = 0
    submitted_timing: tuple[int, int, int] | None = None
    timing_context: tuple[int, int] | None = None

    def _end_wait(self, shown=None):
        if self.waiting_head is None:
            return
        head, start = self.waiting_head
        self.waiting_head = None
        if shown != head:
            self.incomplete_waits += 1
            return
        duration = (monotonic_ns() - start) // 1_000_000
        self.waits += 1
        self.longest_wait_ms = max(self.longest_wait_ms, duration)

    def wait_summary(self):
        return self.waits, self.longest_wait_ms, self.incomplete_waits + int(self.waiting_head is not None)

    def begin_reading(self, question, page, serial, now_ns):
        if not self.pending or self.pending[0] != question.get("id") or self.pending[2] != "choice":
            return
        self.clock = self.elapsed = self.reading_size = None
        if self.clock_started:
            return  # Redrawing the same question cannot restart a clean observation.
        self.clock_started = True
        meta = question.get("practice")
        if (type(page) is not int or type(serial) is not int
                or question.get("kind") != "grammar_meaning" or question.get("ability") != "understanding"
                or question.get("input_mode") != "choice" or _operation(question) != "choice"
                or any(question.get(k) for k in ("guided", "ai_generated", "personal_rubric", "requires_audio"))
                or not isinstance(meta, dict) or meta.get("reviewed") is not True
                or meta.get("schema_version") != 1 or meta.get("scaffold") != "recognition"
                or meta.get("task_family") not in ("grammar_in_context", "low_vocab_grammar_meaning",
                                                   "grammar_meaning_choice")):
            return
        from .question_kinds.grammar_audio_meaning import tests_expression_reading
        prompt, choices = question.get("prompt"), question.get("choices")
        if (tests_expression_reading(question) or not isinstance(prompt, str) or not prompt.strip()
                or not isinstance(choices, (list, tuple)) or len(choices) < 2
                or not all(isinstance(s, str) and s.strip() for s in choices)):
            return
        # Count the displayed text, never store the sentence or the answers.
        prompt_chars = len("".join(prompt.split()))
        option_chars = sum(len("".join(s.split())) for s in choices)
        self.reading_size = len(choices), (prompt_chars - 1) // 10, (option_chars - 1) // 20
        self.clock = page, serial, now_ns, question.get("selection_reason") == "later_day_grammar"

    def stop_reading(self, question_id, page, serial, now_ns):
        clock, self.clock = self.clock, None
        self.elapsed = None
        if (clock and self.pending and self.pending[0] == question_id
                and clock[:2] == (page, serial) and now_ns > clock[2]):
            self.elapsed = clock[3], (now_ns - clock[2]) // 1_000_000

    def _clear_reading(self):
        self.clock_started = False
        self.clock = self.elapsed = self.reading_size = None

    def interrupt(self):
        self._end_wait()
        self._clear_reading()
        self.pending = self.previous = None
        self.help_opened = None
        self.input_returned = None
        self.experience = None
        self._clear_timing()

    def _clear_timing(self):
        self.preparing_ns = self.shown_ns = self.audio_ns = self.submitted_timing = None
        self.played_ns = 0
        self.timing_context = None

    def ready(self, question_id, *, now_ns, context):
        """The question page has been mounted. A redraw is not a new observation."""
        if self.pending and self.pending[0] == question_id and self.preparing_ns is not None:
            if self.shown_ns is None and all(type(n) is int for n in context):
                self.shown_ns = now_ns
                self.timing_context = context
            else:
                self._clear_timing()

    def start_audio(self, question_id, *, now_ns, context):
        if self.pending and self.pending[0] == question_id and self.shown_ns is not None:
            page, serial = self.timing_context
            if self.audio_ns is not None or context != (page, serial + 1):
                self._clear_timing()
            else:
                self.audio_ns = now_ns
                self.timing_context = context

    def finish_audio(self, question_id, *, now_ns, completed):
        if self.pending and self.pending[0] == question_id and self.audio_ns is not None:
            if completed:
                self.played_ns += now_ns - self.audio_ns
                self.audio_ns = None
            else:
                self._clear_timing()

    def submitted(self, question_id, *, now_ns, context):
        if not self.pending or self.pending[0] != question_id:
            return
        if (self.shown_ns is not None and self.audio_ns is None and self.submitted_timing is None
                and self.timing_context == context):
            finished = now_ns - self.shown_ns
            if finished >= self.played_ns:
                self.submitted_timing = tuple(value // 1_000_000 for value in (
                    self.shown_ns - self.preparing_ns, finished - self.played_ns, self.played_ns))
        else:
            self._clear_timing()

    def experience_options(self, question_id):
        if (not self.pending or self.pending[0] != question_id or not self.previous
                or self.previous[0] != self.pending[1]):
            return ()
        return EXPERIENCES[:-1] if self.previous[1] == self.pending[2] else EXPERIENCES

    def note_experience(self, question_id, value):
        options = self.experience_options(question_id)
        if not options or (value is not None and value not in options):
            return False
        self.experience = value
        return True

    def note_input_check(self, question_id, *, returned):
        if (self.pending and self.pending[0] == question_id
                and self.pending[2] in {"word_reading", "fill_gap", "write_sentence"}):
            self.input_returned = self.input_returned is True or returned is True

    def note_instruction(self, question_id, opened):
        if self.pending and self.pending[0] == question_id:
            self.help_opened = self.help_opened is True or opened is True

    def show(self, review, trial, *, anchor_id=None):
        if review is None:
            self.interrupt()
            return
        row = review.question_id, trial, review.operation
        if self.pending is not None and self.pending != row:
            self.interrupt()
        # Measure one continuous displacement from its first substitution.
        # Neither previews nor redraws restart the clock. A different queue
        # head is no longer evidence of a delay caused by grouping.
        if not trial or not anchor_id:
            self._end_wait()
        elif anchor_id == review.question_id:
            self._end_wait(anchor_id)
        elif not self.waiting_head or self.waiting_head[0] != anchor_id:
            self._end_wait()
            self.waiting_head = anchor_id, monotonic_ns()
        if self.pending is None:
            self.preparing_ns = monotonic_ns()
        self.pending = row

    def reading_observation(self, question_id, result):
        """An unsaved, uninterrupted reading attempt. Cleared when this result closes."""
        if (not self.pending or self.pending[0] != question_id or not self.elapsed
                or self.help_opened or self.experience not in (None, "操作顺手")):
            return None
        outcome = _response_bucket(self.pending[2], result)
        if outcome not in (0, 1) or result["presentation"].get("audio_used"):
            return None
        changed, ms = self.elapsed
        return changed, ms, outcome == 0

    def complete(self, question_id, *, result=None, rating=None):
        if not self.pending or self.pending[0] != question_id:
            self.interrupt()
            return
        _, trial, operation = self.pending
        if self.submitted_timing is not None and _response_bucket(operation, result) is not None:
            count, prep, answer, audio = self.timing.get(trial, (0, 0, 0, 0))
            p, a, s = self.submitted_timing
            self.timing[trial] = count + 1, prep + p, answer + a, audio + s
        self._clear_timing()
        reading = self.reading_observation(question_id, result)
        if reading and self.reading_size and type(rating) is int and rating in (1, 2, 3, 4):
            changed, ms, correct = reading
            if correct == (rating != 1):
                key = trial, changed, *self.reading_size
                right, attempts, duration = self.recognition.get(key, (0, 0, 0))
                self.recognition[key] = right + int(correct), attempts + 1, duration + (ms if correct else 0)
        self._clear_reading()
        self.pending = None
        experience, self.experience = self.experience, None
        help_opened, self.help_opened = self.help_opened, None
        input_returned, self.input_returned = self.input_returned, None
        total, pairs, changes = self.counts.get(trial, (0, 0, 0))
        if self.previous is not None and self.previous[0] == trial:
            pairs += 1
            switched = self.previous[1] != operation
            changes += int(switched)
            key = trial, switched
            if experience:
                tag = trial, switched, experience
                self.experiences[tag] = self.experiences.get(tag, 0) + 1
                if (experience != "操作顺手" and operation in OPERATION_LABELS
                        and self.previous[1] in OPERATION_LABELS):
                    pair = trial, self.previous[1], operation, experience
                    self.difficulties[pair] = self.difficulties.get(pair, 0) + 1
            if help_opened is not None:
                opened, offered = self.instructions.get(key, (0, 0))
                self.instructions[key] = opened + int(help_opened), offered + 1
            if input_returned is not None:
                returned, attempted = self.input_checks.get(key, (0, 0))
                self.input_checks[key] = returned + int(input_returned), attempted + 1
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
