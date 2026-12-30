"""Compatibility API for separately packaged, non-executable teaching data."""
from copy import deepcopy
from .content_pack import load_namespace

_CONTENT = load_namespace('structured_lessons_words', {})
_IDS = _CONTENT.get('_IDS', {})
_DATA = _CONTENT.get('_DATA', '')
LESSONS = _CONTENT.get('LESSONS', {})
# Keep corrections out of the plan captured in main-card feedback, even on older clients.
NOTES_ERRATA = _CONTENT.get('NOTES_ERRATA', {})
_COMPARISONS = _CONTENT.get('_COMPARISONS', {})
