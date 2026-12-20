"""Own the device dependencies, keeping course and drill persistence disjoint."""
from ..answer_autoplay import schedule_manual_audio
from ..spelling_input import default_mode
from . import session, track


SECTIONS = {"verb": "动词", "adjective": "形容词", "noun": "名词谓语"}
LAST = "forms_section_v1"


def open_drill(app, section=None):
    selected = section or app.store.get_setting(LAST, "verb")
    try:
        if selected in ("adjective", "noun"):
            from ..predicate_drill.ui import PredicateDrill
            drill = PredicateDrill(app, selected, default_mode(app.store))
        else:
            from .ui import Drill
            state = app.store.get_setting(session.KEY, session.empty())
            session.validate(state)
            drill = Drill(app, state, default_mode(app.store))
        if section:
            app.store.set_setting(LAST, selected)
    except ValueError:
        return app.alert("专项记录无效，已保留原记录。")
    app._verb_drill = drill
    app._verb_drill.setup()


def load_setting(app, key, default):
    from ..predicate_drill.progress import validate
    state = app.store.get_setting(key, default)
    validate(key, state)
    return state


def enter_track(branch):
    branch.app._verb_drill = branch
    branch.menu()


def load_track(app):
    progress = app.store.get_setting(track.KEY, track.empty())
    track.validate(progress)
    return progress


def persist(app, state, key=session.KEY):
    app.store.set_setting(key, state)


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
