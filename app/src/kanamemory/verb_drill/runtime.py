"""Own the device dependencies, keeping course and drill persistence disjoint."""
from ..answer_autoplay import schedule_manual_audio
from ..spelling_input import default_mode
from ..app_clock import utc_now
from ..arrangement.model import Orientation
from ..arrangement.services.preferences import ArrangementPreferences
from . import mastery, session, track


SECTIONS = {"verb": "动词", "adjective": "形容词", "noun": "名词谓语",
            "number": "数字", "auxiliary": "助动词", "contraction": "口语缩约",
            "honorific": "敬语", "compound": "复合词音变", "derivation": "派生构词"}
LAST = "forms_section_v1"


def open_drill(app, section=None):
    from .route_ui import show
    drill = controller(app, section)
    if drill:
        app._verb_drill = drill
        drill.setup() if section else show(drill)
    return drill


def controller(app, section=None, *, remember=True):
    selected = section or app.store.get_setting(LAST, "verb")
    try:
        if selected == "derivation":
            from ..derivation_drill.ui import DerivationDrill
            drill = DerivationDrill(app, default_mode(app.store))
        elif selected == "compound":
            from ..compound_drill.ui import CompoundDrill
            drill = CompoundDrill(app, default_mode(app.store))
        elif selected == "honorific":
            from ..honorific_drill.ui import HonorificDrill
            drill = HonorificDrill(app, default_mode(app.store))
        elif selected == "contraction":
            from ..contraction_drill.ui import ContractionDrill
            drill = ContractionDrill(app, default_mode(app.store))
        elif selected == "auxiliary":
            from ..auxiliary_drill.ui import AuxiliaryDrill
            drill = AuxiliaryDrill(app, default_mode(app.store))
        elif selected == "number":
            from ..number_drill.ui import NumberDrill
            drill = NumberDrill(app, default_mode(app.store))
        elif selected in ("adjective", "noun"):
            from ..predicate_drill.ui import PredicateDrill
            drill = PredicateDrill(app, selected, default_mode(app.store))
        else:
            from .ui import Drill
            state = app.store.get_setting(session.KEY, session.empty())
            session.validate(state)
            drill = Drill(app, state, default_mode(app.store))
        if section and remember:
            app.store.set_setting(LAST, selected)
    except ValueError:
        return app.alert("专项记录无效，已保留原记录。")
    return drill


def load_setting(app, key, default, validator=None):
    state = app.store.get_setting(key, default)
    if validator is None:
        from ..predicate_drill.progress import validate
        validate(key, state)
    else:
        validator(state)
    return state


def enter_track(branch):
    branch.app._verb_drill = branch
    branch.menu()


def load_track(app):
    progress = app.store.get_setting(track.KEY, track.empty())
    track.validate(progress)
    return progress


def plan(drill):
    store = drill.app.store
    data = store.get_setting(mastery.KEY, mastery.empty())
    mastery.validate(data)
    return mastery.Plan(data, drill.section, store.study_day(utc_now()).toordinal(),
                        ArrangementPreferences(store).orientation() is Orientation.BREADTH)


def persist(drill, state, key, practice=None):
    store = drill.app.store
    old = drill.state["round"]
    new = (practice or state)["round"]
    if (old and new and old["id"] == new["id"] and len(new["results"]) == len(old["results"])+1
            and new["results"][-1] != "skip"):
        card = drill.index[old["keys"][old["pos"]]]
        profile = plan(drill)
        data = profile.record(card, new)
        store.set_setting(key, state, related={mastery.KEY: data})
        before = profile.evidence(card) or mastery.Evidence()
        after = data["rules"][mastery.skill(card, drill.section)]
        if new["id"] not in getattr(drill, "round_proof", {}):
            drill.round_proof = {new["id"]: {}}
        drill.round_proof[new["id"]][old["pos"]] = after["independent"] > before.independent
    else:
        store.set_setting(key, state)


def route_inventory(drill):
    from .route import inventory
    return inventory(drill.app.store, plan(drill))


def load_course(drill):
    from ..free_drill import course
    data = drill.app.store.get_setting(course.KEY)
    if data is None:
        return course.previous(plan(drill))
    course.validate(data, verify_cards=False)
    return data


def reset_progress(drill):
    """Clear the branch in one commit, retaining preferences and all unrelated settings."""
    from .route import chapters, progress_keys
    store = drill.app.store
    from ..free_drill import course
    changes = {course.KEY: course.empty()} if store.get_setting(course.KEY) is not None else {}
    for section, key, track_key in progress_keys():
        state = store.get_setting(key)
        if state is not None:
            changes[key] = dict(session.empty(), options=state["options"])
        if track_key and store.get_setting(track_key) is not None:
            changes[track_key] = {"current": chapters(section)[0], "lessons": {}}
    store.set_setting(mastery.KEY, mastery.empty(), related=changes)


def recommendations(drill, profile):
    from .route import catalogue
    return catalogue(drill.app.store, profile)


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
            await app.platform.play(getattr(card, "audio_prompt", card.given.kana))
        except Exception:
            if current():
                app.alert("播放失败，可重试或改看文字。本题未计错。")
            return
        if current() and drill.update(heard=True, replays=r["replays"] + 1) and not r["heard"]:
            drill.show()

    schedule_manual_audio(app, play())
