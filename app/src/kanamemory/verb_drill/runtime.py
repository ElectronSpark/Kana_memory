"""Own the device dependencies, keeping course and drill persistence disjoint."""
from ..answer_autoplay import schedule_manual_audio
from ..spelling_input import default_mode
from . import session


def open_drill(app):
    from .ui import Drill
    state = app.store.get_setting(session.KEY, session.empty())
    session.validate(state)
    app._verb_drill = Drill(app, state, default_mode(app.store))
    app._verb_drill.setup()


def persist(app, state):
    app.store.set_setting(session.KEY, state)


def listen(drill):
    app, view = drill.app, drill.view
    r = drill.state["round"]
    card = drill.index[r["keys"][r["pos"]]]
    app._audio_serial += 1
    serial = app._audio_serial

    def current():
        return (view is drill.view and app.page == "verb_question"
                and app._audio_serial == serial and app._verb_drill is drill)

    async def play():
        if not current():
            return
        try:
            await app.platform.play(card.given.kana)
        except Exception:
            if current():
                app.alert("播放失败，可重试或改看文字。本题未计错。")
            return
        if current() and drill.update(heard=True, replays=r["replays"] + 1) and not r["heard"]:
            drill.show()

    schedule_manual_audio(app, play())
