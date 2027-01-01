"""Optional form reading. Only the original listening path may score hearing."""
from ..answer_autoplay import autoplay_answer, autoplay_prompt


def cue_reading(card):
    """Speak what is given, never the hidden form or the answer to a reading quiz."""
    card = getattr(card, "card", card)
    if card.script == "audio" or card.source in {"head", "quantity", "read"}:
        return ""
    return getattr(card, "audio_prompt", card.given.kana).strip()


def _current(drill, identity, *, result):
    app = drill.app
    r = drill.state.get("round")
    return (getattr(app, "_verb_drill", None) is drill and r is not None
            and getattr(app, "page", None) == ("verb_result" if result else "verb_question")
            and getattr(app, "platform", None) is not None
            and identity == f"{r['id']}.{r['pos']}"
            and len(r["results"]) == r["pos"] + int(result))


def autoplay_cue(drill, card, identity):
    reading = cue_reading(card)
    if not reading or not _current(drill, identity, result=False):
        return False
    app = drill.app

    async def play():
        await app.platform.play(reading)

    return autoplay_prompt(app, ("forms", identity), play,
                           heard=lambda: not _current(drill, identity, result=False))


def autoplay_solution(drill, reading, identity):
    if not _current(drill, identity, result=True):
        return False
    return autoplay_answer(drill.app, reading, ("forms", identity))
