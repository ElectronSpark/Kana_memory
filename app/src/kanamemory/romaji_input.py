"""Offline romaji composition; no dictionary or expected-answer lookup.

Display readings and conventional keyboard spellings have different ti/tu/etc
conventions. The caller exposes that choice instead of guessing from a word's
correct spelling. Particle spelling and homophones remain the learner's choice.
"""
import unicodedata

from .answer_input import ROMAJI_RUN, has_latin, katakana

_ROWS = (
    ("a i u e o", "あいうえお"), ("ka ki ku ke ko", "かきくけこ"),
    ("sa shi su se so", "さしすせそ"), ("ta chi tsu te to", "たちつてと"),
    ("na ni nu ne no", "なにぬねの"), ("ha hi fu he ho", "はひふへほ"),
    ("ma mi mu me mo", "まみむめも"), ("ra ri ru re ro", "らりるれろ"),
    ("ya yu yo", "やゆよ"), ("wa wo", "わを"),
    ("ga gi gu ge go", "がぎぐげご"), ("za ji zu ze zo", "ざじずぜぞ"),
    ("da dji dzu de do", "だぢづでど"), ("ba bi bu be bo", "ばびぶべぼ"),
    ("pa pi pu pe po", "ぱぴぷぺぽ"),
)
_COMMON = {key: char for keys, chars in _ROWS for key, char in zip(keys.split(), chars)}
for _stem, _head in (("ky", "き"), ("sh", "し"), ("ch", "ち"), ("ny", "に"),
                     ("hy", "ひ"), ("my", "み"), ("ry", "り"), ("gy", "ぎ"),
                     ("j", "じ"), ("dj", "ぢ"), ("by", "び"), ("py", "ぴ")):
    for _vowel, _small in zip("auo", "ゃゅょ"):
        _COMMON[_stem + _vowel] = _head + _small
for _prefix in ("x", "l"):
    _COMMON.update({_prefix + key: value for key, value in {
        "a": "ぁ", "i": "ぃ", "u": "ぅ", "e": "ぇ", "o": "ぉ",
        "ya": "ゃ", "yu": "ゅ", "yo": "ょ", "wa": "ゎ", "ka": "ゕ", "ke": "ゖ",
        "tsu": "っ", "tu": "っ"}.items()})
_COMMON.update({"vu": "ゔ", "ye": "いぇ", "wi": "うぃ", "we": "うぇ", "who": "うぉ",
    "wha": "うぁ", "whi": "うぃ", "whe": "うぇ", "whu": "う",
    "kwa": "くぁ", "kwi": "くぃ", "kwe": "くぇ", "kwo": "くぉ",
    "gwa": "ぐぁ", "gwi": "ぐぃ", "gwe": "ぐぇ", "gwo": "ぐぉ",
    "tsa": "つぁ", "tsi": "つぃ", "tse": "つぇ", "tso": "つぉ",
    "she": "しぇ", "je": "じぇ", "che": "ちぇ", "thi": "てぃ", "dhi": "でぃ",
    "twu": "とぅ", "dwu": "どぅ", "swi": "すぃ", "zwi": "ずぃ",
    "fa": "ふぁ", "fi": "ふぃ", "fe": "ふぇ", "fo": "ふぉ",
    "va": "ゔぁ", "vi": "ゔぃ", "ve": "ゔぇ", "vo": "ゔぉ"})
for _stem, _head in (("f", "ふ"), ("v", "ゔ")):
    for _vowel, _small in zip("auo", "ゃゅょ"):
        _COMMON[_stem + "y" + _vowel] = _head + _small
for _stem, _head in (("ky", "き"), ("gy", "ぎ"), ("ny", "に"), ("hy", "ひ"),
                     ("my", "み"), ("ry", "り"), ("by", "び"), ("py", "ぴ")):
    _COMMON[_stem + "e"] = _head + "ぇ"
for _stem, _head in (("sy", "し"), ("cy", "ち"), ("jy", "じ"), ("zy", "じ")):
    for _vowel, _small in zip("auo", "ゃゅょ"):
        _COMMON[_stem + _vowel] = _head + _small

_READING = {**_COMMON, "ti": "てぃ", "di": "でぃ", "tu": "とぅ", "du": "どぅ",
            "si": "すぃ", "zi": "ずぃ", "wo": "うぉ"}
_KEYBOARD = {**_COMMON, "ti": "ち", "di": "ぢ", "tu": "つ", "du": "づ", "si": "し", "zi": "じ", "hu": "ふ"}
for _vowel, _small in zip("auo", "ゃゅょ"):
    _READING["ty" + _vowel] = "てぃ" + _small
    _READING["dy" + _vowel] = "でぃ" + _small
    _KEYBOARD["ty" + _vowel] = "ち" + _small
    _KEYBOARD["dy" + _vowel] = "ぢ" + _small


def _proper_prefixes(table):
    prefixes = set()
    for key in (*table, "tch"):
        for size in range(1, len(key)):
            prefixes.add(key[:size])
    return frozenset(prefixes)


_PREFIXES = {"keyboard": _proper_prefixes(_KEYBOARD), "reading": _proper_prefixes(_READING)}
_GEMINATES = "bcdfghjkpqrstvwxyz"


def is_valid_romaji_prefix(pending, *, convention="keyboard"):
    """Whether ``pending`` can still become valid kana by typing more Latin letters."""
    if convention not in _PREFIXES:
        raise ValueError("Unknown romaji input convention")
    if not isinstance(pending, str) or not pending:
        return False
    return pending in _PREFIXES[convention]


def romaji_pending_status(pending, *, convention="keyboard"):
    """Classify unconverted romaji tail: 'empty', 'incomplete' (valid prefix), or 'invalid'."""
    if not isinstance(pending, str) or not pending:
        return "empty"
    return "incomplete" if is_valid_romaji_prefix(pending, convention=convention) else "invalid"


def _resume_after_typo(text, start, table):
    """Find the next complete syllable, including its nasal or geminate lead."""
    for index in range(start, len(text)):
        if text.startswith(("nn", "n'"), index):
            return index
        if not any(text[index:index + size] in table for size in (1, 2, 3, 4)):
            continue
        if index > start:
            lead, consonant = text[index - 1], text[index]
            if (lead == "n" and consonant not in "aiueoy"
                    or lead == consonant and lead in _GEMINATES
                    or text.startswith("tch", index - 1)):
                return index - 1
        return index
    return len(text)


def convert_romaji(source, *, script="hiragana", convention="keyboard", final=False, _recover=False):
    if not isinstance(source, str) or len(source) > 10000:
        raise ValueError("罗马音不能超过10000字。")
    if script not in {"hiragana", "katakana"} or convention not in {"keyboard", "reading"}:
        raise ValueError("Unknown romaji input convention")
    text = unicodedata.normalize("NFKC", source).lower().replace("’", "'")
    for marked, plain in zip("āīūēō", "aiueo"):
        text = text.replace(marked, plain + "-")
    table = _KEYBOARD if convention == "keyboard" else _READING
    output, index = [], 0
    while index < len(text):
        rest, char = text[index:], text[index]
        if char.isspace():
            index += 1
            continue
        if char in "-.,!?":
            output.append(dict(zip("-.,!?", "ー。、！？"))[char]); index += 1
            continue
        if "ぁ" <= char <= "ゖ" or "ァ" <= char <= "ヺ" or char in "ー、。！？":
            output.append(chr(ord(char) - 0x60) if "ァ" <= char <= "ヶ" else char)
            index += 1
            continue
        if char == "n":
            if rest.startswith("n'"):
                output.append("ん"); index += 2; continue
            if rest == "n":
                if not final: break
                output.append("ん"); index += 1; continue
            if rest.startswith("nn"):
                output.append("ん")
                index += 1 if len(rest) > 2 and rest[2] in "aiueoy" else 2
                continue
            if rest[1] not in "aiueoy":
                output.append("ん"); index += 1; continue
        if (len(rest) > 1 and char == rest[1] and char in _GEMINATES
                and (not _recover or char in _PREFIXES[convention])
                or rest.startswith("tch")):
            output.append("っ"); index += 1; continue
        matched = next((rest[:size] for size in (4, 3, 2, 1) if rest[:size] in table), None)
        if matched is None:
            if _recover and rest not in _PREFIXES[convention]:
                # Keep a typo visible as one run. Resume at the next complete
                # syllable, without manufacturing っ from repeated bad keys.
                start = index
                index = _resume_after_typo(text, start + 1, table)
                output.append(text[start:index])
                continue
            break
        output.append(table[matched]); index += len(matched)
    kana = "".join(output)
    return {"text": katakana(kana) if script == "katakana" else kana,
            "pending": text[index:], "complete": index == len(text)}


def _compose_prefix(source, script, *, preview_n=False):
    """Render only Latin runs before the caret. A final n can still start na/nya."""
    if not has_latin(source) or len(source) > 10000:
        return source

    def convert(match):
        raw = match[0]
        if not has_latin(raw):
            return raw
        result = convert_romaji(raw, script=script, final=match.end() < len(source), _recover=True)
        tail = result["pending"]
        if preview_n and tail == "n":
            # The active spelling stays editable, so a following vowel can
            # still change ん to な, に, etc. without resubmitting the word.
            return result["text"] + ("ン" if script == "katakana" else "ん")
        # Preserve the spelling and case of an unfinished or invalid suffix.
        if tail and unicodedata.normalize("NFKC", raw[-len(tail):]).lower() == tail:
            tail = raw[-len(tail):]
        return result["text"] + tail

    return ROMAJI_RUN.sub(convert, source)


class InlineKana:
    """Keep the uncommitted spelling only while typing at the same insertion point.

    For example, nn displays ん but an immediately following i must make んに.
    A deletion instead edits visible characters, never the former spelling.
    """

    def __init__(self, source, script):
        self.source = source
        self.text = _compose_prefix(source, script)
        self.caret = len(self.text)

    def accept(self, text, caret):
        """Commit exactly what remains after erasing, moving or changing scripts."""
        self.text = self.source = text
        self.caret = caret

    def errors(self):
        """Only a viable unfinished syllable at the caret may wait for another key."""
        for match in ROMAJI_RUN.finditer(self.text):
            if not has_latin(match[0]):
                continue
            tail = unicodedata.normalize("NFKC", match[0]).lower()
            if match.end() != self.caret or not is_valid_romaji_prefix(tail):
                yield match

    def erase_start(self, end):
        """Erase one visible character, or the entire bad spelling ending here."""
        return next((m.start() for m in self.errors() if m.end() == end), max(0, end - 1))

    def update(self, edited, caret, script, *, preview_n=False):
        caret = max(0, min(caret, len(edited)))
        if edited == self.text:
            if caret != self.caret:
                self.accept(edited, caret)
            return
        prefix, suffix = edited[:caret], edited[caret:]
        if (len(edited) < len(self.text) and self.text.startswith(prefix)
                and self.text.endswith(suffix)):
            if len(edited) + 1 == len(self.text):
                caret = self.erase_start(caret + 1)
            self.accept(edited[:caret] + suffix, caret)
            return
        if (caret > self.caret and self.text[:self.caret] == prefix[:self.caret]
                and self.text[self.caret:] == suffix):
            # Reparse the active spelling, including ambiguous nn and doubled consonants.
            prefix = self.source[:len(self.source) - len(suffix)] + prefix[self.caret:]
        if len(prefix) + len(suffix) > 10000:
            self.accept(edited, caret)
            return
        rendered = _compose_prefix(prefix, script, preview_n=preview_n)
        self.source = prefix + suffix
        self.text = rendered + suffix
        self.caret = len(rendered)

    def ime_edit(self, raw, caret, script, previous):
        """An IME can replace a whole Latin word on each keystroke."""
        if previous is not None:
            if (len(previous) == len(raw) + 1 and previous[:caret] == raw[:caret]
                    and previous[caret + 1:] == raw[caret:] and self.caret
                    and len(previous) - caret - 1 == len(self.text) - self.caret):
                # Deleting the i in shi should erase し, never leave sh.
                start = self.erase_start(self.caret)
                self.accept(self.text[:start] + self.text[self.caret:], start)
                return True
            if raw == previous and len(raw) - caret == len(self.text) - self.caret:
                return False
            self.accept("", 0)
        self.update(raw, caret, script, preview_n=True)
        return False
