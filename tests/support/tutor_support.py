"""Test seam for tutor page & runtime state (design 13, S7.4)."""
from __future__ import annotations

from kanamemory import tutor_runtime as _tutor_rt


def current(app):
    return _tutor_rt.current(app)


def set_current(app, value) -> None:
    _tutor_rt.set_current(app, value)


def answer_input(app):
    return _tutor_rt.answer_input(app)


def set_answer_input(app, value) -> None:
    _tutor_rt.set_answer_input(app, value)


def answer_state(app):
    return _tutor_rt.answer_state(app)


def set_answer_state(app, value) -> None:
    _tutor_rt.set_answer_state(app, value)


def status(app):
    return _tutor_rt.status(app)


def set_status(app, value) -> None:
    _tutor_rt.set_status(app, value)


def chat_input(app):
    return _tutor_rt.chat_input(app)


def chat_status(app):
    return _tutor_rt.chat_status(app)


def history_toggle(app):
    return _tutor_rt.history_toggle(app)


def loading_status(app):
    return _tutor_rt.loading_status(app)


def set_loading_status(app, value) -> None:
    _tutor_rt.set_loading_status(app, value)


def busy(app) -> bool:
    return _tutor_rt.busy(app)


def set_busy(app, value: bool) -> None:
    _tutor_rt.set_busy(app, value)


def request_id(app):
    return _tutor_rt.request_id(app)


def set_request_id(app, value) -> None:
    _tutor_rt.set_request_id(app, value)


def memory_notice(app) -> str:
    return _tutor_rt.memory_notice(app)
