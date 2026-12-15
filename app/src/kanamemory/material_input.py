"""Bounded text intake; preserve Unicode spelling and explicit source origin."""
from hashlib import sha256
import re
from unicodedata import category

SETTING = "material_input_v1"
SELECTION_SETTING = "material_selection_v1"
MAX_BYTES = 16000
MAX_CHARS = 4000
READER_SETTING = "material_reader_v1"
LOCAL_READER = "material_reader_local_v1"
_BREAK = re.compile(r"""[。！？!?]+[」』】）”’"'〉》]*|[\r\n]+""")
_TERMS = re.compile(r"[一-鿿々]{1,12}|[ァ-ヺー]{2,18}")


def validate_local_source(text):
    if (not isinstance(text, str) or len(text) > MAX_CHARS or "\x00" in text
            or len(text.encode("utf-8")) > MAX_BYTES):
        raise ValueError("请使用有效日文原稿，最多 4000 字。")
    return text


def reader_source(store, key):
    if key == LOCAL_READER:
        return validate_local_source(store.get_setting(LOCAL_READER, ""))
    from .ai_ui_state import AI_FORM_SETTING
    return store.get_setting(AI_FORM_SETTING, {}).get("drafts", {}).get(key, {}).get("source_text")


def reader_ranges(text):
    """Half-open offsets in the original input, including closing quotes."""
    select_ranges(text, [(0, len(text))])
    rows = []
    start = 0
    for stop in [m.end() for m in _BREAK.finditer(text)] + [len(text)]:
        part = text[start:stop]
        if part.strip():
            rows.append((start + len(part) - len(part.lstrip()), start + len(part.rstrip())))
        start = stop
    return rows


_CLOCK = r"(?:[0-9]{2,3}:)?[0-5][0-9]:[0-5][0-9][.,][0-9]{3}"
_TIMING = re.compile(rf"({_CLOCK})[ \t]+-->[ \t]+({_CLOCK})")


def _cue_time(value):
    clock, millis = value.replace(",", ".").split(".")
    seconds = 0
    for part in clock.split(":"):
        seconds = seconds * 60 + int(part)
    return seconds * 1000 + int(millis)


def reader_passages(text, *, subtitles=False):
    """Keep original source offsets. Only plain, complete timestamp blocks are a transcript."""
    rows = reader_ranges(text)
    plain = [(a, b, "") for a, b in rows]
    if not subtitles or "-->" not in text:
        return plain
    blocks = []
    block = []
    for match in re.finditer(r"[^\r\n]*(?:\r\n|\r|\n|$)", text):
        raw = match[0]
        if raw.strip():
            block.append((match.start() + len(raw) - len(raw.lstrip()), raw.strip()))
        elif block:
            blocks.append(block)
            block = []
    if blocks and len(blocks[0]) == 1 and blocks[0][0][1].lstrip("\ufeff") == "WEBVTT":
        blocks.pop(0)
    cues = {}
    for block in blocks:
        index = 1 if re.fullmatch(r"[0-9]+", block[0][1].lstrip("\ufeff")) else 0
        if len(block) < index + 2:
            return plain
        timing = _TIMING.fullmatch(block[index][1].lstrip("\ufeff"))
        body = block[index + 1:]
        if (not timing or _cue_time(timing[1]) >= _cue_time(timing[2])
                or any("-->" in value for _, value in body)):
            return plain
        cues[block[0][0]] = ""
        cues[body[0][0]] = timing[1].replace(",", ".")
    result, clock = [], ""
    for a, b in rows:
        clock = cues.get(a, clock)
        if clock:
            result.append((a, b, clock))
    return result or plain


def reader_units(text):
    """Keep voiced marks and variation selectors with the source character."""
    units = []
    for char in text:
        if units and (category(char).startswith("M") or char in "ﾞﾟ"):
            units[-1] += char
        else:
            units.append(char)
    return tuple(units)


def reader_terms(sentence):
    """Short search shortcuts only, never a claim about word boundaries or sense."""
    return tuple(dict.fromkeys(_TERMS.findall(sentence)))[:4]


def reader_anchor(draft_key, text):
    return sha256((draft_key + "\0" + text).encode("utf-8")).hexdigest()


def validate_reader_mark(value):
    if (not isinstance(value, dict) or set(value) != {"version", "anchor", "offset"}
            or type(value["version"]) is not int or value["version"] != 1
            or not isinstance(value["anchor"], str) or not re.fullmatch("[a-f0-9]{64}", value["anchor"])
            or type(value["offset"]) is not int or not 0 <= value["offset"] < MAX_CHARS):
        raise ValueError("原文书签无效。")
    return value


def decode_text(data):
    if not isinstance(data, bytes) or len(data) > MAX_BYTES:
        raise ValueError("文本文件最多 16,000 字节，请分段导入。")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("请选择 UTF-8 编码的文本文件。") from None
    if not text.strip() or len(text) > MAX_CHARS or "\x00" in text:
        raise ValueError("请提供 1—4000 字的文本，且不含空字符。")
    return text


def validate_origin(value):
    if (not isinstance(value, dict) or set(value) != {"version", "source_sha256", "kind"}
            or type(value["version"]) is not int or value["version"] != 1
            or value["kind"] not in {"paste", "utf8_file", "share"}
            or not isinstance(value["source_sha256"], str)
            or re.fullmatch(r"[0-9a-f]{64}", value["source_sha256"]) is None):
        raise ValueError("材料输入来源记录无效。")
    return dict(value)


def save_origin(store, text, kind):
    value = validate_origin({"version": 1, "source_sha256": sha256(text.encode("utf-8")).hexdigest(), "kind": kind})
    store.set_setting(SETTING, value)


def input_kind(store, text):
    value = store.get_setting(SETTING, None)
    if value is None:
        return "paste"
    value = validate_origin(value)
    return value["kind"] if value["source_sha256"] == sha256(text.encode("utf-8")).hexdigest() else "paste"


def validate_selection(value):
    if (not isinstance(value, dict) or set(value) != {"version", "text", "sha256", "spans"}
            or type(value["version"]) is not int or value["version"] != 1
            or not isinstance(value["text"], str)):
        raise ValueError("材料选择范围无效。")
    text = value["text"]
    if (not text.strip() or len(text) > MAX_CHARS or len(text.encode("utf-8")) > MAX_BYTES or "\x00" in text
            or value["sha256"] != sha256(text.encode("utf-8")).hexdigest()
            or not isinstance(value["spans"], list) or not 1 <= len(value["spans"]) <= 8):
        raise ValueError("请选择 1—8 段原文。")
    end = 0
    for span in value["spans"]:
        if (not isinstance(span, dict) or set(span) != {"start", "end", "quote"}
                or type(span["start"]) is not int or type(span["end"]) is not int
                or not end <= span["start"] < span["end"] <= len(text)
                or text[span["start"]:span["end"]] != span["quote"]
                or not span["quote"].strip()):
            raise ValueError("材料选择范围与原文不一致。")
        end = span["end"]
    from copy import deepcopy
    return deepcopy(value)


def select_ranges(text, ranges):
    """Merge neighbouring selected paragraphs without including skipped words."""
    spans = []
    for start, end in sorted(ranges):
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text):
            raise ValueError("材料选择范围无效。")
        if spans and (start <= spans[-1]["end"] or not text[spans[-1]["end"]:start].strip()):
            spans[-1]["end"] = max(end, spans[-1]["end"])
            spans[-1]["quote"] = text[spans[-1]["start"]:spans[-1]["end"]]
        else:
            spans.append({"start": start, "end": end, "quote": text[start:end]})
    return validate_selection({"version": 1, "text": text,
        "sha256": sha256(text.encode("utf-8")).hexdigest(), "spans": spans})


def selected_text(selection):
    return "\n".join(span["quote"] for span in validate_selection(selection)["spans"])


def selection_key(draft_key="analyze:"):
    return SELECTION_SETTING if draft_key == "analyze:" else SELECTION_SETTING + ":" + sha256(draft_key.encode("utf-8")).hexdigest()


def current_selection(store, text, *, draft_key="analyze:"):
    saved = store.get_setting(selection_key(draft_key), None)
    if saved is None:
        return select_ranges(text, [(0, len(text))])
    saved = validate_selection(saved)
    if saved["text"] != text:
        raise ValueError("原文已修改，请重新选择发送范围。")
    return saved


def paragraph_ranges(text):
    """At most 64 visible chunks; indices count Unicode code points, not bytes."""
    rows = [(m.start(), m.end()) for m in re.finditer(r"[^\r\n]+", text) if m.group().strip()]
    size = max(1, (len(rows) + 63) // 64)
    return [(rows[i][0], rows[min(i + size, len(rows)) - 1][1]) for i in range(0, len(rows), size)]


def original_spans(selection, start, end):
    """Map an output segment back to original ranges; synthetic joins have no anchor."""
    selection = validate_selection(selection)
    length = len(selected_text(selection))
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= length:
        raise ValueError("材料片段范围无效。")
    offset, rows = 0, []
    for span in selection["spans"]:
        stop = offset + len(span["quote"])
        left, right = max(start, offset), min(end, stop)
        if left < right:
            a, b = span["start"] + left - offset, span["start"] + right - offset
            rows.append({"start": a, "end": b, "quote": selection["text"][a:b]})
        offset = stop + 1
    if not rows:
        raise ValueError("分段连接符没有原文锚点。")
    return rows
