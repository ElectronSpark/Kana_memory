"""The course line's next step and what a button of its own pages does (design 13).

The course decision returns one of these values and a single function performs
it: one of the line's own pages, the batch introduction, the diagnostic line,
a teaching step or a question. Pure: no Toga, no store, no app object;
store-side values are typed ``object``.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TypeAlias


@dataclass(frozen=True)
class LibraryOff:
    """The page 所属内容库已停用: the head's content library is off, missing or superseded."""

    count: int   # how many course items wait for their library (the head's library_unavailable count)


@dataclass(frozen=True)
class MaterialBlocked:
    """The page 材料待核: the head's material changed and its old questions wait for a check."""

    question_ids: object   # the head's question ids as stored, handed unchanged to the replacement rows


@dataclass(frozen=True)
class Batch:
    """The batch introduction opened or resumed a batch for this head."""


PAUSED_NO_HEAD = "no_head"      # nothing to serve and some kinds are closed
PAUSED_DISABLED = "disabled"    # the head itself is of a closed kind
PAUSED_QUIZ = "batch_quiz"      # the batch quiz's frozen head is of a closed kind
PAUSED_ALL_KINDS = "all_kinds"  # all course question kinds are off in saved preferences
PAUSED_NO_QUESTIONS = "no_questions"  # unfinished courses have no compatible question


@dataclass(frozen=True)
class Paused:
    """The paused page; whether it asks for the device's voice is read when the page is drawn."""

    reason: str   # one of the PAUSED_* values
    text: str     # the explanation of why practice cannot continue


@dataclass(frozen=True)
class Done:
    """The page 课程学习 (本次学习已保存): nothing is left; the round is already marked finished."""


@dataclass(frozen=True)
class Diagnostic:
    """The diagnostic line takes over."""

    episode_id: object


@dataclass(frozen=True)
class Wait:
    """The page 稍后继续 (or 马上开始 when within the exposure guard's length)."""

    due: object = None   # the head's due time: an ISO string or None
    adaptive_intake: bool = False
    difficult_count: int = 0
    intake_mode: str = ""
    active_count: int = 0
    due_first: bool = False
    initial_recall_wait: bool = False
    pending_exchange: bool = False
    exposure_wait: bool = False


@dataclass(frozen=True)
class Prerequisite:
    """The page 先巩固前置知识."""

    content: dict          # the item waiting (its title, id and instruction scope)
    due: object = None     # the head's due time: an ISO string or None
    taught: tuple = ()     # titles of the dependencies already taught, in their order
    readable: tuple = ()   # J6 R2: ((content_id, title), ...) unread read-only prerequisites


@dataclass(frozen=True)
class Teach:
    """A teaching step of ``content``."""

    content: dict


@dataclass(frozen=True)
class Ask:
    """The question of ``current`` (the whole head, as the question page takes it)."""

    current: dict


CourseStep: TypeAlias = (LibraryOff | MaterialBlocked | Batch | Paused | Done | Diagnostic | Wait | Prerequisite
                         | Teach | Ask)


class CourseActionKind(Enum):
    """What a button of the course line's own pages does; CourseAction's docstring names the call of each kind."""

    CHECK_WAIT = "check_wait"
    OPEN_ONE_WORD = "open_one_word"
    NEW_ROUND = "new_round"
    ACKNOWLEDGE_PREREQUISITES = "acknowledge_prerequisites"
    READ_ONLY_LESSON = "read_only_lesson"
    READ_COURSE_REFERENCE = "read_course_reference"
    BROWSE_COURSES = "browse_courses"
    CONTENT_LIBRARIES = "content_libraries"
    LEARNING_SETTINGS = "learning_settings"
    DEVICE_SETTINGS = "device_settings"
    HOME = "home"


@dataclass(frozen=True)
class CourseAction:
    """What one button of the course line's own pages does, with the values of the drawing.

    The outer layer makes the call when the button is pressed; "button" is the pressed control:
    CHECK_WAIT                 check_learning_wait(button)
    OPEN_ONE_WORD              continue_study_path(button, _allow_intake=True)
    NEW_ROUND                  continue_learning(button)            (a press restarts a finished round)
    ACKNOWLEDGE_PREREQUISITES  learning_store.acknowledge_prerequisites(content_id, instruction_scope=instruction_scope);
                               then continue_added_learning()       (no button, no page guard)
    READ_ONLY_LESSON           show_read_only_lesson(content_id)    (J6 R2: unread read-only prerequisite)
    READ_COURSE_REFERENCE      show_course_recovery_reference(content_id)
    BROWSE_COURSES             show_study_path(button)
    CONTENT_LIBRARIES          show_content_libraries(button)
    LEARNING_SETTINGS          show_learning_settings(button)
    DEVICE_SETTINGS            show_settings(button)
    HOME                       leave_learning(button)
    """

    kind: CourseActionKind
    content_id: str | None = None      # ACKNOWLEDGE_PREREQUISITES and read actions: the content id
    instruction_scope: object = None   # ACKNOWLEDGE_PREREQUISITES: its instruction scope (None: none)
