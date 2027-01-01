"""Host-callable, local private-pack visits; never formal learning evidence."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import re
from uuid import uuid4
from threading import get_ident

from .catalog_snapshot import current_catalog
from .local_pack import build_pack, check_recall, decode_local, exercises, reading_page, validate_pack
from .pack_reader import PrivatePackReader
from .production import encoded, fields, fingerprint, text, validate_job


def make_offer(job, data, recommendation):
    """Suggestions never keep a row; accept only the user's already-kept pack."""
    job = validate_job(job)
    pack = decode_local(data, validator=validate_pack)
    if pack != build_pack(job, title=pack["payload"]["title"]):
        raise ValueError("学习包与当前审校和保留决定不一致，请重新打开。")
    entries = {e["draft"]["segment_id"]: e for e in pack["payload"]["entries"]}
    choices = []
    for row in recommendation["recommendations"]:
        entry = entries.get(row["segment_id"])
        if entry is not None:
            choices.append({"entry_id": entry["id"], "segment_id": row["segment_id"],
                            "preview": entry["segment"]["quote"], "target_ids": list(row["target_ids"])})
    return {"version": 1, "pack_sha256": pack["sha256"], "request_id": pack["payload"]["request_id"],
            "job_sha256": fingerprint(job), "choices": choices}


def validate_checkpoint(value):
    """Private host-owned data; not a learner backup setting or a grade log."""
    encoded(value)
    fields(value, "version pack_sha256 entry_ids mode reading_offset exercise_id answers")
    if (type(value["version"]) is not int or value["version"] != 1
            or not isinstance(value["pack_sha256"], str)
            or re.fullmatch("[a-f0-9]{64}", value["pack_sha256"]) is None
            or not isinstance(value["entry_ids"], list) or not 1 <= len(value["entry_ids"]) <= 8
            or any(not isinstance(x, str) or re.fullmatch("[a-f0-9]{64}", x) is None for x in value["entry_ids"])
            or len(set(value["entry_ids"])) != len(value["entry_ids"])
            or value["mode"] not in ("reading", "practice", "finished")
            or type(value["reading_offset"]) is not int or not 0 <= value["reading_offset"] <= 4008
            or not isinstance(value["exercise_id"], str) or len(value["exercise_id"]) > 80
            or not isinstance(value["answers"], dict) or len(value["answers"]) > 64):
        raise ValueError("私用材料检查点无效。")
    for qid, answer in value["answers"].items():
        text(qid, 80)
        fields(answer, "text shown submitted done")
        if (not isinstance(answer["text"], str) or len(answer["text"]) > 512
                or any(ord(c) < 32 and c not in "\n\t" or 0xD800 <= ord(c) <= 0xDFFF for c in answer["text"])
                or any(type(answer[k]) is not bool for k in ("shown", "submitted", "done"))
                or answer["submitted"] and not answer["text"].strip()
                or answer["done"] and not (answer["shown"] or answer["submitted"])):
            raise ValueError("私用材料作答草稿无效。")
    return deepcopy(value)


class PrivateMaterialSession:
    """Revalidate immutable source bytes and current courses at every action.

    The host binds active() to its page/profile and read_bytes() to the current
    local document. All state is returned as a checkpoint, never written here.
    """
    def __init__(self, read_bytes, offer, selected_ids, *, active, eligibility, lookup=None, checkpoint=None):
        if not all(callable(x) for x in (read_bytes, active, eligibility)):
            raise ValueError("私用材料需要当前文件和页面绑定。")
        encoded(offer)
        fields(offer, "version pack_sha256 request_id job_sha256 choices")
        if (type(offer["version"]) is not int or offer["version"] != 1
                or not isinstance(offer["choices"], list) or len(offer["choices"]) > 8
                or not isinstance(selected_ids, (list, tuple)) or not 1 <= len(selected_ids) <= 8
                or any(not isinstance(x, str) for x in selected_ids) or len(set(selected_ids)) != len(selected_ids)):
            raise ValueError("请选择本次推荐中的片段。")
        self._read_bytes, self._active, self._eligibility, self._lookup = read_bytes, active, eligibility, lookup
        self._offer = deepcopy(offer)
        self._selected = tuple(selected_ids)
        self._closed, self._epoch, self._serial = False, uuid4().hex, 0
        self._owner_thread, self._visible_answers = get_ident(), set()
        pack, page, questions = self._current()
        selected = [e["id"] for e in pack["payload"]["entries"]]
        self._state = {"version": 1, "pack_sha256": offer["pack_sha256"], "entry_ids": selected,
                       "mode": "reading", "reading_offset": page.lines[0].start,
                       "exercise_id": questions[0]["id"], "answers": {}}
        if checkpoint is not None:
            saved = validate_checkpoint(checkpoint)
            ids = {q["id"] for q in questions}
            if (saved["pack_sha256"] != offer["pack_sha256"] or saved["entry_ids"] != selected
                    or saved["reading_offset"] not in {line.start for line in page.lines}
                    or saved["exercise_id"] not in ids or set(saved["answers"]) - ids
                    or saved["mode"] == "finished" and not all(saved["answers"].get(qid, {}).get("done") for qid in ids)):
                raise ValueError("检查点属于其他包、选择或位置，请保留原件后重新选择。")
            self._state = saved

    def _assert_owner(self):
        if get_ident() != self._owner_thread:
            raise ValueError("材料会话操作须在创建它的界面线程执行。")

    def _assert_live(self, token):
        self._assert_owner()
        active = bool(self._active())
        if self._closed or not active:
            raise ValueError("材料页面已关闭或切换档案，请重新打开。")
        if token != self.token:
            raise ValueError("这是上一页的操作，请使用当前页面。")

    def _current(self):
        token = self.token
        self._assert_live(token)
        try:
            data = self._read_bytes()
        except OSError as exc:
            raise ValueError("私用包暂不可读；已保留本次检查点。") from exc
        pack = decode_local(data, validator=validate_pack)
        p = pack["payload"]
        if pack["sha256"] != self._offer["pack_sha256"] or p["request_id"] != self._offer["request_id"]:
            raise ValueError("私用包已变化，请保留检查点并重新选择。")
        entries = {e["id"]: e for e in p["entries"]}
        allowed = set()
        for choice in self._offer["choices"]:
            fields(choice, "entry_id segment_id preview target_ids")
            entry = entries.get(choice["entry_id"])
            if (entry is None or choice["segment_id"] != entry["draft"]["segment_id"]
                    or choice["preview"] != entry["segment"]["quote"]
                    or choice["target_ids"] != sorted({m["target_id"] for m in entry["draft"]["mappings"]})
                    or choice["entry_id"] in allowed):
                raise ValueError("选材建议与私用包不一致。")
            allowed.add(choice["entry_id"])
        if not set(self._selected).issubset(allowed):
            raise ValueError("所选片段不在当前建议中。")
        catalog = current_catalog([c["id"] for c in p["catalog"]], lookup=self._lookup)
        validate_pack(pack, catalog=catalog)
        # Work on a new scoped package, retaining source order and exact entry IDs.
        p["entries"] = [e for e in p["entries"] if e["id"] in self._selected]
        targets = {m["target_id"] for e in p["entries"] for m in e["draft"]["mappings"]}
        if not self._eligibility(sorted(targets)):
            raise ValueError("当前先修证据不足或已变化，请返回重新选材。")
        p["catalog"] = [c for c in p["catalog"] if c["id"] in targets]
        pack["sha256"] = fingerprint(p)
        page, questions = reading_page(pack, catalog=catalog), exercises(pack, catalog=catalog)
        self._assert_live(token)
        return pack, page, questions

    def _guard(self, token):
        if token != self.token:
            raise ValueError("这是上一页的操作，请使用当前页面。")
        current = self._current()
        self._assert_live(token)
        return current

    @property
    def token(self):
        return f"{self._epoch}:{self._serial}"

    def _render(self, current):
        pack, page, questions = current
        state = self._state
        index = next(i for i, line in enumerate(page.lines) if line.start == state["reading_offset"])
        remaining = sum(not state["answers"].get(q["id"], {}).get("done") for q in questions)
        view = {"token": self.token, "mode": state["mode"], "remaining": remaining,
                "total": len(questions), "evidence_kind": "material_contact_only", "scheduling_weight": 0}
        if state["mode"] == "reading":
            view["reader"] = PrivatePackReader(pack["payload"]["title"], replace(page, initial=index), deepcopy(pack))
        elif state["mode"] == "practice":
            q = next(q for q in questions if q["id"] == state["exercise_id"])
            row = state["answers"].get(q["id"], {})
            view["exercise"] = {k: q[k] for k in ("id", "kind", "before", "after")}
            view["draft"] = row.get("text", "")
            view["checked"] = bool(row.get("shown") or row.get("submitted"))
            view["revealed"] = q["id"] in self._visible_answers
            if view["revealed"]:
                view["answer"] = q["answer"]
                view["reading"] = q["reading_after_reveal"]
                view["hint"] = q["hint_after_reveal"]
                view["verdict"] = check_recall(q, row["text"]) if row.get("submitted") else "revealed"
        return view

    def view(self):
        return self._render(self._current())

    def _changed(self, current):
        self._serial += 1
        return self._render(current)

    def reading(self, token, offset=None):
        current = self._guard(token)
        if offset is not None:
            if type(offset) is not int or offset not in {line.start for line in current[1].lines}:
                raise ValueError("阅读位置不属于当前选择。")
            self._state["reading_offset"] = offset
        self._state["mode"] = "reading"
        return self._changed(current)

    def practice(self, token):
        current = self._guard(token)
        self._state["mode"] = "practice"
        return self._changed(current)

    def answer(self, token, *, draft=None, submit=False, reveal=False):
        current = self._guard(token)
        if self._state["mode"] != "practice" or type(submit) is not bool or type(reveal) is not bool:
            raise ValueError("请先打开材料自查。")
        qid = self._state["exercise_id"]
        row = deepcopy(self._state["answers"].get(qid, {"text": "", "shown": False, "submitted": False, "done": False}))
        if row["submitted"] or row["done"]:
            if reveal and draft is None and not submit:
                self._visible_answers.add(qid)
                return self._changed(current)
            raise ValueError("此处已核对；重练请明确重新开始这一处。")
        if draft is not None:
            row["text"] = draft
        row["submitted"], row["shown"] = submit, row["shown"] or reveal
        proposed = deepcopy(self._state)
        proposed["answers"][qid] = row
        self._state = validate_checkpoint(proposed)
        if submit or reveal:
            self._visible_answers.add(qid)
        return self._changed(current)

    def next_exercise(self, token):
        current = self._guard(token)
        qid = self._state["exercise_id"]
        row = self._state["answers"].get(qid, {})
        if self._state["mode"] != "practice" or not (row.get("shown") or row.get("submitted")):
            raise ValueError("先核对这一处，再继续。")
        row["done"] = True
        pending = [q["id"] for q in current[2] if not self._state["answers"].get(q["id"], {}).get("done")]
        if pending:
            self._state["exercise_id"] = pending[0]
        else:
            self._state["mode"] = "finished"
        return self._changed(current)

    def retry(self, token):
        current = self._guard(token)
        self._state["answers"].pop(self._state["exercise_id"], None)
        self._visible_answers.discard(self._state["exercise_id"])
        self._state["mode"] = "practice"
        return self._changed(current)

    def checkpoint(self):
        # Also available after a changed source: salvage, never silently rebind it.
        self._assert_owner()
        return deepcopy(self._state)

    def close(self):
        self._assert_owner()
        self._closed = True
        return self.checkpoint()
