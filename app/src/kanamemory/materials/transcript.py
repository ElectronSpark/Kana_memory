"""Import local UTF-8 transcripts with reproducible source anchors and cue timing."""

from hashlib import sha256
import re

from ..material_input import MAX_CHARS, decode_text, reader_ranges

MAX_SEGMENTS = 128
MAX_SEGMENT_CHARS = 1000
MAX_TIME_MS = 86_400_000

_KINDS = ("text", "srt", "vtt", "ass")
_LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+$")
_SRT_CLOCK = r"[0-9]{2}:[0-5][0-9]:[0-5][0-9],[0-9]{3}"
_VTT_CLOCK = r"(?:[0-9]{2,}:)?[0-5][0-9]:[0-5][0-9]\.[0-9]{3}"
_TIMING = {
    kind: re.compile(rf"({clock})[ \t]+-->[ \t]+({clock})")
    for kind, clock in (("srt", _SRT_CLOCK), ("vtt", _VTT_CLOCK))
}
_VTT_HEADER = re.compile(r"WEBVTT(?:[ \t].*)?")
_UNSUPPORTED_BODY = re.compile(r"-->|<|&(?:[A-Za-z][A-Za-z0-9]*|#[0-9]+|#[xX][0-9A-Fa-f]+);")


def _blocks(text):
    block = []
    for match in _LINE.finditer(text):
        line = match[0].rstrip("\r\n")
        if line.strip():
            block.append((match.start(), line))
        elif block:
            yield block
            block = []
    if block:
        yield block


def _milliseconds(clock):
    parts, millis = re.split(r"[,.]", clock)
    seconds = 0
    for part in parts.split(":"):
        seconds = seconds * 60 + int(part)
    return seconds * 1000 + int(millis)


def _cues(text, kind):
    blocks = iter(_blocks(text))
    if kind == "vtt":
        header = next(blocks, [])
        if (len(header) != 1 or header[0][0] != 0 or "-->" in header[0][1]
                or not _VTT_HEADER.fullmatch(header[0][1])):
            raise ValueError("WebVTT 须以独立的 WEBVTT 标头开始。")

    previous_number = 0
    previous_start = -1
    for block in blocks:
        first_line = block[0][1]
        if kind == "srt":
            if not re.fullmatch(r"[0-9]+", first_line) or int(first_line) <= previous_number:
                raise ValueError("SRT 字幕序号须为递增正整数。")
            previous_number = int(first_line)
            timing_index = 1
        else:
            if first_line.split(maxsplit=1)[0] in ("NOTE", "STYLE", "REGION"):
                raise ValueError("基础 WebVTT 导入不支持注释、样式或区域。")
            timing_index = 0 if "-->" in first_line else 1

        if len(block) <= timing_index:
            raise ValueError("字幕段缺少时间戳。")
        timing = _TIMING[kind].fullmatch(block[timing_index][1])
        if not timing:
            raise ValueError("字幕时间戳无效，或包含不支持的定位设置。")
        start_ms, end_ms = map(_milliseconds, timing.groups())
        if not previous_start <= start_ms < end_ms <= MAX_TIME_MS:
            raise ValueError("字幕时间须按开始时间排列，每段须在 24 小时内且时长为正。")
        previous_start = start_ms

        lines = block[timing_index + 1:]
        if not lines:
            raise ValueError("字幕段缺少正文。")
        if any(_UNSUPPORTED_BODY.search(line) for _, line in lines):
            raise ValueError("字幕正文只支持纯文本，不支持内嵌标记或实体。")
        body_start = lines[0][0]
        last_start, last_line = lines[-1]
        yield body_start, last_start + len(last_line), start_ms, end_ms


def import_transcript(data: bytes, *, kind: str, dialogue_lines=None) -> dict:
    """Parse the specified format. Offsets are half-open Unicode code-point indices."""
    if kind == "ass":
        from .ass_transcript import import_ass_slice
        return import_ass_slice(data, dialogue_lines)
    if dialogue_lines is not None:
        raise ValueError("只有 ASS 导入接受原稿对白行号。")
    if kind not in _KINDS:
        raise ValueError("请指定 text、srt 或 vtt 格式。")
    text = decode_text(data)
    source_sha256 = sha256(text.encode("utf-8")).hexdigest()
    spans = [(0, len(text), None, None)] if kind == "text" else _cues(text, kind)
    segments = []
    latest_end_ms = 0
    overlapping_cues = False
    for body_start, body_end, start_ms, end_ms in spans:
        if start_ms is not None:
            overlapping_cues |= start_ms < latest_end_ms
            latest_end_ms = max(latest_end_ms, end_ms)
        for start, end in reader_ranges(text[body_start:body_end]):
            if len(segments) == MAX_SEGMENTS or end - start > MAX_SEGMENT_CHARS:
                raise ValueError("材料最多 128 段，每段最多 1000 字。")
            start += body_start
            end += body_start
            digest = sha256(f"{source_sha256}:{start}:{end}".encode("ascii")).hexdigest()
            segments.append({
                "id": f"segment:{digest}",
                "start": start,
                "end": end,
                "quote": text[start:end],
                "start_ms": start_ms,
                "end_ms": end_ms,
            })
    if not segments:
        raise ValueError("材料没有可导入的正文片段。")
    return {
        "version": 1,
        "kind": kind,
        "source_sha256": source_sha256,
        "text": text,
        "segments": segments,
        "warnings": ["overlapping_cues"] if overlapping_cues else [],
    }


def validate_transcript(value: object) -> dict:
    """Rebuild from stored source and return the detached, verified document."""
    if (not isinstance(value, dict) or type(value.get("version")) is not int
            or not isinstance(value.get("text"), str) or len(value["text"]) > MAX_CHARS
            or not isinstance(value.get("segments"), list)
            or not 1 <= len(value["segments"]) <= MAX_SEGMENTS):
        raise ValueError("材料原文记录无效。")
    for segment in value["segments"]:
        if (not isinstance(segment, dict) or type(segment.get("start")) is not int
                or type(segment.get("end")) is not int
                or any(segment.get(key) is not None and type(segment[key]) is not int
                       for key in ("start_ms", "end_ms"))):
            raise ValueError("材料片段范围或时间无效。")

    text = value["text"]
    # The decoder removes one optional BOM. Preserve a second BOM if present in source.
    encoding = "utf-8-sig" if text.startswith("\ufeff") else "utf-8"
    try:
        data = text.encode(encoding)
    except UnicodeEncodeError:
        raise ValueError("材料原文不是有效的 UTF-8 文本。") from None
    rebuilt = import_transcript(data, kind=value.get("kind"), dialogue_lines=value.get("dialogue_lines"))
    if rebuilt != value:
        raise ValueError("材料记录与原文或时间锚点不一致。")
    return rebuilt
