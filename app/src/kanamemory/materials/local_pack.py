"""Versioned private reading/practice packages. No media, paths, network or enrolment."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from .production import (
    MAX_BYTES, catalog_rows, encoded, fields, fingerprint, independent_reviewer, provenance, text,
    mapped_catalog_sha256, validate_job, validate_response,
)

FORMAT = "kanamemory-private-material-pack"


def build_pack(job, *, title):
    job = validate_job(job)
    text(title, 160)
    kept = {d["segment_id"] for d in job["decisions"] if d["choice"] == "keep"}
    if not kept:
        raise ValueError("请先审校并明确保留至少一个片段。")
    source = {s["id"]: s for s in job["source"]["segments"]}
    request = {s["segment_id"]: s for s in job["request"]["segments"]}
    reviews = {r["segment_id"]: r for r in job["reviews"]}
    decisions = {d["segment_id"]: d for d in job["decisions"]}
    drafts = {r["segment_id"]: r for r in job["response"]["rows"]}
    entries = []
    for selected in job["request"]["segments"]:
        sid = selected["segment_id"]
        if sid not in kept:
            continue
        row = drafts[sid]
        segment = deepcopy(source[request[sid]["source_segment_id"]])
        entries.append({"id": fingerprint([job["request_id"], sid]), "segment": segment,
                        "draft": deepcopy(row), "review": deepcopy(reviews[sid]), "decision": deepcopy(decisions[sid])})
    used = {m["target_id"] for e in entries for m in e["draft"]["mappings"]}
    payload = {"format": FORMAT, "version": 2, "title": title, "scope": "personal-local-only",
               "source_sha256": job["source"]["source_sha256"], "request_id": job["request_id"],
               "generator": job["generator"], "catalog": [c for c in job["request"]["catalog"] if c["id"] in used],
               "entries": entries}
    return validate_pack({"payload": payload, "sha256": fingerprint(payload)})


def validate_pack(value, *, catalog=None):
    encoded(value)
    fields(value, "payload sha256")
    p = value["payload"]
    fields(p, "format version title scope source_sha256 request_id generator catalog entries")
    if (p["format"] != FORMAT or type(p["version"]) is not int or p["version"] != 2
            or p["scope"] != "personal-local-only" or value["sha256"] != fingerprint(p)):
        raise ValueError("私用包版本或完整性检查失败。")
    text(p["title"], 160)
    for key in ("source_sha256", "request_id"):
        if not isinstance(p[key], str) or re.fullmatch("[a-f0-9]{64}", p[key]) is None:
            raise ValueError("私用包缺少原稿绑定。")
    catalog_rows(p["catalog"])
    fields(p["generator"], "model mode")
    provenance(**p["generator"])
    if p["generator"]["mode"] == "human_review":
        raise ValueError("生成来源无效。")
    if catalog is not None:
        current = {c["id"]: c for c in catalog_rows(catalog)}
        if any(c != current.get(c["id"]) for c in p["catalog"]):
            raise ValueError("关联学习项已变化或缺失，请重新审校，不能猜测替代项。")
    if not isinstance(p["entries"], list) or not 1 <= len(p["entries"]) <= 8:
        raise ValueError("私用包片段数量无效。")
    ids, segments, aliases = set(), set(), set()
    for entry in p["entries"]:
        fields(entry, "id segment draft review decision")
        segment, row, review = entry["segment"], entry["draft"], entry["review"]
        fields(segment, "id start end quote start_ms end_ms")
        fields(row, "segment_id translation mappings uncertainties")
        text(segment["id"], 100)
        text(segment["quote"])
        a, b = segment["start"], segment["end"]
        if (type(a) is not int or type(b) is not int or not 0 <= a < b <= 4000
                or b - a != len(segment["quote"])):
            raise ValueError("私用包原文锚点无效。")
        expected_id = "segment:" + hashlib.sha256(f'{p["source_sha256"]}:{a}:{b}'.encode("ascii")).hexdigest()
        if segment["id"] != expected_id:
            raise ValueError("原文片段标识与位置不匹配。")
        start, end = segment["start_ms"], segment["end_ms"]
        if not (start is None and end is None) and (
                type(start) is not int or type(end) is not int or not 0 <= start < end <= 86_400_000):
            raise ValueError("私用包时间范围无效。")
        # Validate a one-row response against exactly the excerpt and catalogue in this package.
        if not isinstance(row["segment_id"], str) or re.fullmatch(r"s[1-8]", row["segment_id"]) is None:
            raise ValueError("片段别名无效。")
        validate_response({"segments": [{"segment_id": row.get("segment_id"), "quote": segment["quote"]}],
                           "catalog": p["catalog"]}, {"schema_version": 1, "rows": [row]})
        sid = row["segment_id"]
        fields(review, "segment_id request_id draft_sha256 targets_sha256 status reason model mode")
        decision = entry["decision"]
        fields(decision, "segment_id request_id draft_sha256 choice")
        origin = provenance(review["model"], review["mode"])
        text(review["reason"])
        if (decision != {"segment_id": sid, "request_id": p["request_id"],
                         "draft_sha256": fingerprint(row), "choice": "keep"}
                or review["request_id"] != p["request_id"] or review["segment_id"] != sid
                or review["targets_sha256"] != mapped_catalog_sha256(row, p["catalog"])
                or review["draft_sha256"] != fingerprint(row) or review["status"] != "pass"
                or row["uncertainties"] or not row["mappings"] or not independent_reviewer(origin, p["generator"])
                or entry["id"] != fingerprint([p["request_id"], sid])):
            raise ValueError("私用包包含未通过审校的草稿。")
        if entry["id"] in ids or segment["id"] in segments or sid in aliases:
            raise ValueError("私用包片段重复。")
        ids.add(entry["id"])
        segments.add(segment["id"])
        aliases.add(sid)
    return deepcopy(value)


def reading_page(pack, *, catalog):
    """Adapt to the existing materials reader. Audio policy remains with its caller."""
    from .guides import passage
    from .model import ReaderPage
    pack = validate_pack(pack, catalog=catalog_rows(catalog))
    joined = "\n".join(e["segment"]["quote"] for e in pack["payload"]["entries"])
    return ReaderPage(passage(joined), 0)


def source_positions(pack, source_data, *, kind, dialogue_lines=None):
    """Resolve anchors only against the original transcript; never guess a media file."""
    from .transcript import import_transcript
    pack = validate_pack(pack)
    document = import_transcript(source_data, kind=kind, dialogue_lines=dialogue_lines)
    if document["source_sha256"] != pack["payload"]["source_sha256"]:
        raise ValueError("这不是生成学习包时的字幕原稿。")
    by_id = {s["id"]: s for s in document["segments"]}
    positions = []
    for entry in pack["payload"]["entries"]:
        segment = entry["segment"]
        if by_id.get(segment["id"]) != segment:
            raise ValueError("原稿的格式、片段或时间范围已变化。")
        positions.append(deepcopy(segment))
    return positions


def exercises(pack, *, catalog):
    """Exact-source recall, not a claim that other natural Japanese is incorrect.

    The before/after spans let the usual renderer highlight the blank. Do not
    play the full source, reading or hints before revealing a reading answer.
    """
    pack = validate_pack(pack, catalog=catalog_rows(catalog))
    result = []
    for entry in pack["payload"]["entries"]:
        quote = entry["segment"]["quote"]
        for i, m in enumerate(entry["draft"]["mappings"]):
            result.append({"id": f'{entry["id"]}:{i}', "kind": "source_recall",
                           "target_id": m["target_id"], "before": quote[:m["start"]],
                           "after": quote[m["end"]:], "answer": m["quote"],
                           "hint_after_reveal": m["hint"], "reading_after_reveal": m["reading"],
                           "source_segment_id": entry["segment"]["id"], "scheduling_weight": 0})
    return result


def check_recall(exercise, answer):
    """Never issue an incorrect verdict for an unreviewed alternative sentence."""
    if not isinstance(answer, str):
        raise ValueError("作答必须是文字。")
    return "matches_source" if answer.strip() == exercise["answer"] else "needs_review"


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON 包含重复字段。")
        result[key] = value
    return result


def read_local(path, *, validator=validate_job):
    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    return decode_local(raw, validator=validator)


def decode_local(raw, *, validator=validate_job):
    """The bounded bytes boundary shared by local files and Android's picker."""
    if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
        raise ValueError("材料文件过大。")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError("非有限数值。")))
    except (UnicodeError, RecursionError) as exc:
        raise ValueError("材料文件不是有效 UTF-8 JSON。") from exc
    return validator(value)


class LocalWriteCommittedError(OSError):
    """The new bytes were committed, but cleanup failed. Read back before retrying."""

    def __init__(self, committed_sha256):
        self.committed_sha256 = committed_sha256
        super().__init__("内容已保存，但临时锁清理失败。请先回读核对摘要：" + committed_sha256)


class LocalWriteConflictError(ValueError):
    """The expected on-disk revision is no longer current."""


def write_local(path, value, *, validator=validate_job, expected_sha256=None, commit_guard=None):
    """Exclusive local writer + atomic replacement; mismatches preserve the old file.

    A leftover lock after process termination is deliberately not stolen. The
    caller must inspect it; original and staged bytes remain available to retry.
    """
    value = validator(value)
    data = encoded(value)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(path.name + ".lock")
    staged = None
    committed = False
    owned_lock = lock.open("x", encoding="utf-8")
    try:
        with owned_lock:
            if path.exists():
                before = read_local(path, validator=validator)
                if expected_sha256 != fingerprint(before):
                    raise LocalWriteConflictError("文件已存在或已变化，请回读后重试。")
            elif expected_sha256 is not None:
                raise LocalWriteConflictError("待更新文件已不存在。")
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", suffix=".tmp",
                                             delete=False) as stream:
                staged = Path(stream.name)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            read_local(staged, validator=validator)
            if commit_guard is not None:
                if commit_guard() is not True:
                    raise ValueError("保存页面或档案已失效。")
                # Guard callbacks must not conceal a changed on-disk revision.
                current = fingerprint(read_local(path, validator=validator)) if path.exists() else None
                if current != expected_sha256:
                    raise LocalWriteConflictError("文件已变化，未覆盖。")
            os.replace(staged, path)
            committed = True
    finally:
        try:
            if staged is not None and staged.exists():
                staged.unlink()
            lock.unlink()
        except OSError as exc:
            if committed:
                raise LocalWriteCommittedError(fingerprint(value)) from exc
            raise
    return fingerprint(value)
