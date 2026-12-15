"""Start a sound once for what is shown, without producing learning evidence.

Two users share one bookkeeping: the answer of a result page (autoplay_answer)
and the prompt of a question that must be heard (autoplay_prompt). Each keeps
its own bounded memory, so an answer and its question's prompt never collide.
"""
from collections import OrderedDict
from .diagnostic_events import record_error


ANSWER_PAGES = frozenset({"feedback", "learning_feedback", "learning_guide", "ai_feedback", "retention_feedback",
                          "diagnostic_feedback", "practice_deck"})
# Question pages whose prompt can be a sound (the page decides when it is).
PROMPT_PAGES = frozenset({"word_question", "ink_question", "learning_question", "tutor_question",
                          "diagnostic_question", "practice_deck"})
MAX_RECENT_ANSWERS = 64
AUDIO_FOCUS_RETRY = "系统暂时不允许播放。请回到本题，点喇叭重试。本题尚未评分。"


def interrupt_listening(app):
    """Invalidate pending starts and late completions even if the same page survives ON_STOP."""
    page = getattr(app, "page", None)
    if (page not in PROMPT_PAGES and page not in ANSWER_PAGES
            and page not in {"records_browse", "learning_feedback_detail"}):
        return
    stop_playback(app)


def stop_playback(app):
    """Invalidate late callbacks before asking the device to stop playing."""
    app._audio_serial = getattr(app, "_audio_serial", 0) + 1
    stop = getattr(getattr(app, "platform", None), "stop", None)
    if callable(stop):
        try:
            stop()
        except Exception as exc:
            # A device failure must not prevent the background draft flush.
            record_error("platform_tts", "cleanup", exc)


def schedule_manual_audio(app, coroutine, *, failed=None, operation="learning_audio"):
    """Wake the Android loop after a native press. A failed wake must not trigger a later play."""
    from . import diagnostic_events
    from .draft_debounce import create_task_awake
    serial, token = app._audio_serial, app._page_token
    try:
        create_task_awake(app.loop, coroutine)
    except Exception as exc:
        diagnostic_events.record_error(operation, "schedule", exc)
        if app._page_token == token and app._audio_serial == serial:
            app._audio_serial += 1
            if failed is not None:
                failed()
            else:
                app.alert("未能开始播放，请重试。")


def autoplay_answer(app, text, key):
    """Queue safe answer text after rendering; callers select the correct text.

    The bounded cache lives only in this app process. Reopening an unfinished
    answer after restart can speak once; repainting or returning from details
    does not speak again. Pending work invalidated before playback is retryable.
    The existing manual speaker remains responsible for reporting voice errors.
    """
    player = getattr(app.platform, "play", None)
    if (getattr(app, "page", None) not in ANSWER_PAGES or not isinstance(text, str) or not text.strip()
            or not callable(player)):
        return False
    spoken = text.strip()
    return _start_once(app, "_answer_autoplay_entries", key, lambda: player(spoken), "answer_autoplay")


def play_deck_listening(app, text, key, finished):
    """Report only a completed stimulus on this deck page. A retry supersedes autoplay."""
    player = getattr(getattr(app, "platform", None), "play", None)
    if not callable(player):
        finished(False)
        return
    token = app._page_token

    async def play():
        # The autoplay scheduler already verifies its own generation before
        # starting. Manual play owns the generation allocated at tap time.
        started = app._audio_serial if key is not None else serial
        if app.page != "practice_deck" or token != app._page_token or app._audio_serial != started:
            return
        try:
            await player(text)
        except Exception as exc:
            if getattr(exc, "app_stopped", False):
                return
            record_error("prompt_autoplay", "play", exc)
            success = False
        else:
            success = True
        if app.page == "practice_deck" and token == app._page_token and app._audio_serial == started:
            finished(success)

    if key is not None:
        if not autoplay_prompt(app, key, play, heard=lambda: False):
            finished(False)
        return
    serial = app._audio_serial = getattr(app, "_audio_serial", 0) + 1
    schedule_manual_audio(app, play(), failed=lambda: finished(False), operation="prompt_autoplay")


def autoplay_prompt(app, key, play, *, heard):
    """Start a must-hear prompt once per showing, through the page's own play path.

    ``play`` is an async callable taking no arguments: the page's manual play
    path in its quiet form, so success records exactly what the button records
    (audio_ok) and failure opens no dialog. ``heard()`` is true once the prompt
    was played successfully; nothing starts then. A repaint of the same question
    does not start it again; an attempt the learner left (page changed before
    it began or while it played) is forgotten, so the next showing plays.
    """
    if (getattr(app, "page", None) not in PROMPT_PAGES or not callable(getattr(app.platform, "play", None))
            or not callable(play) or heard()):
        return False
    return _start_once(app, "_prompt_autoplay_entries", key, play, "prompt_autoplay",
                       wanted=lambda: not heard(), forget_when_left=True)


def _start_once(app, memory, key, play, operation, *, wanted=None, forget_when_left=False):
    page = app.page
    token = app._page_token
    entries = getattr(app, memory, None)
    if not isinstance(entries, OrderedDict):
        entries = OrderedDict()
        setattr(app, memory, entries)
    previous = entries.get(key)
    if previous is not None and (previous["state"] == "played" or
            previous["token"] == token and previous["serial"] == getattr(app, "_audio_serial", 0)):
        entries.move_to_end(key)
        return False
    app._audio_serial = getattr(app, "_audio_serial", 0) + 1
    serial = app._audio_serial
    entry = {"state": "pending", "token": token, "serial": serial}
    entries[key] = entry
    entries.move_to_end(key)
    while len(entries) > MAX_RECENT_ANSWERS:
        entries.popitem(last=False)

    def current():
        return (app.page == page and app._page_token == token and app._audio_serial == serial
                and entries.get(key) is entry and (wanted is None or wanted()))

    def discard_pending():
        if entries.get(key) is entry and entry["state"] == "pending":
            del entries[key]

    async def run():
        if not current():
            discard_pending()
            return
        entry["state"] = "played"
        try:
            await play()
        except Exception as exc:
            # A playback the app itself stopped (navigation, a submit, a new playback: the platform marks it
            # app_stopped) is no error and counts nowhere (J6 R8). A real failure is recorded; an absent
            # voice must never interrupt grading with an unsolicited dialog on each item either.
            # Users can retry with the visible speaker to see the usual error.
            if getattr(exc, "app_stopped", False) is not True:
                record_error(operation, "play", exc)
        if forget_when_left and app.page != page and entries.get(key) is entry:
            # Left while it played: not heard here, so showing it again plays.
            del entries[key]

    def start():
        if not current():
            discard_pending()
            return
        coroutine = run()
        try:
            app.loop.create_task(coroutine)
        except Exception as exc:
            record_error(operation, "schedule", exc)
            coroutine.close()
            discard_pending()

    try:
        call_soon = getattr(app.loop, "call_soon", None)
        if callable(call_soon):
            call_soon(start)
        else:
            start()
    except Exception as exc:
        record_error(operation, "schedule", exc)
        discard_pending()
        return False
    return True
