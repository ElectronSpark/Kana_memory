"""Pronunciation kinds: reading rules, told apart or applied.

Pure rules: no Toga, database, platform, network or content loading. Both
kinds exist only for pronunciation lessons with reviewed templates (there is
no legacy builder or guessed distractor). This module owns their snapshot
rule: TTS and optional ruby could reveal written answers. Only a reviewed
listening contrast provides audio. Generic speech never certifies pitch. Pitch and
contour shapes are built and graded by pitch_practice and prosody_cue, and
other answers by the generic local grader.
"""
from __future__ import annotations

from collections.abc import Mapping, MutableMapping

RULE_KIND = "pronunciation_rule"
APPLICATION_KIND = "pronunciation_application"
LISTEN_KIND = "pronunciation_listen"
KINDS = (RULE_KIND, APPLICATION_KIND, LISTEN_KIND)
DOMAIN = "pronunciation"


def finish(result: MutableMapping, raw: Mapping, target: Mapping) -> None:
    """snapshot_finisher: reading-test fields; templates must name text roles."""
    result.update(domain=DOMAIN, tests_reading=True,
                  audio_text="", optional_audio_text="", requires_audio=False)
    if result.get("kind") == LISTEN_KIND:
        if (target.get("domain") != DOMAIN or raw.get("audio_text") != result["answer"]
                or result["answer"] not in result["choices"] or len(result["choices"]) != 2):
            raise ValueError("Invalid sound contrast")
        result.update(audio_text=raw["audio_text"], requires_audio=True, audio_only=True)
    roles = raw.get("text_roles", {})
    if not isinstance(roles, dict) or any(roles.get(field) not in {"ui", "study"}
                                           for field in ("prompt", "answer")):
        raise ValueError("Pronunciation templates require explicit prompt and answer text roles")
    result["text_roles"] = {field: roles[field] for field in ("prompt", "answer")}
    if target.get("question_template_revision"):
        result["question_template_revision"] = target["question_template_revision"]
