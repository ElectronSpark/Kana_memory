"""Review-level evidence for comparable exercises. No events, grades or dates are written."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta


def visible(question):
    """The learner sees a prompt or hears a recording. Shuffling options is immaterial."""
    heard = question.get("audio_text") if question.get("requires_audio") or question.get("kind") in (
        "vocab_audio_word", "vocab_audio_meaning", "grammar_audio_meaning", "listening_comprehension") else None
    return heard or question.get("prompt"), question.get("answer")


@dataclass(frozen=True)
class Evidence:
    queued: bool = False
    presented: bool = False
    attempts: int = 0
    independent: int = 0
    distance: int = 99

    @property
    def fluent(self):
        return self.independent >= 3


def profile(assessed, state):
    """A queue entry is not evidence of recognition. Count only reliable, unaided hits."""
    result = {}
    for entry in state.get("refresh_recent", ()):
        result[entry[2:4]] = Evidence(queued=True, presented=bool(entry[4:5] and entry[4]))
    current = state.get("refresh_prompt")
    if current:
        result[current] = Evidence(queued=True, presented=state.get("refresh_presented", False))
    for position, row in enumerate(assessed):
        distance = len(assessed) - 1 - position
        q = row["question"]
        if q.get("guided") or row.get("retracted"):
            continue
        key = visible(q)
        prior = result.get(key, Evidence())
        clean = (row.get("outcome") == "correct" and row.get("correct") is True
                 and row.get("rating") in (3, 4) and row.get("assisted") is False
                 and not row.get("reading_uncertain") and not row.get("translation_opened")
                 and (not row.get("audio_used") or q.get("requires_audio")))
        result[key] = Evidence(prior.queued, True, prior.attempts + 1,
                               prior.independent + 1 if clean else 0, distance)
    return result


def ending(question):
    """A narrow, verifiable feature of a polite verb response, never a claim about the user's intent."""
    answer = (str(question.get("answer") or "")).rstrip("。！？?! ")
    return next((s for s in ("ませんでした", "ました", "ません", "ます") if answer.endswith(s)), None)


def missed_ending(question, submitted):
    """Only diagnose an exact same-stem contrast. Never retain the submitted text."""
    if question.get("ability") not in ("application", "use") or not isinstance(submitted, str):
        return None
    expected, actual = ending(question), ending({"answer": submitted})
    if not expected or not actual or expected == actual:
        return None
    # The canonical form may contain kanji even for a kana response.
    # Use only explicitly accepted spellings of the same inflection.
    stem = submitted.rstrip("。！？?! ")[:-len(actual)]
    variants = question.get("accepted_answers")
    forms = variants if isinstance(variants, (list, tuple)) else ()
    for form in (question["answer"], *forms):
        if isinstance(form, str) and form.rstrip("。！？?! ") == stem + expected:
            return expected
    return None


def recent_miss(assessed):
    """One unrepaired contrast, bounded to four formal attempts."""
    cleared = set()
    for row in reversed(assessed[-4:]):
        if row.get("assisted") or row["question"].get("guided"):
            continue
        if row.get("outcome") == "incorrect":
            focus = row.get("missed_ending")
            return focus if focus not in cleared else None
        if row.get("correct") and row.get("rating") in (3, 4):
            cleared.add(ending(row["question"]))
    return None


def recent_scene_rows(rows):
    """Keep three most recent exposures within a study day. Undated evidence stays protected."""
    dated = []
    for row in rows:
        try:
            time = datetime.fromisoformat(row.get("occurred_at_utc") or "")
            if time.tzinfo is None:
                raise ValueError
        except (ValueError, TypeError):
            yield row
        else:
            dated.append((time, row))
    if dated:
        dated.sort(key=lambda pair: pair[0], reverse=True)
        for time, row in dated[:3]:
            if dated[0][0] - time < timedelta(days=1):
                yield row


def neighbor_costs(pool, assessed, state, recent, seen, protected, *, ability, desired, support):
    """Compare only peers of the winning question. Preserve the independent assessment contract."""
    evidence = profile(assessed, state)
    if not evidence:
        return {}, None
    # An error justifies checking its grammatical form, not an arbitrary
    # affirmative/negative swap. Leave irregular-verb and segment drills alone.
    focus = recent_miss(assessed) if ability in ("application", "use") else None
    costs = {}
    for i, c in pool:
        raw = c.get("sentence_source")
        if not raw:
            continue
        key = visible(raw)
        e = evidence.get(key, Evidence())
        costs[i] = (i in protected, i in recent, i in seen, bool(e.queued and e.presented),
                    e.fluent, e.queued, abs(c["stage"] - desired) if support else 0,
                    min(e.independent, 3), -e.distance)
    return costs, focus


def vary(pool, index, chosen, *, assessed, state, ability, recent, seen, protected, desired, support, rank):
    """If a weak or unseen peer exists, keep the same skill, response effort and level of support."""
    costs, focus = neighbor_costs(pool, assessed, state, recent, seen, protected,
                                  ability=ability, desired=desired, support=support)
    if index not in costs:
        return index, chosen
    raw = chosen["sentence_source"]
    current = visible(raw)
    # Never trade a recovery check for a different skill. Close alternatives
    # to a verb miss can still exercise the very same ending in a new scene.
    if support and not focus:
        return index, chosen
    if focus and ending(raw) != focus:
        return index, chosen
    if not any(costs[index][3:6]) and not costs[index][1]:
        return index, chosen
    options = []
    for i, c in pool:
        if (i == index or i not in costs or i in protected or i in recent
                or c["stage"] != chosen["stage"] or c["input_mode"] != chosen["input_mode"]
                or c.get("load_band", 0) > chosen.get("load_band", 0)
                or any(c.get(k) for k in ("stem_gloss", "early_rules", "relaxed", "top_up", "fallback"))):
            continue
        alt = c["sentence_source"]
        if visible(alt)[0] == current[0] or (focus and ending(alt) != focus):
            continue
        if chosen.get("self_contained") and not c.get("self_contained"):
            continue
        if not raw.get("hint") and alt.get("hint") and not c.get("self_contained"):
            continue
        if c["kind"] == "vocab_recall" and chosen["kind"] != c["kind"]:
            continue
        if ability == "listening" and (not alt.get("audio_text") or not alt.get("requires_audio")):
            continue
        if ability == "reading" and alt.get("answer") != raw.get("answer"):
            continue
        if ability == "understanding" and chosen["kind"] == "vocab_meaning" and alt.get("answer") != raw.get("answer"):
            continue
        if chosen.get("family") == "targeted_correction" and c["family"] != chosen["family"]:
            continue
        if chosen.get("family") == "polite_stem_completion" and c["family"] != chosen["family"]:
            continue
        if costs[i] < costs[index]:
            options.append((costs[i], c["family"] != chosen["family"], rank(c, i), i, c))
    if not options:
        return index, chosen
    return min(options)[-2:]
