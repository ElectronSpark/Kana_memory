"""Small, local-only material jobs. Model proposals never write a learning record.

Every review and user decision binds one exact draft. A model review is a second
opinion, not a claim of dictionary verification or permission to enrol a lesson.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import re

from .transcript import validate_transcript

FORMAT = "kanamemory-material-job"
MAX_BYTES = 256_000
MAX_SEGMENTS = 8
MAX_TARGETS = 48


def encoded(value):
    try:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        raise ValueError("材料必须是有限、有效的 JSON。") from exc
    if len(raw) > MAX_BYTES:
        raise ValueError("请把材料拆成较小的批次。")
    return raw


def fingerprint(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def fields(value, names):
    if not isinstance(value, dict) or set(value) != set(names.split()):
        raise ValueError("材料字段不符合当前版本。")


def text(value, limit=1000):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in value)):
        raise ValueError("材料文字为空、过长或包含无效字符。")
    return value


def catalog_rows(catalog):
    if not isinstance(catalog, list) or not 1 <= len(catalog) <= MAX_TARGETS:
        raise ValueError("每批需要 1—48 个已有学习项。")
    seen = set()
    for row in catalog:
        fields(row, "id title meaning target_sha256")
        if not isinstance(row["target_sha256"], str) or re.fullmatch("[a-f0-9]{64}", row["target_sha256"]) is None:
            raise ValueError("目录缺少有效的课程修订指纹，请重新获取并审校。")
        for key in row:
            text(row[key], 256 if key == "id" else 1000)
        if row["id"] in seen:
            raise ValueError("学习项标识重复。")
        seen.add(row["id"])
    return deepcopy(catalog)


def mapped_catalog_sha256(row, catalog):
    """Retain the reviewed target revisions after unused request rows are trimmed."""
    used = {m["target_id"] for m in row["mappings"]}
    return fingerprint(sorted((c for c in catalog if c["id"] in used), key=lambda c: c["id"]))


def create_job(document, catalog, segment_ids):
    document = validate_transcript(document)
    catalog = catalog_rows(catalog)
    if (not isinstance(segment_ids, list) or not 1 <= len(segment_ids) <= MAX_SEGMENTS
            or any(not isinstance(sid, str) for sid in segment_ids)
            or len(set(segment_ids)) != len(segment_ids)):
        raise ValueError("每批请选择 1—8 个不同片段。")
    found = {s["id"]: s for s in document["segments"]}
    if any(sid not in found for sid in segment_ids):
        raise ValueError("片段不属于这份原稿。")
    request = {"schema_version": 1, "source_sha256": document["source_sha256"],
               "segments": [{"segment_id": f"s{i+1}", "source_segment_id": sid,
                             "quote": found[sid]["quote"]} for i, sid in enumerate(segment_ids)],
               "catalog": catalog}
    return {"format": FORMAT, "version": 2, "source": document, "request": request,
            "request_id": fingerprint(request), "response": None, "generator": None,
            "reviews": [], "decisions": []}


def restart_legacy_job(value, catalog):
    """One-way v1 recovery: keep source/selection, discard all old attestations."""
    encoded(value)
    fields(value, "format version source request request_id response generator reviews decisions")
    if value["format"] != FORMAT or type(value["version"]) is not int or value["version"] != 1:
        raise ValueError("仅支持从第 1 版候选任务重新开始审校。")
    old = value["request"]
    fields(old, "schema_version source_sha256 segments catalog")
    if not isinstance(old["catalog"], list) or not 1 <= len(old["catalog"]) <= MAX_TARGETS:
        raise ValueError("旧任务目录无效。")
    for row in old["catalog"]:
        fields(row, "id title meaning")
        for key in row:
            text(row[key], 256 if key == "id" else 1000)
    if not isinstance(old["segments"], list):
        raise ValueError("旧任务选段无效。")
    for row in old["segments"]:
        fields(row, "segment_id source_segment_id quote")
    new = create_job(value["source"], catalog, [s["source_segment_id"] for s in old["segments"]])
    if [r["id"] for r in old["catalog"]] != [r["id"] for r in new["request"]["catalog"]]:
        raise ValueError("请逐项保留旧任务的确切学习项；缺项不可猜测替换。")
    expected = {**new["request"], "catalog": old["catalog"]}
    if old != expected or value["request_id"] != fingerprint(expected):
        raise ValueError("旧任务原稿或选择绑定不一致，请保留原件并重新选段。")
    return new


def validate_response(request, response):
    fields(response, "schema_version rows")
    if type(response["schema_version"]) is not int or response["schema_version"] != 1:
        raise ValueError("不支持的模型回复版本。")
    rows = response["rows"]
    if not isinstance(rows, list) or len(rows) != len(request["segments"]):
        raise ValueError("模型必须逐片段返回结果，包括待核片段。")
    segments = {s["segment_id"]: s["quote"] for s in request["segments"]}
    targets = {c["id"] for c in request["catalog"]}
    seen = set()
    for row in rows:
        fields(row, "segment_id translation mappings uncertainties")
        sid = text(row["segment_id"], 16)
        if sid not in segments or sid in seen:
            raise ValueError("模型回复含未知或重复片段。")
        seen.add(sid)
        text(row["translation"])
        if not isinstance(row["uncertainties"], list) or len(row["uncertainties"]) > 8:
            raise ValueError("待核说明无效。")
        for note in row["uncertainties"]:
            text(note, 500)
        if not isinstance(row["mappings"], list) or len(row["mappings"]) > 8:
            raise ValueError("单句关联过多。")
        used = set()
        for mapping in row["mappings"]:
            fields(mapping, "target_id start end quote reading hint")
            target = text(mapping["target_id"], 256)
            a, b = mapping["start"], mapping["end"]
            if (target not in targets or type(a) is not int or type(b) is not int
                    or not 0 <= a < b <= len(segments[sid]) or segments[sid][a:b] != mapping["quote"]):
                raise ValueError("学习项或强调片段与原文不匹配。")
            if (target, a, b) in used:
                raise ValueError("同一关联重复。")
            used.add((target, a, b))
            text(mapping["quote"])
            text(mapping["hint"], 500)
            if (not isinstance(mapping["reading"], str) or len(mapping["reading"]) > 120
                    or (mapping["reading"] and not re.fullmatch(r"[ぁ-ゖァ-ヺー・ ]+", mapping["reading"]))):
                raise ValueError("片段读法只能是待核的假名，不接受模型猜测的调号。")
    return deepcopy(response)


def provenance(model, mode):
    text(model, 120)
    if mode not in ("subagent_simulation", "local_fixture", "human_review"):
        raise ValueError("当前生产线未启用真实 API。")
    return {"model": model, "mode": mode}


def independent_reviewer(origin, generator):
    # The simulation mechanism is not the reviewer's identity.
    return origin["model"].strip().casefold() != generator["model"].strip().casefold()


def stage_response(job, response, *, request_id, model, mode="subagent_simulation"):
    job = validate_job(job)
    if request_id != job["request_id"]:
        raise ValueError("回复属于其他原稿或知识项版本，请重新生成。")
    response = validate_response(job["request"], response)
    origin = provenance(model, mode)
    if mode == "human_review":
        raise ValueError("生成来源不能冒称人工审校。")
    if job["response"] is not None:
        if response == job["response"] and origin == job["generator"]:
            return job
        raise ValueError("已有草稿，修改须另建任务，保留原审校和取舍。")
    job.update(response=response, generator=origin)
    return validate_job(job)


def review_rows(job, review, *, request_id, response_sha256, model, mode="subagent_simulation"):
    job = validate_job(job)
    if (request_id != job["request_id"] or job["response"] is None
            or fingerprint(job["response"]) != response_sha256):
        raise ValueError("审校不属于当前草稿。")
    fields(review, "schema_version rows")
    if type(review["schema_version"]) is not int or review["schema_version"] != 1:
        raise ValueError("审校版本无效。")
    if not isinstance(review["rows"], list) or len(review["rows"]) > MAX_SEGMENTS:
        raise ValueError("审校行无效。")
    origin = provenance(model, mode)
    if not independent_reviewer(origin, job["generator"]):
        raise ValueError("请使用独立审校者，不能把生成者的自检当成独立审校。")
    drafts = {r["segment_id"]: r for r in job["response"]["rows"]}
    reviews = {r["segment_id"]: r for r in job["reviews"]}
    seen = set()
    for row in review["rows"]:
        fields(row, "segment_id status reason")
        sid = text(row["segment_id"], 16)
        if sid not in drafts or sid in seen or row["status"] not in ("pass", "uncertain", "reject"):
            raise ValueError("审校片段或状态无效。")
        seen.add(sid)
        text(row["reason"], 1000)
        updated = {**row, "request_id": job["request_id"], "draft_sha256": fingerprint(drafts[sid]),
                   "targets_sha256": mapped_catalog_sha256(drafts[sid], job["request"]["catalog"]), **origin}
        if reviews.get(sid) != updated:
            # A changed verdict invalidates the user's prior keep, never silently re-enrols it.
            job["decisions"] = [d for d in job["decisions"] if d["segment_id"] != sid]
        reviews[sid] = updated
    job["reviews"] = list(reviews.values())
    return validate_job(job)


def decide(job, segment_id, choice):
    job = validate_job(job)
    if choice not in ("keep", "discard") or job["response"] is None:
        raise ValueError("请选择保留或舍弃已有草稿。")
    row = next((r for r in job["response"]["rows"] if r["segment_id"] == segment_id), None)
    if row is None:
        raise ValueError("草稿不存在。")
    if choice == "keep" and not eligible(job, row):
        raise ValueError("片段仍待核，不能加入私用练习包。")
    job["decisions"] = [d for d in job["decisions"] if d["segment_id"] != segment_id]
    job["decisions"].append({"segment_id": segment_id, "request_id": job["request_id"],
                             "draft_sha256": fingerprint(row), "choice": choice})
    return validate_job(job)


def eligible(job, row):
    return bool(row["mappings"] and not row["uncertainties"] and any(
        r["segment_id"] == row["segment_id"] and r["draft_sha256"] == fingerprint(row)
        and r["status"] == "pass" for r in job["reviews"]))


def validate_job(value):
    encoded(value)
    fields(value, "format version source request request_id response generator reviews decisions")
    if value["format"] != FORMAT or type(value["version"]) is not int or value["version"] != 2:
        raise ValueError("不支持的生产任务版本。")
    request = value["request"]
    fields(request, "schema_version source_sha256 segments catalog")
    if (type(request["schema_version"]) is not int or request["schema_version"] != 1
            or not isinstance(request["segments"], list)):
        raise ValueError("任务片段无效。")
    for row in request["segments"]:
        fields(row, "segment_id source_segment_id quote")
    rebuilt = create_job(value["source"], request["catalog"],
                         [s["source_segment_id"] for s in request["segments"]])
    if request != rebuilt["request"] or value["request_id"] != rebuilt["request_id"]:
        raise ValueError("任务与原稿或目录已不一致。")
    if value["response"] is None:
        if value["generator"] is not None or value["reviews"] != [] or value["decisions"] != []:
            raise ValueError("空草稿不能携带审校或取舍。")
        return deepcopy(value)
    validate_response(request, value["response"])
    fields(value["generator"], "model mode")
    provenance(**value["generator"])
    if value["generator"]["mode"] == "human_review":
        raise ValueError("生成来源无效。")
    drafts = {r["segment_id"]: r for r in value["response"]["rows"]}
    for name in ("reviews", "decisions"):
        rows = value[name]
        if not isinstance(rows, list) or len(rows) > len(drafts):
            raise ValueError("审校或取舍条目无效。")
        seen = set()
        for row in rows:
            fields(row, "segment_id request_id draft_sha256 targets_sha256 status reason model mode" if name == "reviews"
                   else "segment_id request_id draft_sha256 choice")
            sid = text(row["segment_id"], 16)
            if (sid in seen or sid not in drafts or row["request_id"] != value["request_id"]
                    or row["draft_sha256"] != fingerprint(drafts[sid])):
                raise ValueError("审校或取舍与草稿不匹配。")
            seen.add(sid)
            if name == "reviews":
                if row["targets_sha256"] != mapped_catalog_sha256(drafts[sid], request["catalog"]):
                    raise ValueError("审校所依据的课程修订已变化。")
                origin = provenance(row["model"], row["mode"])
                if not independent_reviewer(origin, value["generator"]) or row["status"] not in ("pass", "uncertain", "reject"):
                    raise ValueError("独立审校来源或结论无效。")
                text(row["reason"])
            elif (row["choice"] not in ("keep", "discard")
                  or (row["choice"] == "keep" and not eligible(value, drafts[sid]))):
                raise ValueError("不能保留未通过审校的片段。")
    return deepcopy(value)
