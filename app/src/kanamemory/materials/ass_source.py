"""Local ASS event parsing and aggregate, text-free inspection."""

from hashlib import sha256
import re

MAX_ASS_BYTES = 2 * 1024 * 1024
MAX_ASS_EVENT_ROWS = 10_000
MAX_ASS_TIME_MS = 86_400_000

_LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+$")
_SECTION = re.compile(r"\[([^\[\]]+)\]")
_EVENT = re.compile(r"[ \t]*([A-Za-z]+)[ \t]*:[ \t]*(.*)")
_CLOCK = re.compile(r"([0-9]{1,2}):([0-5][0-9]):([0-5][0-9])\.([0-9]{2})")
_REQUIRED_COLUMNS = {"start", "end", "style", "effect", "text"}
_LYRIC_NAME = re.compile(r"(?<![a-z0-9])(?:(?:op|ed)[0-9]*|songs?|lyrics?|karaoke)(?![a-z0-9])|歌[词詞]")
_OVERRIDE = re.compile(r"\{([^{}]*)\}")
_KARAOKE_TAG = re.compile(r"\\k[oft]?[ \t]*[0-9]+", re.IGNORECASE)
_DRAWING_TAG = re.compile(r"\\p[ \t]*0*[1-9][0-9]*", re.IGNORECASE)
_KANA = re.compile(r"[ぁ-ゖゝ-ゟァ-ヺヽ-ヿㇰ-ㇿｦ-ｯｱ-ﾝ\U0001b000-\U0001b122\U0001b132\U0001b150-\U0001b167]")


def _clock_ms(value):
    clock = _CLOCK.fullmatch(value.strip())
    if clock is None:
        return None
    hours, minutes, seconds, centiseconds = map(int, clock.groups())
    return 1000 * (3600 * hours + 60 * minutes + seconds) + 10 * centiseconds


def _excluded_reason(style, effect, raw_text):
    if any(_LYRIC_NAME.search(name.casefold()) for name in (style, effect)):
        return "lyric_or_karaoke"
    overrides = [match[1] for match in _OVERRIDE.finditer(raw_text)]
    if any(_KARAOKE_TAG.search(override) for override in overrides):
        return "lyric_or_karaoke"
    if any(_DRAWING_TAG.search(override) for override in overrides):
        return "drawing"
    return None


def parse_ass(data: bytes) -> dict:
    """Decode ASS without rendering it. Text offsets index the decoded source."""
    if not isinstance(data, bytes) or len(data) > MAX_ASS_BYTES:
        raise ValueError("ASS 字幕必须是 2 MiB 以内的 UTF-8 文件。")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("ASS 字幕必须使用 UTF-8 编码。") from None
    if "\x00" in text:
        raise ValueError("ASS 字幕中不能包含空字符。")

    events = []
    issues = []
    in_events = False
    has_format = False
    columns = {}
    event_count = 0
    for line_number, match in enumerate(_LINE.finditer(text), 1):
        raw = match[0].rstrip("\r\n")
        line = raw.strip()
        section = _SECTION.fullmatch(line)
        if section:
            in_events = section[1].casefold() == "events"
            columns = {}
            continue
        if not in_events or not line or line.startswith(";"):
            continue

        record = _EVENT.fullmatch(raw)
        kind = record[1].casefold() if record else ""
        if kind == "format":
            fields = [field.strip().casefold() for field in record[2].split(",")]
            if (fields[-1] != "text" or not _REQUIRED_COLUMNS.issubset(fields)
                    or "" in fields or len(fields) != len(set(fields))):
                columns = {}
                issues.append({"line_number": line_number, "reason": "invalid_format"})
            else:
                columns = {field: index for index, field in enumerate(fields)}
                has_format = True
            continue

        event_count += 1
        if event_count > MAX_ASS_EVENT_ROWS:
            raise ValueError("ASS 最多允许 10,000 行事件。")
        if kind == "comment":
            continue
        if kind != "dialogue":
            issues.append({"line_number": line_number, "reason": "unsupported_event"})
            continue
        if not columns:
            issues.append({"line_number": line_number, "reason": "missing_format"})
            continue
        fields = record[2].split(",", len(columns) - 1)
        if len(fields) != len(columns):
            issues.append({"line_number": line_number, "reason": "invalid_field_count"})
            continue
        start_ms = _clock_ms(fields[columns["start"]])
        end_ms = _clock_ms(fields[columns["end"]])
        if start_ms is None or end_ms is None or not 0 <= start_ms < end_ms <= MAX_ASS_TIME_MS:
            issues.append({"line_number": line_number, "reason": "invalid_time"})
            continue
        raw_text = fields[-1]
        if not raw_text.strip():
            issues.append({"line_number": line_number, "reason": "empty_text"})
            continue
        end = match.start() + len(raw)
        events.append({
            "line_number": line_number,
            "start": end - len(raw_text),
            "end": end,
            "start_ms": start_ms,
            "end_ms": end_ms,
            "excluded_reason": _excluded_reason(fields[columns["style"]], fields[columns["effect"]], raw_text),
        })
    if not has_format:
        raise ValueError("ASS 的 [Events] 必须有有效的 Format，且 Text 必须是末列。")
    return {"text": text, "source_sha256": sha256(text.encode("utf-8")).hexdigest(),
            "events": events, "issues": issues}


def _union_duration(intervals):
    duration = 0
    right = 0
    for start, end in intervals:
        if end > right:
            duration += end - max(start, right)
            right = end
    return duration


def inspect_ass(data: bytes, *, duration_ms: int | None = None, track_language_known: bool = False) -> dict:
    """Report ASS event and timeline counts. No subtitle text or style names leave here."""
    if duration_ms is not None and (type(duration_ms) is not int or duration_ms < 0):
        raise ValueError("媒体时长必须是非负的整数毫秒。")
    if type(track_language_known) is not bool:
        raise ValueError("请用布尔值指明是否已知音轨语言。")
    source = parse_ass(data)
    text, events, issues = source["text"], source["events"], source["issues"]
    kana_rows = sum(
        bool(_KANA.search(_OVERRIDE.sub("", text[row["start"]:row["end"]])))
        for row in events
    )
    lyric_rows = sum(row["excluded_reason"] == "lyric_or_karaoke" for row in events)
    unclassified_rows = sum(row["excluded_reason"] is None for row in events)
    intervals = sorted((row["start_ms"], row["end_ms"]) for row in events)
    out_of_bounds_rows = (sum(end > duration_ms for _, end in intervals) if duration_ms is not None else 0)

    state_codes = ["pending_dialogue_review", "japanese_dialogue_unverified"]
    if not track_language_known:
        state_codes.append("track_language_unknown")
    if not events or issues or out_of_bounds_rows:
        state_codes.append("timeline_review_required")
    return {
        "schema_version": 1,
        "source_sha256": source["source_sha256"],
        "dialogue_count": len(events),
        "kana_rows": kana_rows,
        "lyric_or_karaoke_rows": lyric_rows,
        "unclassified_rows": unclassified_rows,
        "parse_issue_count": len(issues),
        "timeline": {
            "min_start_ms": intervals[0][0] if intervals else None,
            "max_end_ms": max(end for _, end in intervals) if intervals else None,
            "out_of_bounds_rows": out_of_bounds_rows,
            "union_covered_ms": _union_duration(intervals),
        },
        "state_codes": state_codes,
    }
