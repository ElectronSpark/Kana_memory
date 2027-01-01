"""An explicitly reviewed, small ASS slice with unchanged original offsets."""
from hashlib import sha256
import re

from ..material_input import MAX_BYTES, MAX_CHARS, reader_ranges
from .ass_source import parse_ass


def import_ass_slice(data, dialogue_lines):
    if (not isinstance(dialogue_lines, list) or not 1 <= len(dialogue_lines) <= 128
            or any(type(n) is not int or n < 1 for n in dialogue_lines)
            or len(set(dialogue_lines)) != len(dialogue_lines)):
        raise ValueError("请先逐行核对对白，再明确提供 1—128 个 ASS 原稿行号。")
    if not isinstance(data, bytes) or len(data) > MAX_BYTES:
        raise ValueError("请先选取小段 ASS 原稿，每批最多 16,000 字节。")
    parsed = parse_ass(data)
    source = parsed["text"]
    if len(source) > MAX_CHARS:
        raise ValueError("每个 ASS 小批最多 4000 字。")
    events = {e["line_number"]: e for e in parsed["events"]}
    selected = sorted(dialogue_lines)
    if any(n not in events or events[n]["excluded_reason"] is not None for n in selected):
        raise ValueError("所选行不是有效对白候选，歌词、卡拉 OK 和绘图不能加入。")
    result, warnings = [], []
    if parsed["issues"]:
        warnings.append("unselected_ass_rows_need_review")
    intervals = sorted((events[n]["start_ms"], events[n]["end_ms"]) for n in selected)
    previous_end = 0
    for start, end in intervals:
        if start < previous_end and "overlapping_cues" not in warnings:
            warnings.append("overlapping_cues")
        previous_end = max(previous_end, end)
    if any(events[a]["start_ms"] > events[b]["start_ms"] for a, b in zip(selected, selected[1:])):
        warnings.append("nonchronological_cues")
    for number in selected:
        event = events[number]
        a, b = event["start"], event["end"]
        # Boundary overrides do not change visible words. Inline overrides and
        # escaped spaces need a reviewed derivative, never fabricated source offsets.
        raw = source[a:b]
        prefix = re.match(r"(?:\s*\{[^{}]*\})*", raw)
        a += prefix.end()
        suffix = re.search(r"(?:\{[^{}]*\}\s*)+$", source[a:b])
        if suffix:
            b = a + suffix.start()
        body = source[a:b]
        if "{" in body or "}" in body or re.search(r"\\(?![Nn])", body):
            raise ValueError("所选行含行内标签或转义，请保留原件并先核对派生文本。")
        before = len(result)
        cursor = 0
        for boundary in [*re.finditer(r"\\[Nn]", body), None]:
            stop = boundary.start() if boundary else len(body)
            part = body[cursor:stop]
            ranges = reader_ranges(part) if part.strip() else []
            for left, right in ranges:
                start, end = a + cursor + left, a + cursor + right
                if len(result) >= 128 or end - start > 1000:
                    raise ValueError("ASS 小批最多 128 段，每段最多 1000 字。")
                digest = sha256(f'{parsed["source_sha256"]}:{start}:{end}'.encode("ascii")).hexdigest()
                result.append({"id": "segment:" + digest, "start": start, "end": end,
                               "quote": source[start:end], "start_ms": event["start_ms"],
                               "end_ms": event["end_ms"]})
            cursor = boundary.end() if boundary else len(body)
        if len(result) == before:
            raise ValueError(f"所选第 {number} 行没有可读正文，请重新选择。")
    if not result:
        raise ValueError("所选行没有可读正文。")
    return {"version": 1, "kind": "ass", "source_sha256": parsed["source_sha256"],
            "text": source, "segments": result, "warnings": warnings,
            "dialogue_lines": selected}
