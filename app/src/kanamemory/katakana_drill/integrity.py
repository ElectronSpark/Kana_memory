"""Pack-independent checks for saved katakana sessions and bounded receipts."""
from collections import Counter
from datetime import date
import re

from ..spelling_input import MODES, TAP
from ..verb_drill import session
from .grading import Grade

HISTORY = 60
DIGEST = re.compile("[0-9a-f]{64}").fullmatch
ROUND = re.compile("[0-9a-f]{16}").fullmatch
POSITIONS = frozenset(map(str, range(60)))
LAST_DAY = date.max.toordinal()


def check_round(r, options):
    if r is None:
        return
    pos, keys, results = r["pos"], r["keys"], r["results"]
    if (r["version"] != session.REVISION or r["options"] != options or not ROUND(r["id"])
            or r["script"] != "katakana" or r["text"] or r["heard"] != bool(r["replays"])
            or any(not DIGEST(key) for key in keys) or len(r["draft"]) > 256
            or len(r["entered"]) > 256 or len(r["entered"].strip()) > 128):
        raise ValueError
    answered = len(results) > pos
    if answered and (results[pos] == "skip" or r["draft"]):
        raise ValueError
    if answered and results[pos] != "unknown":
        if not r["entered"].strip():
            raise ValueError
    elif r["entered"]:
        raise ValueError
    if pos == len(keys) and (r["draft"] or r["heard"] or r["hint"]):
        raise ValueError


def check_history(state):
    r, progress = state["round"], state["progress"]
    if not r and (progress or state["recent"]):
        raise ValueError
    totals = Counter()
    for record in progress.values():
        totals.update({k: record[k] for k in ("attempts", "correct", "independent")})
    if r:
        outcomes = r["results"]
        if (totals["attempts"] < len(outcomes) - outcomes.count("skip")
                or totals["correct"] < outcomes.count("correct")):
            raise ValueError
    if "observations" not in state:  # pre-receipt drafts have no replayable evidence
        return
    rows = state["observations"]
    if not isinstance(rows, list) or len(rows) > min(HISTORY, totals["attempts"]):
        raise ValueError
    current, closed = [], set()
    successes = assisted = 0
    previous, pos = None, -1
    for row in rows:
        if not isinstance(row, list):
            raise ValueError
        token, digest, day, method, outcome, no_text, hint = row
        prefix, _, suffix = token.partition(".")
        if (not ROUND(prefix) or not DIGEST(digest) or suffix not in POSITIONS
                or type(day) is not int or not 1 <= day <= LAST_DAY
                or type(no_text) is not bool or type(hint) is not bool
                or method not in (*MODES, "choice") or no_text and method != "choice"
                or outcome not in ("correct", "wrong", "inference", "unknown")):
            raise ValueError
        if prefix != previous:
            if prefix in closed or current:
                raise ValueError
            closed.add(prefix)
            previous, pos, seen = prefix, -1, set()
        if int(suffix) <= pos or digest in seen:
            raise ValueError
        pos = int(suffix)
        seen.add(digest)
        if prefix == r["id"]:
            if (pos >= len(r["results"]) or digest != r["keys"][pos]
                    or no_text != r["options"]["no_text"]
                    or Grade(outcome, "").outcome != r["results"][pos]):
                raise ValueError
            if pos == r["pos"] and (hint != r["hint"] or method not in ("choice", r["mode"])):
                raise ValueError
            current.append(pos)
        if outcome == "correct":
            successes += 1
            if method in (TAP, "choice") or hint:
                assisted += 1
    if (successes > totals["correct"] or len(rows) - successes > totals["attempts"] - totals["correct"]
            or assisted > totals["correct"] - totals["independent"]
            or r and current != [i for i, result in enumerate(r["results"]) if result != "skip"]):
        raise ValueError
