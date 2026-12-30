"""Offline word spelling. Only the optional six-key aid uses a reading pool.

The main panel is a function of the exercise, attempt seed and cursor depth.
The extra panel may also use the last two sounds. Neither receives grade or
prefix-match state. All paths continue past the end of the word.
"""
from __future__ import annotations

import random
import re
import unicodedata

KEYBOARD, TABLE, TAP = "keyboard", "table", "tap"
MODES = {KEYBOARD: "键盘输入", TABLE: "假名表", TAP: "点选拼写"}
SETTING = "spelling_input_mode_v1"
_KANA = re.compile(r"[ぁ-ゖァ-ヺー]{1,128}")
_SMALL = "ゃゅょぁぃぅぇぉゎャュョァィゥェォヮ"
_SOUNDS = "あいうえおかきくけこさしすせそたちつてとなにぬねのはひふへほまみむめもやゆよらりるれろわんがぎぐげござじずぜぞだでどばびぶべぼぱぴぷぺぽっ"
_NEAR = (
    "あ お う い え", "か が き く こ け", "さ ざ しゃ す そ", "し じ ち ひ き",
    "ん む ぬ み の に", "っ つ く う ん", "て で と ど た", "は ば ぱ わ ま",
    "しょ しゅ しゃ じょ ちょ し よ", "びょ ひょ ぴょ びゅ び ひ", "こ ご く お う",
    "ー い う お え ん っ", "きょ ぎょ き よ きゅ", "み に り き ひ い",
)
_TAILS = ("かいしゃ", "でんしゃ", "じかん", "びょういん", "きっぷ", "とうきょう", "てがみ", "がっこう",
          "せんせい", "としょかん", "ともだち", "さんぽ", "おかし", "あめ", "ほし", "くるま")
_LOANS = ("コーヒー", "カフェ", "カップ", "ミルク", "レモン", "ケーキ", "カード", "コート", "バス", "アイス")


def default_mode(store, fallback=KEYBOARD):
    value = store.get_setting(SETTING, None)
    return value if isinstance(value, str) and value in MODES else fallback


def initial_mode(default, saved, value):
    if not value:
        return default
    if isinstance(saved, str) and saved in MODES:
        if saved != TAP or all("ぁ" <= c <= "ゖ" or "ァ" <= c <= "ヺ" or c == "ー" for c in value):
            return saved
    if any(not ("ぁ" <= c <= "ゖ" or "ァ" <= c <= "ヺ" or c == "ー") for c in value):
        return KEYBOARD
    return TABLE


def beats(text):
    parts = []
    for char in text:
        if char in _SMALL and parts and parts[-1][-1] in "きぎしじちぢにひびぴみりキギシジチヂニヒビピミリフテデヴウツトドクグスズ":
            parts[-1] += char
        else:
            parts.append(char)
    return parts


def _unique(items):
    return list(dict.fromkeys(items))


def readings(answers):
    return _unique(text for raw in answers if isinstance(raw, str)
                   and _KANA.fullmatch(text := unicodedata.normalize("NFC", raw.strip())))


def _gap_readings(question):
    """Use only complete, gradeable kana spellings of the missing expression."""
    from .answer_policy import overlay
    from .answer_policy.source import near_miss_candidates, policy_for
    from .learning_questions import grade_learning_answer, typed_answer_normal

    policy = policy_for(question)
    view = overlay.view(question, policy)
    normal = typed_answer_normal(view)
    # Preserve the reference answer's priority. Punctuation such as the comma
    # in じゃあ、また may disappear only if the resulting spelling is accepted.
    candidates = [normal(question.get("answer", ""))]
    candidates.extend(near_miss_candidates(view, normal))
    accepted = [value for value in readings(candidates)
                if grade_learning_answer(question, value, policy=policy).get("status") == "correct"]
    if not accepted:
        return None
    return accepted, readings(normal(value) for value in policy.known_wrong)


def course_readings(question, *, inline=False):
    """Word spelling, or a single public blank with a gradeable kana answer."""
    from .answer_input import romaji_reading_input
    from .question_presentation import typed_gap_parts
    if not romaji_reading_input(question):
        return None
    # A guided exercise can show the same gap alongside a separate field.
    if typed_gap_parts(question) is not None:
        return _gap_readings(question)
    if inline or question.get("kind") not in {"vocab_reading", "vocab_recall", "vocab_usage"}:
        return None
    if question["kind"] == "vocab_usage":
        from .question_presentation import question_presentation, response_operation
        if response_operation(question, question_presentation(question)) != "word_reading":
            return None
    from .answer_policy.source import policy_for
    policy = policy_for(question)
    accepted = readings([question.get("answer"), *policy.accepted])
    if not accepted:
        return None
    return accepted, readings(policy.known_wrong)


def _in_script(text, kata):
    if not kata:
        return text
    return "".join(chr(ord(c) + 96) if "ぁ" <= c <= "ゖ" else c for c in text)


class SpellingDeck:
    """Project parallel, padded readings onto six-key panels, adding groups only for overflow.

    Keep the neighboring positions together, even when the learner skips a
    whole non-vowel kana, repeats it or enters an unrelated sound. Repeated
    appearances are one key. Every key can be used again on subsequent taps.
    """

    def __init__(self, answers, distractors=(), *, seed):
        self._seed = seed
        self._panels = []
        self._paths = [beats(word) for word in answers]
        self._lengths = tuple(map(len, self._paths))
        self._others = [beats(word) for word in distractors[:16] if word not in answers]
        kata = any("ァ" <= c <= "ヺ" for c in answers[0])
        self._base = list(_in_script(_SOUNDS, kata))
        self._tails = _LOANS if kata else _TAILS
        self._near = [_in_script(row, kata).split() for row in _NEAR if kata or "ー" not in row]
        self._noise = self._random("tail")
        self._alternates = {}
        self._overflow = {}

    def _random(self, tag):
        return random.Random(f"{self._seed}:{tag}")

    def _extend(self, n):
        for seq in self._paths + self._others:
            while len(seq) < n + 4:
                seq.extend(beats(self._noise.choice(self._tails)))

    def _window(self, i):
        # Padding from shorter variants must not displace real alternatives
        # from the two panels. This priority depends only on depth.
        current = _unique(path[i] for path, size in zip(self._paths, self._lengths) if i < size)
        if len(current) > 6:
            # Both panels are needed. Retain previous keys only if they
            # belong to this position, not merely to a neighboring one.
            return current
        nearby = [path[i + offset] for offset in (0, -1, 1)
                  for path in self._paths if i + offset >= 0]
        return _unique(current + nearby)

    def _build(self, i):
        self._extend(i)
        rng = self._random(i)
        prev = self._panels[-1] if i else ()
        must = self._window(i)
        around = _unique(x for group in self._near if any(k in group for k in must) for x in group)
        others = _unique(seq[i] for seq in self._others)
        for pool in (around, others):
            rng.shuffle(pool)
        # Keep up to four familiar keys, including distractors. This leaves
        # room for a pair of new keys even after a repeated sound or word end.
        stay = [x for x in must if x in prev][:4]
        fresh = [x for x in must if x not in prev][:6 - len(stay)]
        if prev:
            keep = min(4, 6 - len(fresh))
            stay += rng.sample([x for x in prev if x not in stay], keep - len(stay))
        pool = _unique(others[:2] + around + others + rng.sample(self._base, len(self._base)))
        fresh += [k for k in pool if k not in prev and k not in fresh][:6 - len(stay) - len(fresh)]
        rng.shuffle(fresh)
        return tuple(x if x in stay else fresh.pop() for x in prev) if prev else tuple(fresh)

    def panel(self, prefix, *, more=False):
        seq = beats(prefix)
        n = len(seq)
        while len(self._panels) <= n:
            self._panels.append(self._build(len(self._panels)))
        main = self._panels[n]
        if not more:
            return main
        tail = tuple(seq[-2:])
        key = n, tail
        if key not in self._alternates:
            self._alternates[key] = self._extra(n, tail, main)
        if more == 1:
            return self._alternates[key]
        return self._additional(n, main, self._alternates[key])[more - 2]

    def _additional(self, n, main, extra):
        # Both existing panels retain their order. Real options take priority
        # in extra, so omitted options depend on depth, not prefix accuracy.
        if n not in self._overflow:
            remaining = _unique(path[n] for path, size in zip(self._paths, self._lengths)
                                if n < size and path[n] not in main and path[n] not in extra)
            rng = self._random(("overflow", n))
            groups = []
            for start in range(0, len(remaining), 6):
                keys = remaining[start:start + 6]
                if len(keys) < 6:
                    pool = [x for x in self._base if x not in main and x not in extra and x not in remaining]
                    if len(pool) < 6 - len(keys):
                        pool = [x for x in self._base if x not in keys]
                    keys.extend(rng.sample(pool, 6 - len(keys)))
                rng.shuffle(keys)
                groups.append(tuple(keys))
            self._overflow[n] = groups
        return self._overflow[n]

    def panel_count(self, prefix):
        main = self.panel(prefix)
        extra = self.panel(prefix, more=True)
        return 2 + len(self._additional(len(beats(prefix)), main, extra))

    def _extra(self, n, tail, main):
        rng = self._random((n, tail))
        pool = self._window(n)
        for path in self._paths:
            pool.extend(path[i] for i in (n - 2, n + 2) if i >= 0)
        related = []
        for path in self._paths + self._others:
            for j in range(max(0, n - 4), n + 3):
                if tail and path[j] == tail[-1]:
                    related.append(path[j + 1])
                if tail and len(path[j]) > 1 and path[j][0] == tail[-1]:
                    related.append(path[j][1])
        rng.shuffle(related)
        pool.extend(related)
        pool.extend(path[n] for path in self._others)
        pool.extend(rng.sample(self._base, len(self._base)))
        keys = [x for x in _unique(pool) if x not in main][:6]
        rng.shuffle(keys)
        return tuple(keys)
