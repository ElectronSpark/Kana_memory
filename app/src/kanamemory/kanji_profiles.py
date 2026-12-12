"""Pure lookup, search, filter, and dual-script word replacement for the ``kanji_profiles`` namespace.

Reads only the optional ``kanji_profiles`` teaching namespace via ``content_pack.load_namespace``.
Holds no Toga, learner store, or app references; caches clear automatically on content reload.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import re
from typing import Any
import unicodedata

from . import content_pack
from .content_caches import register as register_content_cache
from .romaji_input import convert_romaji

NAMESPACE = "kanji_profiles"

# CJK Unified Ideographs, Extension A, and Compatibility Ideographs (excludes 々 U+3005).
_KANJI_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_KATAKANA_RE = re.compile(r"[\u30a1-\u30f6]")

SCOPE_COURSE = "course"
SCOPE_ALL = "all"
SCOPE_HISTORICAL = "historical"

SCOPE_CHOICES: tuple[tuple[str, str], ...] = (
    (SCOPE_COURSE, "当前学习包汉字"),
    (SCOPE_ALL, "全部词典汉字"),
    (SCOPE_HISTORICAL, "历史字音汉字"),
)
SCOPE_LABELS: dict[str, str] = dict(SCOPE_CHOICES)

CATEGORY_ALL = "all"
COMPARISON_CATEGORIES: tuple[tuple[str, str], ...] = (
    (CATEGORY_ALL, "全部类型"),
    ("ja_zh_divergent", "中日简化不同"),
    ("ja_unsimplified_zh_simplified", "日未简·陆已简"),
    ("shared_simplification", "中日同形简化"),
    ("ja_only_simplified", "日简·陆未简"),
    ("same_all", "中日繁简同形"),
    ("kokuji", "日本国字"),
)
COMPARISON_CATEGORY_LABELS: dict[str, str] = dict(COMPARISON_CATEGORIES)

SIMPLIFICATION_STATUS_LABELS: dict[str, str] = {
    "shinjitai": "有简化前字形（日本新字体）",
    "unsimplified": "日语未作简化（沿用传统字形）",
    "kokuji": "日本和制汉字（国字），无简化前旧字",
}

WORD_SCRIPT_DISCLAIMER = (
    "仅将词中汉字按字形替换为大陆简体与繁体作识记参考（保留送假名），不代表现代汉语词形或词义等同。"
)

_CACHE: list[dict[str, Any] | None] = [None]


def _clear_cache() -> None:
    _CACHE[0] = None


register_content_cache(_clear_cache, "kanji_profiles._CACHE")


def _load_raw() -> dict[str, Any]:
    cached = _CACHE[0]
    if cached is not None:
        return cached
    try:
        payload = content_pack.load_namespace(NAMESPACE, {})
    except Exception:
        payload = {}
    data = payload if isinstance(payload, Mapping) else {}
    chars = data.get("characters")
    forms = data.get("word_forms")
    normalized = {
        "schema_version": data.get("schema_version"),
        "revision": data.get("revision"),
        "source_ids": tuple(data.get("source_ids") or ()),
        "characters": chars if isinstance(chars, Mapping) else {},
        "word_forms": forms if isinstance(forms, Mapping) else {},
    }
    _CACHE[0] = normalized
    return normalized


def has_kanji_profiles() -> bool:
    """Whether the installed content pack provides a populated ``kanji_profiles`` namespace."""
    return bool(_load_raw()["characters"])


def kanji_profiles_metadata() -> dict[str, Any]:
    raw = _load_raw()
    chars = raw["characters"]
    course_count = sum(1 for p in chars.values() if isinstance(p, Mapping) and p.get("in_course_pack"))
    return {
        "revision": raw["revision"],
        "source_ids": raw["source_ids"],
        "total_characters": len(chars),
        "course_characters": course_count,
        "word_forms_count": len(raw["word_forms"]),
    }


def has_kanji(text: str | None) -> bool:
    return isinstance(text, str) and bool(_KANJI_RE.search(text))


def extract_kanji(text: str | None) -> list[str]:
    """Return distinct CJK kanji characters in order of appearance."""
    if not isinstance(text, str) or not text:
        return []
    return list(dict.fromkeys(_KANJI_RE.findall(text)))


def _to_hiragana(text: str) -> str:
    return _KATAKANA_RE.sub(lambda m: chr(ord(m.group(0)) - 0x60), text)


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn").lower()


def get_kanji_profile(character: str) -> dict[str, Any] | None:
    """Return a shallow dict copy of the profile for one Japanese kanji, or None."""
    if not isinstance(character, str) or not character:
        return None
    entry = _load_raw()["characters"].get(character)
    return dict(entry) if isinstance(entry, Mapping) else None


def find_kanji_by_variant(character: str) -> list[str]:
    """Find Japanese kanji entries whose pre-simplified, simplified, or traditional forms match ``character``."""
    if not isinstance(character, str) or len(character) != 1:
        return []
    chars = _load_raw()["characters"]
    if character in chars:
        return [character]
    hits: list[str] = []
    for key, profile in chars.items():
        if not isinstance(profile, Mapping):
            continue
        for field in ("ja_pre_simplified", "zh_cn_simplified", "zh_traditional"):
            values = profile.get(field) or ()
            if character in values:
                hits.append(key)
                break
    return hits


def simplification_status_label(profile: Mapping[str, Any]) -> str:
    status = str(profile.get("ja_simplification_status") or "")
    return SIMPLIFICATION_STATUS_LABELS.get(status, "未分类")


def comparison_category_label(category: str | None) -> str:
    return COMPARISON_CATEGORY_LABELS.get(str(category or ""), "未分类")


def simplification_detail_line(profile: Mapping[str, Any]) -> str:
    """Clear single-sentence summary of whether the kanji has a pre-simplified Japanese form."""
    status = str(profile.get("ja_simplification_status") or "")
    pre = [str(x) for x in (profile.get("ja_pre_simplified") or ()) if x]
    if status == "shinjitai" and pre:
        return f"有简化前字形（旧字体）：{' / '.join(pre)}"
    if status == "kokuji":
        return "日本和制汉字（国字），无简化前旧字"
    if status == "unsimplified":
        return "日语未作简化（沿用传统字形）"
    if pre:
        return f"简化前字形：{' / '.join(pre)}"
    return "暂无简化对照记录"


def mainland_simplified_line(profile: Mapping[str, Any]) -> str:
    """Clear description of the corresponding mainland China simplified form(s)."""
    char = str(profile.get("character") or "")
    status = str(profile.get("ja_simplification_status") or "")
    zh_cn = [str(x) for x in (profile.get("zh_cn_simplified") or ()) if x]
    if not zh_cn:
        if status == "kokuji":
            return "无对应中国大陆规范简体（日本国字）"
        return "暂无中国大陆规范简体对应记录"
    joined = " / ".join(zh_cn)
    if zh_cn == [char]:
        return f"{joined}（与日语现行字形相同）"
    return joined


def traditional_form_line(profile: Mapping[str, Any]) -> str:
    char = str(profile.get("character") or "")
    status = str(profile.get("ja_simplification_status") or "")
    zh_trad = [str(x) for x in (profile.get("zh_traditional") or ()) if x]
    if not zh_trad:
        if status == "kokuji":
            return "无对应传统繁体（日本国字）"
        return "暂无繁体对应记录"
    joined = " / ".join(zh_trad)
    if zh_trad == [char]:
        return f"{joined}（与日语现行字形相同）"
    return joined


def kanji_catalog_caption(profile: Mapping[str, Any]) -> str:
    """Compact two-line button label for the kanji catalog list."""
    char = str(profile.get("character") or "")
    status = str(profile.get("ja_simplification_status") or "")
    pre = [str(x) for x in (profile.get("ja_pre_simplified") or ()) if x]
    zh_cn = [str(x) for x in (profile.get("zh_cn_simplified") or ()) if x]
    cat = str(profile.get("comparison_category") or "")

    parts = [char]
    if status == "shinjitai" and pre:
        parts.append("简化前：" + "/".join(pre))
    elif status == "kokuji":
        parts.append("日本国字")
    elif status == "unsimplified":
        parts.append("日语未简化")

    if zh_cn:
        if cat == "same_all":
            parts.append("中日繁简同形")
        elif zh_cn == [char]:
            parts.append("大陆简体：" + "/".join(zh_cn) + "（同形）")
        else:
            parts.append("大陆简体：" + "/".join(zh_cn))
    elif status == "kokuji":
        parts.append("大陆无对应简体")

    first_line = " · ".join(parts)

    sub_parts: list[str] = []
    on = [str(x) for x in (profile.get("on_readings") or ())[:2] if x]
    kun = [str(x) for x in (profile.get("kun_readings") or ())[:2] if x]
    meanings = [str(x) for x in (profile.get("meanings_zh") or ())[:3] if x]
    if on:
        sub_parts.append("音：" + "、".join(on))
    if kun:
        sub_parts.append("训：" + "、".join(kun))
    if meanings:
        sub_parts.append("；".join(meanings))
    if sub_parts:
        return first_line + "\n" + " ｜ ".join(sub_parts)
    return first_line


def _synthetic_historical_profile(character: str) -> dict[str, Any]:
    return {
        "character": character,
        "codepoint": f"U+{ord(character):04X}",
        "in_course_pack": False,
        "in_lexicon": False,
        "joyo": False,
        "jinmeiyo": False,
        "grade": None,
        "jlpt": None,
        "strokes": None,
        "ja_simplification_status": "",
        "ja_pre_simplified": [],
        "zh_cn_simplified": [],
        "zh_traditional": [],
        "comparison_category": "",
        "orthography_note_zh": None,
        "false_friend_warning_zh": None,
        "on_readings": [],
        "kun_readings": [],
        "mandarin_pinyin": [],
        "meanings_zh": [],
        "meanings_en": [],
        "course_words": [],
        "lexicon_words": [],
        "lexicon_word_count": 0,
    }


def _match_rank(profile: Mapping[str, Any], raw_query: str, kana_query: str, ascii_query: str) -> int | None:
    """Return sort priority (lower is better) if ``profile`` matches the query, else None."""
    char = str(profile.get("character") or "")
    pre = [str(x) for x in (profile.get("ja_pre_simplified") or ()) if x]
    zh_cn = [str(x) for x in (profile.get("zh_cn_simplified") or ()) if x]
    zh_trad = [str(x) for x in (profile.get("zh_traditional") or ()) if x]

    if raw_query == char:
        return 0
    if raw_query in pre or raw_query in zh_cn or raw_query in zh_trad:
        return 1
    if raw_query in char or any(raw_query in x for x in (*pre, *zh_cn, *zh_trad)):
        return 2

    readings_hira = [
        _to_hiragana(str(r)).replace(".", "").replace("-", "")
        for r in (*(profile.get("on_readings") or ()), *(profile.get("kun_readings") or ()))
        if r
    ]
    if kana_query:
        if any(r == kana_query for r in readings_hira):
            return 3
        if any(kana_query in r for r in readings_hira):
            return 4

    pinyins = [str(p) for p in (profile.get("mandarin_pinyin") or ()) if p]
    if ascii_query:
        stripped = [_strip_accents(p) for p in pinyins]
        if any(p == ascii_query for p in stripped):
            return 5
        if any(ascii_query in p for p in stripped):
            return 6

    q_lower = raw_query.lower()
    if any(q_lower in str(p).lower() for p in pinyins):
        return 5
    meanings_zh = [str(m) for m in (profile.get("meanings_zh") or ()) if m]
    if any(raw_query in m for m in meanings_zh):
        return 7
    meanings_en = [str(m).lower() for m in (profile.get("meanings_en") or ()) if m]
    if any(q_lower in m for m in meanings_en):
        return 8
    note = str(profile.get("orthography_note_zh") or "")
    if raw_query in note:
        return 9
    return None


def _default_sort_key(profile: Mapping[str, Any]) -> tuple[Any, ...]:
    in_course = 0 if profile.get("in_course_pack") else 1
    grade = profile.get("grade")
    grade_key = int(grade) if isinstance(grade, int) and grade > 0 else 99
    strokes = profile.get("strokes")
    strokes_key = int(strokes) if isinstance(strokes, int) and strokes > 0 else 999
    return (in_course, grade_key, strokes_key, str(profile.get("character") or ""))


def list_kanji_profiles(
    *,
    scope: str = SCOPE_COURSE,
    category: str = CATEGORY_ALL,
    query: str = "",
    historical_chars: Sequence[str] = (),
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Filter and sort kanji profiles and compute per-category counts for the active scope/query."""
    raw = _load_raw()
    chars = raw["characters"]

    pool: list[dict[str, Any]] = []
    if scope == SCOPE_HISTORICAL:
        seen: set[str] = set()
        for ch in historical_chars:
            if not isinstance(ch, str) or not ch or ch in seen:
                continue
            seen.add(ch)
            entry = chars.get(ch)
            pool.append(dict(entry) if isinstance(entry, Mapping) else _synthetic_historical_profile(ch))
    else:
        for entry in chars.values():
            if not isinstance(entry, Mapping):
                continue
            if scope == SCOPE_COURSE and not entry.get("in_course_pack"):
                continue
            pool.append(dict(entry))

    q = (query or "").strip()
    if q:
        kana_q = _to_hiragana(q)
        ascii_q = ""
        if q.isascii() and q.replace(" ", "").isalpha():
            ascii_q = _strip_accents(q)
            conv = convert_romaji(q.lower(), script="hiragana", convention="keyboard", final=True)
            converted = (conv.get("text") or "").strip()
            if converted and not conv.get("pending"):
                kana_q = converted
            else:
                kana_q = ""
        elif not re.search(r"[ぁ-ゖァ-ヺー]", q):
            kana_q = ""
        scored: list[tuple[int, tuple[Any, ...], dict[str, Any]]] = []
        for entry in pool:
            rank = _match_rank(entry, q, kana_q, ascii_q)
            if rank is not None:
                scored.append((rank, _default_sort_key(entry), entry))
        scored.sort(key=lambda row: (row[0], row[1]))
        matched_pool = [row[2] for row in scored]
    else:
        pool.sort(key=_default_sort_key)
        matched_pool = pool

    counts: dict[str, int] = {key: 0 for key, _ in COMPARISON_CATEGORIES}
    counts[CATEGORY_ALL] = len(matched_pool)
    for entry in matched_pool:
        cat = str(entry.get("comparison_category") or "")
        if cat in counts:
            counts[cat] += 1

    if category and category != CATEGORY_ALL:
        filtered = [entry for entry in matched_pool if entry.get("comparison_category") == category]
    else:
        filtered = matched_pool
    return filtered, counts


@dataclass(frozen=True)
class WordScriptVariants:
    """Dual-script (mainland simplified & traditional) kanji replacement supplement for a Japanese word."""

    form: str
    kanji_list: tuple[str, ...]
    zh_cn_simplified_form: str
    zh_traditional_form: str
    simplified_same_as_ja: bool
    traditional_same_as_ja: bool
    iteration_expanded_simplified: str | None = None
    iteration_expanded_traditional: str | None = None
    has_kokuji: bool = False
    note_zh: str | None = None
    disclaimer: str = WORD_SCRIPT_DISCLAIMER

    def to_dict(self) -> dict[str, Any]:
        return {
            "form": self.form,
            "kanji_list": list(self.kanji_list),
            "zh_cn_simplified_form": self.zh_cn_simplified_form,
            "zh_traditional_form": self.zh_traditional_form,
            "simplified_same_as_ja": self.simplified_same_as_ja,
            "traditional_same_as_ja": self.traditional_same_as_ja,
            "iteration_expanded_simplified": self.iteration_expanded_simplified,
            "iteration_expanded_traditional": self.iteration_expanded_traditional,
            "has_kokuji": self.has_kokuji,
            "note_zh": self.note_zh,
            "disclaimer": self.disclaimer,
        }


def word_form_variants(written_form: str | None) -> WordScriptVariants | None:
    """Return dual-script replacement versions for a Japanese word containing kanji, else None.

    Returns None when ``written_form`` contains no kanji, or when the ``kanji_profiles`` namespace
    is not present in the active content pack. Uses precomputed ``word_forms`` first and falls back
    character-by-character through ``characters`` while keeping okurigana untouched.
    """
    if not has_kanji(written_form):
        return None
    assert isinstance(written_form, str)
    raw = _load_raw()
    chars = raw["characters"]
    forms = raw["word_forms"]
    if not chars and not forms:
        return None

    precomputed = forms.get(written_form)
    if isinstance(precomputed, Mapping):
        simp = str(precomputed.get("zh_cn_simplified_form") or written_form)
        trad = str(precomputed.get("zh_traditional_form") or written_form)
        kanji = tuple(
            str(ch) for ch in (precomputed.get("kanji_list") or extract_kanji(written_form)) if ch
        )
        exp_simp = precomputed.get("iteration_expanded_simplified")
        exp_trad = precomputed.get("iteration_expanded_traditional")
        note = precomputed.get("note_zh")
        return WordScriptVariants(
            form=written_form,
            kanji_list=kanji,
            zh_cn_simplified_form=simp,
            zh_traditional_form=trad,
            simplified_same_as_ja=(simp == written_form),
            traditional_same_as_ja=(trad == written_form),
            iteration_expanded_simplified=str(exp_simp) if isinstance(exp_simp, str) and exp_simp else None,
            iteration_expanded_traditional=str(exp_trad) if isinstance(exp_trad, str) and exp_trad else None,
            has_kokuji=bool(precomputed.get("has_kokuji")),
            note_zh=str(note) if isinstance(note, str) and note.strip() else None,
        )

    # Character-by-character fallback for user/AI/extension words not precomputed in word_forms.
    simp_chars: list[str] = []
    trad_chars: list[str] = []
    exp_simp_chars: list[str] = []
    exp_trad_chars: list[str] = []
    has_kokuji = False
    has_iter = False
    prev_simp: str | None = None
    prev_trad: str | None = None

    for ch in written_form:
        if ch == "々" and prev_simp is not None and prev_trad is not None:
            has_iter = True
            simp_chars.append(ch)
            trad_chars.append(ch)
            exp_simp_chars.append(prev_simp)
            exp_trad_chars.append(prev_trad)
            continue
        if _KANJI_RE.fullmatch(ch):
            profile = chars.get(ch)
            if isinstance(profile, Mapping):
                zh_cn = profile.get("zh_cn_simplified") or ()
                zh_trad = profile.get("zh_traditional") or ()
                s_ch = str(zh_cn[0]) if zh_cn else ch
                t_ch = str(zh_trad[0]) if zh_trad else ch
                if profile.get("ja_simplification_status") == "kokuji":
                    has_kokuji = True
            else:
                s_ch, t_ch = ch, ch
            simp_chars.append(s_ch)
            trad_chars.append(t_ch)
            exp_simp_chars.append(s_ch)
            exp_trad_chars.append(t_ch)
            prev_simp, prev_trad = s_ch, t_ch
        else:
            simp_chars.append(ch)
            trad_chars.append(ch)
            exp_simp_chars.append(ch)
            exp_trad_chars.append(ch)
            prev_simp, prev_trad = None, None

    simp = "".join(simp_chars)
    trad = "".join(trad_chars)
    exp_simp = "".join(exp_simp_chars) if has_iter else None
    exp_trad = "".join(exp_trad_chars) if has_iter else None
    kokuji_note = "词中含日本和制汉字（国字），对应字符保留原字形。" if has_kokuji else None
    return WordScriptVariants(
        form=written_form,
        kanji_list=tuple(extract_kanji(written_form)),
        zh_cn_simplified_form=simp,
        zh_traditional_form=trad,
        simplified_same_as_ja=(simp == written_form),
        traditional_same_as_ja=(trad == written_form),
        iteration_expanded_simplified=exp_simp,
        iteration_expanded_traditional=exp_trad,
        has_kokuji=has_kokuji,
        note_zh=kokuji_note,
    )
