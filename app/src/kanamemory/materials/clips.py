"""Explicit personal selections. No course scheduling, mastery or network access."""
from dataclasses import asdict, dataclass, replace
from datetime import date, timedelta
from unicodedata import normalize

from ..app_clock import utc_now
from ..material_input import MAX_CHARS, reader_anchor, validate_reader_mark
from ..draft_debounce import is_database_locked
from .model import BUSY_STATUS, ClipCard, ClipContext

SETTING = "material_reader_clips_v1"
LIMIT = 200


def reader_speech(text):
    from ..answer_speech import clean_utterance
    return "" if " · " in text else clean_utterance(text)


def _masker(term):
    """Match whole written units and cover even overlapping occurrences."""
    from ..material_input import reader_units

    if not isinstance(term, str) or not 1 <= len(term) <= 48 or not any(c.isalnum() for c in term):
        return None
    needle = tuple(normalize("NFC", unit) for unit in reader_units(term))
    width = len(needle)

    def mask(text):
        units = reader_units(text)
        keys = tuple(normalize("NFC", unit) for unit in units)
        # Overlapping matches cannot be masked independently. Cover their union.
        covered = set()
        for start in range(len(keys) - width + 1):
            if keys[start:start + width] == needle:
                covered.update(range(start, start + width))
        if not covered:
            return ""
        return "".join(unit if i not in covered else "＿＿" if i - 1 not in covered else ""
                       for i, unit in enumerate(units))
    return mask


def matching_lines(lines, origin, term):
    """Compare literal written occurrences within one open reader. Preserve original glyphs."""
    mask = _masker(term)
    if not mask:
        return ()
    return tuple(ClipContext(line.text, masked, line.speech, index)
                 for index, line in enumerate(lines) if index != origin and (masked := mask(line.text)))


def original_context(card, lines):
    """A word clip contains no copied sentence. Use only its anchored, unedited source."""
    item, pos = card.item, card.source
    if pos is None or not 0 <= pos < len(lines) or not (item.reading or item.gloss):
        return None
    line = lines[pos]
    if line.start != item.offset or len(line.text) > 180 or "＿＿" in line.text:
        return None
    mask = _masker(item.text)
    masked = mask(line.text) if mask else ""
    if not any(c.isalnum() for c in masked):
        return None
    return ClipContext(line.text, masked, line.speech, pos)


def listening_sources(cards, lines):
    """Whole quotes or an anchored word's own sentence, once per written line."""
    seen = set()
    result = []
    for card in cards:
        item = card.item
        if item.reading or item.gloss:
            source = original_context(card, lines)
            if not source:
                continue
            text, speech = source.sentence, source.speech
        else:
            text, speech = item.text, card.speech
        key = normalize("NFC", text)
        if speech and key not in seen:
            seen.add(key)
            result.append((item, text, speech))
    return tuple(result)


def other_contexts(card, lines, cards):
    """Exact written strings only. Never infer sense, mastery or first exposure."""
    from ..material_input import reader_terms

    def signature(text):
        return "".join(c for c in normalize("NFKC", text) if c.isalnum())

    item = card.item
    is_word = bool(item.reading or item.gloss)
    if is_word and card.source is None:
        # The original sentence was never copied into a word clip.
        return ()
    original = lines[card.source].text if is_word else item.text
    terms = (item.text,) if is_word else reader_terms(original)
    terms = sorted(terms, key=len, reverse=True)
    seen = {signature(original)}
    candidates = [(i, line.text) for i, line in enumerate(lines)]
    candidates.extend((c.source, c.item.text) for c in cards if not c.item.reading and not c.item.gloss)
    result = []
    for pos, text in candidates:
        key = signature(text)
        if not key or key in seen:
            continue
        term = next((s for s in terms if s in text and signature(s)), "")
        masked = text.replace(term, "＿＿") if term else ""
        if not signature(masked) or len(text) > 180:
            continue
        seen.add(key)
        result.append(ClipContext(text, masked, reader_speech(text), pos))
        if len(result) == 4:
            break
    return tuple(result)


@dataclass(frozen=True)
class Clip:
    anchor: str
    offset: int
    text: str
    reading: str
    gloss: str
    due: str

    @property
    def key(self):
        return tuple(normalize("NFC", v) for v in (self.text, self.reading, self.gloss))


def validate(value):
    if (not isinstance(value, dict) or set(value) != {"version", "items"}
            or type(value["version"]) is not int or value["version"] != 1
            or not isinstance(value["items"], list) or len(value["items"]) > LIMIT):
        raise ValueError("本地摘录格式无效。")
    seen = set()
    for row in value["items"]:
        if not isinstance(row, dict) or set(row) != set(Clip.__annotations__):
            raise ValueError("本地摘录字段无效。")
        item = Clip(**row)
        validate_reader_mark({"version": 1, "anchor": item.anchor, "offset": item.offset})
        if (not isinstance(item.due, str) or date.fromisoformat(item.due).isoformat() != item.due
                or any(not isinstance(v, str) or len(v) > n or "\x00" in v or v.strip() != v
                       for v, n in [(item.text, MAX_CHARS), (item.reading, 200), (item.gloss, 2000)])
                or not item.text or item.key in seen):
            raise ValueError("摘录内容重复或无效。")
        seen.add(item.key)
    return value


class ClipDeck:
    """One page owns its last reversible change. Refuse to undo over a newer edit."""

    def __init__(self, store):
        self.store = store
        self._undo = None

    def today(self):
        return self.store.study_day(utc_now())

    def items(self):
        value = self.store.get_setting(SETTING, {"version": 1, "items": []})
        return tuple(Clip(**row) for row in validate(value)["items"])

    def cards(self, draft_key, text, lines):
        anchor = reader_anchor(draft_key, text)
        positions = {line.start: i for i, line in enumerate(lines)}
        today = self.today().isoformat()
        return tuple(ClipCard(item, item.due <= today, reader_speech(item.reading or item.text),
                              positions.get(item.offset) if anchor == item.anchor else None)
                     for item in sorted(self.items(), key=lambda c: c.due))

    def _write(self, before, after):
        if len(after) > LIMIT:
            raise ValueError(f"摘录已满 {LIMIT} 条，请先移除不用的内容。")
        value = validate({"version": 1, "items": [asdict(item) for item in after]})
        if self.items() != before:
            raise ValueError("摘录已变化，请重新打开。")
        self.store.set_setting(SETTING, value)
        self._undo = (after, before)

    def add(self, draft_key, text, line, word=None):
        from ..material_input import reader_source
        if reader_source(self.store, draft_key) != text or text[line.start:line.end] != line.text:
            raise ValueError("原文已修改，请返回重新打开。")
        form, reading, gloss = word or (line.text, "", "")
        item = Clip(reader_anchor(draft_key, text), line.start, form.strip(), reading.strip(), gloss.strip(),
                    self.today().isoformat())
        before = self.items()
        if any(c.key == item.key for c in before):
            return False
        self._write(before, (*before, item))
        return True

    def change(self, item, action):
        before = self.items()
        delays = {"tomorrow": 1, "three_days": 3, "week": 7}
        if item not in before or action not in {*delays, "remove"}:
            raise ValueError("摘录已变化，请重新打开。")
        due = None
        if action == "remove":
            after = tuple(c for c in before if c != item)
        else:
            today = self.today()
            if item.due > today.isoformat():
                raise ValueError("这条摘录还没到期，已保留原复习日期。")
            due = (today + timedelta(days=delays[action])).isoformat()
            after = tuple(replace(c, due=due) if c == item else c for c in before)
        self._write(before, after)
        return due

    def undo(self):
        if self._undo is None:
            raise ValueError("没有可撤销的改动。")
        self._write(*self._undo)
        self._undo = None


def with_notice(action):
    def wrapped(*args):
        try:
            return action(*args)
        except Exception as exc:
            if not is_database_locked(exc):
                raise
            raise ValueError(BUSY_STATUS) from exc
    return wrapped

