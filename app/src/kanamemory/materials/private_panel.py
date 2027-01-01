"""Opt-in mountable private-material UI; no shared navigation or disk access."""
from __future__ import annotations

from copy import deepcopy

from .. import ui_components as u
from .private_session import validate_checkpoint
from .ui.pages import build_reader_page


def mount_private_material_panel(service, *, read_job, read_bytes, active, load_checkpoint,
                                 save_checkpoint, on_exit, enabled=False, import_preview=None):
    """Return None without any host calls unless explicitly enabled.

    load_checkpoint(pack_digest, sorted_entry_ids_or_None) returns a private
    checkpoint (None IDs means latest for that pack). save_checkpoint(expected,
    proposed, guard) must atomically check guard and CAS the exact private slot.
    All callbacks run synchronously on the owning UI thread, never in workers.
    import_preview is an existing service preview: bind its package/request and
    exact selection, with no checkpoint access until explicit confirmation.
    """
    if enabled is not True:
        return None
    return PrivateMaterialPanel(service, read_job=read_job, read_bytes=read_bytes, active=active,
                                load_checkpoint=load_checkpoint, save_checkpoint=save_checkpoint, on_exit=on_exit,
                                import_preview=import_preview)


class _InvalidDraft(ValueError):
    pass


def _draft_valid(value):
    return (isinstance(value, str) and len(value) <= 512
            and not any(ord(c) < 32 and c not in "\n\t" or 0xD800 <= ord(c) <= 0xDFFF for c in value))


class PrivateMaterialPanel:
    def __init__(self, service, *, read_job, read_bytes, active, load_checkpoint, save_checkpoint, on_exit,
                 import_preview=None):
        self.service, self._read_bytes, self._active = service, read_bytes, active
        self._read_job, self._raw_bytes = read_job, read_bytes
        self._preview_binding, self._preview = None, None
        if import_preview is not None:
            if (not isinstance(import_preview, dict) or
                    not isinstance(import_preview.get("entry_ids"), (list, tuple))):
                raise ValueError("请重新打开当前材料预览。")
            self._preview_binding = {key: deepcopy(import_preview.get(key))
                                     for key in ("pack_sha256", "request_id")}
            self._preview_binding["entry_ids"] = tuple(import_preview["entry_ids"])
        self._load, self._save, self._on_exit = load_checkpoint, save_checkpoint, on_exit
        self._closed, self._busy, self._generation = False, False, 0
        self._owner, self._session, self._view = None, None, None
        self._saved, self._undo, self._input, self._uncommitted_draft = None, None, None, None
        self._dirty, self._blocked, self._notice = False, False, ""
        self._saved_verified = False
        self.widget = u.col()
        if not self._alive():
            raise ValueError("材料页面已离开。")
        if self._preview_binding is not None:
            self._refresh_import_preview()
            self._read_bytes = self._import_bytes
            self._selected = set(self._preview_binding["entry_ids"])
            self._recent = None
            self._render()
            return
        self.offer = service.private_material_offer(read_job(), read_bytes(), limit=8, max_new_targets=2)
        recent = self._load(self.offer["pack_sha256"], None)
        if not self._alive():
            raise ValueError("材料页面已离开。")
        allowed = {row["entry_id"] for row in self.offer["choices"]}
        self._selected = {self.offer["choices"][0]["entry_id"]} if allowed else set()
        if recent is not None:
            recent = validate_checkpoint(recent)
            if recent["pack_sha256"] != self.offer["pack_sha256"]:
                raise ValueError("私有检查点不属于当前包。")
            if set(recent["entry_ids"]).issubset(allowed):
                self._selected = set(recent["entry_ids"])
            else:
                self._notice = "原选择暂不可用，原记录仍保留。"
        self._recent = recent
        self._render()

    def _refresh_import_preview(self):
        bound = self._preview_binding
        preview = self.service.preview_private_material_import(self._read_job, self._raw_bytes,
            bound["entry_ids"], active=self._alive)
        if (preview["pack_sha256"] != bound["pack_sha256"] or preview["request_id"] != bound["request_id"]
                or set(preview["entry_ids"]) != set(bound["entry_ids"])):
            raise ValueError("原预览已过期，请重新选择材料。")
        job = self._read_job()
        if not self._alive():
            raise ValueError("材料页面已离开。")
        data = self._raw_bytes()
        if not self._alive():
            raise ValueError("材料页面已离开。")
        from .private_session import make_offer
        offer = make_offer(job, data, self.service.recommend_private_material(job, limit=8, max_new_targets=2))
        if (not self._alive() or offer["pack_sha256"] != bound["pack_sha256"]
                or offer["request_id"] != bound["request_id"]):
            raise ValueError("原预览已过期，请重新选择材料。")
        self.offer, self._preview = offer, preview
        self._preview_ready = set(bound["entry_ids"]).issubset({r["entry_id"] for r in offer["choices"]})
        return job, data

    def _import_bytes(self):
        # A review/keep decision can change without replacing the exported file.
        from .production import fingerprint, validate_job
        if not self._alive():
            raise ValueError("材料页面已离开。")
        job = validate_job(self._read_job())
        if not self._alive() or fingerprint(job) != self.offer["job_sha256"]:
            raise ValueError("材料审校或保留决定已变化。")
        data = self._raw_bytes()
        if not self._alive():
            raise ValueError("材料页面已离开。")
        return data

    def _start_import(self):
        from .private_start import start_preview
        session, view, offer, saved = start_preview(self.service, self._refresh_import_preview,
            self._read_bytes, self._preview_binding["entry_ids"], load_checkpoint=self._load, active=self._alive)
        self._session, self._view, self.offer = session, view, offer
        self._uncommitted_draft = None
        self._saved, self._recent = deepcopy(saved), deepcopy(saved)
        self._selected, self._notice = set(self._preview_binding["entry_ids"]), ""
        self._dirty = session.checkpoint() != saved
        self._persist()

    def _cancel_import(self):
        payload = self.detach()
        self.widget.clear()
        self._on_exit(payload)

    def _alive(self, generation=None):
        active = bool(self._active())
        return active and not self._closed and (generation is None or generation == self._generation)

    def _button(self, caption, action, **style):
        generation = self._generation
        return u.button(caption, lambda w: self._run(generation, action), **style)

    def _run(self, generation, action):
        if self._busy or not self._alive(generation):
            return
        self._busy = True
        self._saved_verified = False
        try:
            self._stash_input()
            action()
        except _InvalidDraft:
            self._notice = "请将答案缩短至512字以内，并去掉不可用字符。"
        except (ValueError, OSError, KeyError):
            # Never put imported text, paths or storage exception details on screen.
            self._blocked = True
            self._notice = "材料或保存位置已变化；原记录未覆盖。"
        finally:
            self._busy = False
            if self._alive():
                self._render()

    def _open(self, selected, checkpoint=None):
        previous_owner = self._owner
        owner = object()
        self._owner = owner
        try:
            candidate = self.service.open_private_material_session(
                self._read_bytes, self.offer, selected,
                active=lambda: self._alive() and self._owner is owner, checkpoint=checkpoint)
        except Exception:
            self._owner = previous_owner
            raise
        if self._session is not None:
            self._session.close()
        self._session = candidate
        self._uncommitted_draft = None
        self._view = candidate.view()

    def _start(self, controls):
        selected = [cid for cid, control in controls if control.value]
        self._start_selected(selected)

    def _start_selected(self, selected):
        if not selected:
            self._notice = "请选择片段。"
            return
        self._selected = set(selected)
        saved = self._load(self.offer["pack_sha256"], tuple(sorted(selected)))
        if not self._alive():
            return
        self._open(selected, saved)
        self._saved, self._recent = deepcopy(saved), deepcopy(saved)
        self._selected, self._notice = set(selected), ""
        self._dirty = self._session.checkpoint() != saved
        self._persist()

    def _guard_save(self, generation, session, token):
        if not self._alive(generation) or self._session is not session or session.token != token:
            return False
        session.view()  # Re-read current package, courses and prerequisite evidence.
        return self._alive(generation) and self._session is session and session.token == token

    def _persist(self):
        session = self._session
        proposed = session.checkpoint()
        generation, token = self._generation, session.token
        def guard():
            return self._guard_save(generation, session, token)
        if not guard():
            return False
        self._dirty = True
        key = proposed["pack_sha256"], tuple(sorted(proposed["entry_ids"]))
        current = self._load(*key)
        if not guard():
            return False
        if current != proposed and current != self._saved:
            self._notice = "私有记录有另一份改动，未覆盖；本页草稿仍保留。"
            return False
        if current != proposed:
            try:
                self._save(deepcopy(self._saved), deepcopy(proposed), guard)
            except (ValueError, OSError):
                # A save may have committed before its response failed. Read back;
                # never replay the answer/move just to retry its persistence.
                pass
        if not guard():
            return False
        if self._load(*key) == proposed and guard():
            self._saved, self._dirty, self._notice = deepcopy(proposed), False, ""
            self._saved_verified = True
            return True
        self._notice = "尚未保存，草稿仍在本页。"
        return False

    def _stash_input(self):
        if self._input is not None and self._view["mode"] == "practice" and not self._view.get("checked"):
            field, token, qid = self._input
            if token == self._view["token"] and qid == self._view["exercise"]["id"]:
                self._uncommitted_draft = (self._session, qid, field.value) if field.value != self._view["draft"] else None

    def _capture_draft(self):
        self._stash_input()
        if self._uncommitted_draft is not None:
            session, qid, value = self._uncommitted_draft
            if session is self._session and qid == self._view.get("exercise", {}).get("id"):
                if not _draft_valid(value):
                    raise _InvalidDraft()
                self._view = session.answer(self._view["token"], draft=value)
                self._uncommitted_draft = None
                self._dirty = True

    def _act(self, operation):
        before = self.checkpoint_for_recovery()
        self._capture_draft()
        self._view = operation(self._session.token)
        after = self._session.checkpoint()
        if before != after:
            self._undo = before
        self._dirty = after != self._saved
        self._persist()

    def _check(self):
        value = self._input[0].value if self._input is not None else ""
        if not _draft_valid(value):
            self._notice = "请将答案缩短至512字以内，并去掉不可用字符。"
            return
        self._act(lambda token: self._session.answer(token, draft=value, submit=bool(value.strip()), reveal=not value.strip()))

    def _undo_last(self):
        if self._undo is None:
            return
        previous = deepcopy(self._undo)
        self._open(previous["entry_ids"], previous)
        self._undo = None
        self._dirty = previous != self._saved
        self._persist()

    def _mark(self, generation, offset):
        if self._busy or not self._alive(generation):
            raise ValueError("该阅读页已经离开。")
        self._run(generation, lambda: self._act(lambda token: self._session.reading(token, offset)))
        if self._dirty or self._blocked or not self._alive():
            raise ValueError("位置尚未保存，原记录仍保留。")

    def _retry_save(self):
        if self._session is None:
            if self._preview_binding is not None:
                self._start_import()
                self._blocked = False
                return
            selected = list(self._selected)
            saved = self._load(self.offer["pack_sha256"], tuple(sorted(selected)))
            self._open(selected, saved)
            self._saved = deepcopy(saved)
        self._view = self._session.view()
        self._blocked = False
        self._capture_draft()
        self._persist()

    def _leave(self):
        if self._session is not None:
            self._capture_draft()
            if not self._persist():
                return
        payload = self.detach()
        self._on_exit(payload)

    def _leave_unchanged(self):
        payload = self.detach()
        self._on_exit(payload)

    def checkpoint_for_recovery(self):
        if self._session is None:
            return None
        self._stash_input()
        result = self._session.checkpoint()
        if self._uncommitted_draft is not None:
            session, qid, value = self._uncommitted_draft
            if session is self._session and qid == result["exercise_id"]:
                row = result["answers"].setdefault(qid, {"text": "", "shown": False, "submitted": False, "done": False})
                if not row["submitted"] and _draft_valid(value):
                    row["text"] = value
        return result

    def _reader_active(self, generation):
        if self._busy or not self._alive(generation):
            return False
        try:
            self._session.view()
            return self._alive(generation)
        except (ValueError, OSError, KeyError):
            self._blocked = True
            self._notice = "材料已变化；原记录未覆盖。"
            self._render()
            return False

    def detach(self):
        """Host navigation hook: salvage a copy, invalidate callbacks, never save."""
        result = self.checkpoint_for_recovery()
        payload = {"checkpoint": result, "persisted": self._busy and self._saved_verified and result == self._saved,
                   "expected_checkpoint": deepcopy(self._saved)}
        if self._uncommitted_draft is not None:
            session, qid, value = self._uncommitted_draft
            if session is self._session:
                payload["uncommitted_input"] = {"exercise_id": qid, "text": value}
                # A verified checkpoint may predate a reentrant input edit.
                # In particular, invalid text cannot be overlaid onto result;
                # result == _saved does not mean this raw input was saved.
                payload["persisted"] = False
        if self._session is not None:
            self._session.close()
        self._closed, self._generation = True, self._generation + 1
        return payload

    def _capture_exit_draft(self):
        # _capture_draft advances the session token. Keep this same field
        # bound to it, so detach can recover edits made during storage callbacks.
        active_input = self._input
        if active_input is not None:
            field, token, qid = active_input
            if (token != self._view["token"] or qid != self._view["exercise"]["id"]
                    or self._view.get("checked")):
                return False
        self._capture_draft()
        if self._input is not active_input:
            return False
        if active_input is not None:
            self._input = field, self._view["token"], qid
        return True

    def flush_for_app_exit(self):
        """Verify the private slot, keeping this page editable if exit fails."""
        if self._busy or self._closed or self._blocked:
            return False
        self._busy = True
        try:
            if not self._alive():
                return False
            if self._session is None:
                return self._preview_binding is not None and self._input is None
            self._saved_verified = False
            if not self._capture_exit_draft():
                return False
            if not self._persist():
                return False
            self._stash_input()
            return self._saved_verified and self._uncommitted_draft is None
        except (ValueError, OSError, KeyError):
            return False
        finally:
            self._busy = False

    def suspend(self):
        """Host leave hook: best-effort private save, then always invalidate/scrub.

        Call before changing the host page/store when possible. A late hook
        only salvages an in-memory copy. It never invokes the routing callback.
        """
        owned = not self._busy
        if owned:
            self._busy, self._saved_verified = True, False
        try:
            if owned and not self._closed and self._alive() and self._session is not None:
                if self._capture_exit_draft():
                    self._persist()
        except (ValueError, OSError, KeyError):
            pass  # Keep the previous file and return this page's recovery copy.
        finally:
            result = self.detach()
            self.widget.clear()
            if owned:
                self._busy = False
        return result

    def _render(self):
        self._generation += 1
        self.widget.clear()
        generation = self._generation
        self._input = None
        if self._blocked:
            self.widget.add(u.label(self._notice, size=14), self._button("重新检查", self._retry_save),
                            self._button("退出并保留原记录", self._leave_unchanged, compact=True))
            return
        if self._session is None:
            if self._preview_binding is not None:
                self.widget.add(u.label("所选材料", size=20))
                meanings = {row["id"]: row["meaning"] for row in self._preview["mapped_targets"]}
                for entry in self._preview["entries"]:
                    self.widget.add(u.label(entry["segment"]["quote"], size=19, text_role="study"))
                    for mapping in entry["draft"]["mappings"]:
                        self.widget.add(u.label(mapping["quote"] + " · " + meanings[mapping["target_id"]],
                                                size=13, color=u.MUTED))
                if self._preview_ready:
                    self.widget.add(self._button("阅读／自查", self._start_import, primary=True))
                else:
                    self.widget.add(u.label("所选片段尚不符合当前先修要求。", size=14))
                self.widget.add(self._button("取消", self._cancel_import, compact=True))
                return
            controls = []
            self.widget.add(u.label("选择材料", size=20))
            for row in self.offer["choices"]:
                switch = u.toga.Switch("", value=row["entry_id"] in self._selected)
                controls.append((row["entry_id"], switch))
                self.widget.add(u.row(switch, u.label(row["preview"], size=19, text_role="study", flex=1)))
            if controls:
                self.widget.add(self._button("开始／继续", lambda: self._start(controls), primary=True))
            else:
                self.widget.add(u.label("暂无符合当前先修的已保留材料。", size=14))
            self.widget.add(self._button("返回", self._leave, compact=True))
        elif self._view["mode"] == "reading":
            reader = self._view["reader"]
            self.widget.add(self._button("材料自查", lambda: self._act(self._session.practice), compact=True))
            widgets = build_reader_page(reader.page, active=lambda: self._reader_active(generation),
                on_back=lambda w: self._run(generation, self._leave), on_mark=lambda offset: self._mark(generation, offset),
                on_speak=None, on_lookup=self.service.reader_dictionary, on_support=reader.support, clips=None,
                return_caption="保存并退出")
            self.widget.add(*widgets)
        elif self._view["mode"] == "practice":
            view, q = self._view, self._view["exercise"]
            self.widget.add(u.label(f"材料自查 · 剩 {view['remaining']} 处", size=13, color=u.MUTED),
                            u.label(q["before"] + "＿＿" + q["after"], size=22, text_role="study"))
            if not view.get("checked"):
                pending = self._uncommitted_draft[2] if self._uncommitted_draft and self._uncommitted_draft[:2] == (self._session, q["id"]) else view["draft"]
                field = u.toga.TextInput(value=pending, placeholder="可留空，直接核对原文",
                                         style=u.Pack(font_size=20, font_family=u.font_family("study")))
                u.use_answer_keyboard(field)
                self._input = field, view["token"], q["id"]
                self.widget.add(field, self._button("核对", self._check, primary=True))
            elif not view["revealed"]:
                if view["draft"]:
                    self.widget.add(u.label(view["draft"], size=20, text_role="study"))
                self.widget.add(self._button("再看原文", lambda: self._act(lambda t: self._session.answer(t, reveal=True)), compact=True))
            if view["revealed"]:
                if view["verdict"] == "matches_source":
                    self.widget.add(u.label("✓", size=20))
                elif view["verdict"] == "needs_review":
                    self.widget.add(u.label("≈  其他表达未判定", size=13, color=u.MUTED),
                                    u.label(view["draft"], size=15, text_role="study", color=u.MUTED))
                self.widget.add(u.label(view["answer"], size=22, text_role="study"),
                                u.label(view["hint"], size=13, color=u.MUTED))
            if view.get("checked"):
                self.widget.add(self._button("下一处", lambda: self._act(self._session.next_exercise), primary=True))
            self.widget.add(u.row(self._button("阅读", lambda: self._act(self._session.reading), compact=True),
                                  self._button("保存并退出", self._leave, compact=True)))
        else:
            self.widget.add(u.label("本组已核对", size=20),
                            self._button("阅读", lambda: self._act(self._session.reading)),
                            self._button("保存并退出", self._leave, primary=True))
        if self._undo is not None:
            self.widget.add(self._button("撤销上一步", self._undo_last, compact=True))
        if self._notice:
            self.widget.add(u.label(self._notice, size=13, color=u.MUTED))
        if self._dirty:
            self.widget.add(self._button("重试保存", self._retry_save, compact=True),
                            self._button("退出并保留原记录", self._leave_unchanged, compact=True))
