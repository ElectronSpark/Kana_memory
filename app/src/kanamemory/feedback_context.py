"""Read-only, versioned evidence for a page report, not a learner backup.

The tree describes attached widgets (including content below the viewport).
Semantic fragments preserve the exact plans and corpus revisions used to build
them. Hidden solutions belong only to the maintenance payload, never the UI
preview. This module deliberately has no dependency on Toga or Android at import.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import fields, is_dataclass
from datetime import datetime, timezone
from hashlib import sha256
from math import isfinite
import json
import re
from pathlib import PurePath

from .arrangement.services.preferences import KEYS as ARRANGEMENT_KEYS

FORMAT = "kanamemory-feedback-context"
VERSION = 1
MAX_WIDGETS = 12000
MAX_DEPTH = 48
MAX_TEXT_BYTES = 4 * 1024 * 1024
MAX_STRING_BYTES = 128 * 1024
MAX_CONTAINER_ITEMS = 2000
MAX_VALUES = 60000
MAX_TARGETS = 200
MAX_WARNINGS = 200

_MISSING = object()
_SECRET_KEYS = frozenset({"apikey", "password", "secret", "authorization", "credential",
    "credentials", "accesstoken", "refreshtoken", "bearertoken", "clientsecret", "privatekey"})
_SECRET_TEXT = re.compile(r"\b(?:sk-(?:proj-)?[A-Za-z0-9_-]{12,}|Bearer\s+[A-Za-z0-9_.-]{12,})\b")
_SENSITIVE_LABEL = re.compile(r"api[ _-]?key|password|密钥|密码|访问令牌", re.I)
_STYLE_FIELDS = ("font_family", "font_size", "font_weight", "font_style", "color",
    "background_color", "width", "height", "flex", "padding", "padding_top", "padding_bottom",
    "padding_left", "padding_right", "margin", "margin_top", "margin_bottom", "margin_left",
    "margin_right", "direction", "align_items", "text_align", "visibility", "display")
_SETTING_KEYS = ("practice_preferences", "practice_queue_kinds", "word_drill_preferences",
    "learning_preferences_v1", "prompt_display_v1", "pitch_display_v1", "answer_input_preferences_v1",
    "intro_batch_size_v1", *ARRANGEMENT_KEYS)
_QUESTION_PAGES = frozenset({"question", "word_question", "ink_question", "feedback", "kana_introduction"})
_SESSION_PAGES = _QUESTION_PAGES | {"session_wait", "session_done", "kana_intro_wait", "dependency_wait"}
_LEARNING_QUESTION_PAGES = frozenset({"learning_question", "learning_feedback", "learning_feedback_detail"})


def canonical_json(value):
    """Portable UTF-8 hash input; callers must exclude the outer sha256 field."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def context_sha256(context):
    """Refresh after adding screenshot metadata, without hashing its own hash."""
    return sha256(canonical_json({key: value for key, value in context.items() if key != "sha256"}).encode("utf-8")).hexdigest()


def _secret_key(key):
    compact = re.sub(r"[^a-z]", "", str(key).lower())
    return compact in _SECRET_KEYS or compact.endswith("apikey") or compact.endswith("password")


class _Capture:
    def __init__(self):
        self.warnings = []
        self.redactions = []
        self.redaction_count = 0
        self.warning_count = 0
        self.text_bytes = 0
        self.values = 0
        self.widget_count = 0
        self.fragments = []
        self.seen_widgets = {}

    def warn(self, path, reason, **detail):
        self.warning_count += 1
        if len(self.warnings) < MAX_WARNINGS:
            self.warnings.append({"path": path, "reason": reason, **detail})

    def redact(self, path):
        self.redaction_count += 1
        if len(self.redactions) < MAX_WARNINGS:
            self.redactions.append(path)
        return "[redacted]"

    def attr(self, obj, key, path, default=None):
        if obj is None:
            return default
        try:
            return getattr(obj, key, default)
        except Exception as exc:
            self.warn(path, "attribute_unavailable", error_type=type(exc).__name__)
            return default

    def text_value(self, value, path):
        """Flatten Android styled text, never an arbitrary object's repr.

        TextView.getText() can yield SpannedString/Editable after typography
        spans were applied. Check the actual Java interface before converting;
        the source widget and its spans must remain untouched.
        """
        if value is None or isinstance(value, (str, bool, int, float)):
            return value
        try:
            from java import jclass
        except ImportError:
            return value
        try:
            if isinstance(value, jclass("java.lang.CharSequence")):
                return str(value)
        except Exception as exc:
            self.warn(path, "native_text_unavailable", error_type=type(exc).__name__)
        return value

    def copy(self, value, path, depth=0, ancestors=None):
        self.values += 1
        if self.values > MAX_VALUES:
            self.warn(path, "value_limit", limit=MAX_VALUES)
            return {"capture_omitted": "value_limit"}
        if depth > MAX_DEPTH:
            self.warn(path, "depth_limit", limit=MAX_DEPTH)
            return {"capture_omitted": "depth_limit"}
        if value is None or type(value) in (bool, int):
            return value
        if isinstance(value, float):
            if isfinite(value):
                return value
            self.warn(path, "non_finite_number")
            return None
        if isinstance(value, str):
            if _SECRET_TEXT.search(value):
                value = _SECRET_TEXT.sub("[redacted]", value)
                self.redact(path)
            raw = value.encode("utf-8", errors="replace")
            limit = min(MAX_STRING_BYTES, max(0, MAX_TEXT_BYTES - self.text_bytes))
            if len(raw) > limit:
                self.warn(path, "text_limit", original_bytes=len(raw), captured_bytes=limit)
                value = raw[:limit].decode("utf-8", errors="ignore")
                raw = value.encode("utf-8")
            self.text_bytes += len(raw)
            return value
        ancestors = set() if ancestors is None else ancestors
        if id(value) in ancestors:
            self.warn(path, "data_cycle")
            return {"capture_omitted": "data_cycle"}
        ancestors = ancestors | {id(value)}
        if is_dataclass(value) and not isinstance(value, type):
            value = {field.name: getattr(value, field.name) for field in fields(value)}
        if isinstance(value, Mapping):
            result = {}
            for index, (key, item) in enumerate(value.items()):
                if index >= MAX_CONTAINER_ITEMS or self.values > MAX_VALUES:
                    self.warn(path, "container_limit", original_items=len(value), captured_items=index)
                    break
                if not isinstance(key, (str, int, float, bool)):
                    self.warn(path, "unsupported_key", type=type(key).__name__)
                    continue
                key = self.copy(str(key), path + "/<key>", depth + 1, ancestors)
                if not isinstance(key, str):
                    break
                child_path = path + "/" + str(key)
                result[key] = self.redact(child_path) if _secret_key(key) else self.copy(item, child_path, depth + 1, ancestors)
            return result
        if isinstance(value, (list, tuple, set, frozenset)):
            values = value
            if isinstance(value, (set, frozenset)):
                # The only app sets captured are simple identifiers/indices.
                values = sorted(value, key=lambda x: (type(x).__name__, str(x) if isinstance(x, (str, int)) else ""))
            result = []
            for index, item in enumerate(values):
                if index >= MAX_CONTAINER_ITEMS or self.values > MAX_VALUES:
                    self.warn(path, "container_limit", original_items=len(value), captured_items=index)
                    break
                result.append(self.copy(item, f"{path}/{index}", depth + 1, ancestors))
            return result
        self.warn(path, "unsupported_type", type=type(value).__name__)
        return {"capture_omitted": "unsupported_type", "type": type(value).__name__}

    def read(self, obj, method, path, *args):
        fn = self.attr(obj, method, path, None)
        if not callable(fn):
            self.warn(path, "read_method_unavailable", method=method)
            return None
        try:
            return fn(*args)
        except Exception as exc:
            self.warn(path, "read_failed", error_type=type(exc).__name__)
            return None

    def native(self, widget, path):
        impl = self.attr(widget, "_impl", path + "/native")
        native = self.attr(impl, "native", path + "/native")
        if native is None:
            return {"visibility_known": False, "viewport_visible": None}
        result = {"visibility_known": False, "viewport_visible": None}
        for name, method in (("visibility_code", "getVisibility"), ("shown", "isShown"),
                ("x", "getX"), ("y", "getY"), ("width", "getWidth"), ("height", "getHeight"),
                ("scroll_x", "getScrollX"), ("scroll_y", "getScrollY")):
            fn = self.attr(native, method, path + "/native/" + name)
            if callable(fn):
                try:
                    value = fn()
                    if isinstance(value, (int, float, bool)):
                        result[name] = self.copy(value, path + "/native/" + name)
                except Exception as exc:
                    self.warn(path + "/native/" + name, "native_measurement_unavailable", error_type=type(exc).__name__)
        if "visibility_code" in result:
            result["visibility_known"] = True
            result["visible"] = result["visibility_code"] == 0
        fn = self.attr(native, "getGlobalVisibleRect", path + "/native/viewport")
        if callable(fn):
            try:
                from java import jclass
                rect = jclass("android.graphics.Rect")()
                result["viewport_visible"] = bool(fn(rect))
                result["visible_bounds_px"] = [int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)]
            except ImportError:
                pass  # Non-Android fake/native backends have no global Rect.
            except Exception as exc:
                self.warn(path + "/native/viewport", "native_measurement_unavailable", error_type=type(exc).__name__)
        return result

    def native_tree(self, frame, legacy_root):
        """Capture only painted properties. IDs, callback tables and closed choices are private."""
        header = [{"kind": "button", "text": "‹"}] if frame.get("back") else []
        header += [{"kind": "text", "text": frame["title"]}]
        if frame.get("subtitle"):
            header.append({"kind": "text", "text": frame["subtitle"]})
        header.append({"kind": "button", "text": "反馈"})
        sections = (("overlay", frame["overlay"]),) if frame.get("overlay") else (
            ("header", header), ("body", frame["body"]), ("dock", frame["dock"]),
            ("tabs", [dict(tab, kind="tab") for tab in frame["tabs"]]),
        )
        root = self._display_node({"kind": "AndroidPage", "children": [
            {"kind": name, "children": children} for name, children in sections if children
        ]}, "root", 0)
        # The hidden desktop-compatible tree owns the evidence fragments and draft
        # bindings. Keep its paths resolvable without showing it in the preview.
        if legacy_root is not None:
            root.setdefault("children", []).append(
                self.widget(legacy_root, "root/legacy", depth=1, parent_visible=False))
        return root

    def _display_node(self, spec, path, depth):
        self.widget_count += 1
        kind = spec.get("kind", "unknown")
        node = {"path": path, "type": kind, "attached": True, "visible": True}
        if spec.get("sensitive") or spec.get("password") or _SENSITIVE_LABEL.search(spec.get("hint") or ""):
            node["text"] = self.redact(path + "/text")
            return node
        for name in ("text", "title", "subtitle", "reading", "meaning", "status", "hint",
                     "enabled", "readonly", "checked", "mixed", "selected", "multiline"):
            value = spec.get(name)
            if isinstance(value, (str, bool)):
                node[name] = self.copy(value, path + "/" + name)
        if kind == "progress":
            for name in ("value", "max"):
                node[name] = self.copy(spec.get(name), path + "/" + name)
        if kind == "study_choices":
            return node  # Only the selected title is visible until the Android dialog opens.
        children = [*spec.get("header", ()), *spec.get("children", ())]
        if kind == "study_navigation":
            children.append(spec["action"])
        for index, child in enumerate(children):
            if self.widget_count >= MAX_WIDGETS or depth >= MAX_DEPTH or self.values >= MAX_VALUES:
                self.warn(path, "widget_children_omitted", remaining_children=len(children) - index)
                break
            node.setdefault("children", []).append(self._display_node(child, f"{path}/{index}", depth + 1))
        return node

    def widget(self, widget, path="root", depth=0, parent_visible=True):
        if widget is None:
            self.warn(path, "missing_widget")
            return None
        if id(widget) in self.seen_widgets:
            self.warn(path, "repeated_widget", first_path=self.seen_widgets[id(widget)])
            return {"path": path, "reference_path": self.seen_widgets[id(widget)]}
        if self.widget_count >= MAX_WIDGETS or depth > MAX_DEPTH:
            self.warn(path, "widget_limit", max_widgets=MAX_WIDGETS, max_depth=MAX_DEPTH)
            return {"path": path, "capture_omitted": "widget_limit"}
        self.seen_widgets[id(widget)] = path
        self.widget_count += 1
        node = {"path": path, "type": type(widget).__name__, "attached": True}
        placeholder = self.text_value(self.attr(widget, "placeholder", path + "/placeholder", ""), path + "/placeholder")
        sensitive = ("password" in type(widget).__name__.lower()
            or self.attr(widget, "_feedback_sensitive", path + "/sensitive", False) is True
            or isinstance(placeholder, str) and bool(_SENSITIVE_LABEL.search(placeholder)))
        for name in ("text", "value", "placeholder", "enabled", "readonly", "multiline"):
            value = self.attr(widget, name, path + "/" + name, _MISSING)
            if value is not _MISSING:
                if name in {"text", "value", "placeholder"}:
                    value = self.text_value(value, path + "/" + name)
                node[name] = self.redact(path + "/" + name) if sensitive and name in {"value", "text"} else self.copy(value, path + "/" + name)
        options = self.attr(widget, "items", path + "/items", _MISSING)
        if options is not _MISSING and options is not None:
            try:
                values = []
                for index, option in enumerate(options):
                    if index >= MAX_CONTAINER_ITEMS:
                        self.warn(path + "/items", "option_limit", limit=MAX_CONTAINER_ITEMS)
                        break
                    if type(option).__module__.startswith("toga.sources"):
                        option = self.attr(option, "value", path + "/items/" + str(index))
                    values.append(option)
                node["items"] = self.redact(path + "/items") if sensitive else self.copy(values, path + "/items")
            except Exception as exc:
                self.warn(path + "/items", "options_unavailable", error_type=type(exc).__name__)
        for name in ("_text_role", "_study_ranges"):
            value = self.attr(widget, name, path + "/" + name, _MISSING)
            if value is not _MISSING:
                node[name.removeprefix("_")] = self.copy(value, path + "/" + name)
        image = self.attr(widget, "image", path + "/image")
        image_path = self.attr(image, "path", path + "/image/path")
        if isinstance(image_path, (str, PurePath)):
            # App resource identities are useful; local user's folder names are
            # not. Never read or export an unrelated image file here.
            normalized = str(image_path).replace("\\", "/")
            if "/resources/" in normalized:
                node["image_asset"] = self.copy("resources/" + normalized.split("/resources/", 1)[1], path + "/image_asset")
            else:
                node["image_asset"] = {"filename": self.copy(normalized.rsplit("/", 1)[-1], path + "/image_asset"), "path_redacted": True}
        style = self.attr(widget, "style", path + "/style")
        styles = {}
        # Pack's old padding names are margin aliases, not CSS insets. Preserve
        # export keys without triggering deprecated getters. Other style objects
        # and dictionaries keep their own padding semantics; no Toga import.
        pack = any(cls.__module__ == "toga.style.pack" and cls.__name__ == "Pack"
                   for cls in type(style).__mro__)
        for name in _STYLE_FIELDS:
            attribute = name.replace("padding", "margin", 1) if pack and name.startswith("padding") else name
            value = style.get(name, _MISSING) if isinstance(style, Mapping) else self.attr(style, attribute, path + "/style/" + name, _MISSING)
            if value is _MISSING or value is None:
                continue
            if not isinstance(value, (str, bool, int, float, list, tuple)):
                # Pack's immutable Color/constant values have a stable display
                # representation. Arbitrary application objects do not.
                if type(value).__module__.startswith(("travertino", "toga")):
                    value = str(value)
                else:
                    continue
            styles[name] = self.copy(value, path + "/style/" + name)
        if styles:
            node["style"] = styles
        node["native"] = self.native(widget, path)
        visible = parent_visible and node["native"].get("visible", True) and styles.get("visibility") != "hidden" and styles.get("display") != "none"
        node["visible"] = visible
        fragment = self.attr(widget, "_feedback_fragment", path + "/fragment")
        if fragment is not None:
            data = self.copy(fragment, f"fragments/{len(self.fragments)}/data")
            node["fragment_index"] = len(self.fragments)
            self.fragments.append({"widget_path": path, "visible": visible, "data": data,
                "sha256": sha256(canonical_json(data).encode("utf-8")).hexdigest()})
        # Compatible with previously constructed views when a report is opened
        # during an in-process upgrade or a standalone view test.
        elif self.attr(widget, "_lesson_view", path + "/plan") is not None or self.attr(widget, "_prompt_support", path + "/plan") is not None:
            data = self.copy({"kind": "render_plan", "lesson": self.attr(widget, "_lesson_view", path),
                "prompt": self.attr(widget, "_prompt_support", path)}, f"fragments/{len(self.fragments)}/data")
            node["fragment_index"] = len(self.fragments)
            self.fragments.append({"widget_path": path, "visible": visible, "data": data,
                "sha256": sha256(canonical_json(data).encode("utf-8")).hexdigest()})
        children = self.attr(widget, "children", path + "/children", ())
        try:
            children = list(children or ())
        except Exception as exc:
            self.warn(path, "children_unavailable", error_type=type(exc).__name__)
            children = []
        content = self.attr(widget, "content", path + "/content")
        if content is not None and all(content is not child for child in children):
            children.append(content)
        if children:
            node["children"] = []
            for index, child in enumerate(children):
                if self.widget_count >= MAX_WIDGETS:
                    self.warn(path, "widget_children_omitted", remaining_children=len(children) - index)
                    break
                node["children"].append(self.widget(child, f"{path}/{index}", depth + 1, visible))
        return node


def _question_record(value):
    if isinstance(value, Mapping):
        return dict(value)
    if is_dataclass(value):
        return {field.name: getattr(value, field.name) for field in fields(value)}
    return None


def _question_capture(c, question, path):
    record = _question_record(question)
    if record is None:
        c.warn(path, "question_snapshot_unavailable")
        return {}
    from .answer_policy.source import question_row
    row = question_row(record)  # the answer overlay row the judge reads for this question (design 03), if any
    hidden = {key: record.pop(key) for key in ("answer", "accepted_answers", "alternative_answers",
        "known_wrong", "feedback", "explanation", "guide", "audio_text", "optional_audio_text", "support") if key in record}
    if row is not None:
        hidden["answer_overlay"] = dict(row)
    # Metadata may carry a kana answer or generated canonical ordering. It is
    # evidence for maintainers, not part of the public question prompt preview.
    if "metadata" in record:
        hidden["metadata"] = record.pop("metadata")
    return {"question": c.copy(record, path + "/question"),
        "maintainer_only": {"not_ui_content": True, "hidden_solution_and_metadata": c.copy(hidden, path + "/maintainer_only")}}


def _walk_ids(value, ids, sources, depth=0):
    if depth > MAX_DEPTH:
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"target_id", "content_id"} and isinstance(item, str):
                ids.add(item)
            if key == "source_ids" and isinstance(item, list):
                sources.update(x for x in item if isinstance(x, str))
            _walk_ids(item, ids, sources, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _walk_ids(item, ids, sources, depth + 1)


def _capture_content(c, app, page, key):
    result = {"capture_strategy": "rendered_widgets_and_fragments"}
    repo = c.attr(app, "repo", "content/repository")
    route, identity = (key + [None, None])[:2] if isinstance(key, list) else (None, None)
    method = {"kana_detail": "get_kana", "word_detail": "get_word", "card_detail": "get_kana"}.get(page)
    expected_route = {"kana_detail": "show_kana_detail", "word_detail": "show_word_detail", "card_detail": "show_card_detail"}.get(page)
    if method and route == expected_route and isinstance(identity, str):
        record = c.read(repo, method, "content/selected", identity)
        result["selected"] = c.copy(record, "content/selected")
        result["selected_id"] = identity
        result["snapshot_origin"] = "read_only_bundled_repository"
    if page in _QUESTION_PAGES and repo is not None:
        question = _question_record(c.attr(app, "question", "content/question"))
        if question and isinstance(question.get("content_id"), str):
            content_id = question["content_id"]
            method = "get_word" if str(question.get("kind", "")).startswith("word_") else "get_kana"
            result["question_content"] = c.copy(c.read(repo, method, "content/question_content", content_id), "content/question_content")
    if page in _LEARNING_QUESTION_PAGES:
        q = getattr(c.attr(app, "_course_answer", "content/question"), "question", None)
        target = q.get("target_id", q.get("content_id")) if isinstance(q, Mapping) else None
        if isinstance(target, str):
            item = c.read(c.attr(app, "learning_store", "content/learning_item"), "get_item", "content/learning_item", target)
            if item is None:
                try:
                    from .learning_content import get_learning_item
                    item = get_learning_item(target)
                except Exception as exc:
                    c.warn("content/learning_item", "content_read_failed", error_type=type(exc).__name__)
            result["learning_item"] = c.copy(item, "content/learning_item")
    title = c.attr(c.attr(app, "title_label", "content/page_title"), "text", "content/page_title", "") or c.attr(app, "title", "content/page_title", "")
    if page in {"learning_familiarity", "learning_intro", "learning_guide", "learning_card", "learning_batch_quiz"} or page == "learning_prerequisite" and title == "接续说明":
        item = getattr(c.attr(app, "_course_teaching", "content/current_learning_item"), "item", None)
        if isinstance(item, Mapping):
            result["learning_item"] = c.copy(item, "content/current_learning_item")
    if page == "learning_familiarity":
        state = getattr(c.attr(app, "_course_teaching", "content/familiarity_selections"), "familiarity", None)
        if isinstance(state, Mapping):
            result['familiarity_selections'] = c.copy(state, 'content/familiarity_selections')
    if page == "learning_detail" and route == "show_learning_detail":
        from . import learning_runtime as _learning_rt

        item = _learning_rt.detail_item(app)
        if item is None:
            item = c.attr(app, "_learning_detail_item", "content/current_learning_item")
        if isinstance(item, Mapping) and item.get("id") == identity:
            result["learning_item"] = c.copy(item, "content/current_learning_item")
    if page == "character_readings" and route == "show_character_readings" and isinstance(identity, str):
        result["selected_character"] = identity
        try:
            from .kanji_profiles import get_kanji_profile

            profile = get_kanji_profile(identity)
            if profile is not None:
                result["kanji_profile"] = c.copy(profile, "content/kanji_profile")
        except Exception as exc:
            c.warn("content/kanji_profile", "content_read_failed", error_type=type(exc).__name__)
    if page == "character_catalog":
        from . import app_views_runtime as _views_rt

        cat_state = _views_rt.kanji_catalog_state(app)
        if cat_state:
            result["kanji_catalog_state"] = c.copy(cat_state, "content/kanji_catalog_state")
    example_page = c.attr(app, "_example_page", "content/example_page", _MISSING)
    ep = example_page if example_page is not _MISSING and example_page is not None else None
    if page == "example_detail":
        sel = ep.detail_state if ep is not None else c.attr(app, "_example_detail_state", "content/example_selection")
        result["example_selection"] = c.copy(sel, "content/example_selection")
    if page == "example_editor":
        for name, ep_attr in (("_example_editor_target", "editor_target"), ("_example_editor_existing", "editor_existing")):
            raw_val = getattr(ep, ep_attr) if ep is not None else c.attr(app, name, "content/" + name)
            result[name.removeprefix("_")] = c.copy(raw_val, "content/" + name)
        result["target_id"] = result.get("example_editor_target")
    wp_raw = c.attr(app, "_words_page", "content/words_page", _MISSING)
    wp = wp_raw if wp_raw is not _MISSING and wp_raw is not None else None
    kp_raw = c.attr(app, "_kana_page", "content/kana_page", _MISSING)
    kp = kp_raw if kp_raw is not _MISSING and kp_raw is not None else None
    cp_raw = c.attr(app, "_cards_page", "content/cards_page", _MISSING)
    cp = cp_raw if cp_raw is not _MISSING and cp_raw is not None else None
    if page == "words":
        words = wp.current_words if wp is not None else c.attr(app, "current_words", "content/visible_words", ())
        if isinstance(words, (list, tuple)):
            result["visible_words"] = c.copy(words, "content/visible_words")
        offset = wp.word_offset if wp is not None else c.attr(app, "word_offset", "content/offset", 0)
        result["offset"] = c.copy(offset, "content/offset")
    control_fields = {
        "words": ("word_query", "word_collection"), "kana": ("kana_filter",),
        "learning_library": ("learning_library_query", "learning_library_category"),
        "example_library": ("example_query",), "example_picker": ("example_target_query",),
        "cards": ("card_query", "card_state", "card_kind", "card_research"),
    }
    ep_controls = {"example_query": "library_query_control", "example_target_query": "target_query_control"}
    ll_page = c.attr(app, "_learning_library_page", "content/learning_library_page", _MISSING)
    llp = ll_page if ll_page is not _MISSING and ll_page is not None else None
    ll_controls = {
        "learning_library_query": "query_control",
        "learning_library_category": "category_control",
    }
    for name in control_fields.get(page, ()):
        if ep is not None and name in ep_controls:
            control = getattr(ep, ep_controls[name])
        elif llp is not None and name in ll_controls:
            control = getattr(llp, ll_controls[name])
        elif wp is not None and name in ("word_query", "word_collection"):
            control = getattr(wp, name)
        elif kp is not None and name == "kana_filter":
            control = kp.kana_filter
        elif cp is not None and name == "card_query":
            control = cp.card_query
        else:
            control = c.attr(app, name, "content/filter_values/" + name)
        value = c.attr(control, "value", "content/filter_values/" + name)
        result.setdefault("filter_values", {})[name] = c.copy(value, "content/filter_values/" + name)
    # The exact composed plans in fragments take precedence over any newly
    # queried records; they retain ordering, hints and highlight spans.
    result["rendered_fragment_indices"] = list(range(len(c.fragments)))
    return result


def _capture_practice(c, app, page):
    result = {}
    kana_session = c.attr(app, "_kana_session", "practice/session_state", _MISSING)
    ks = kana_session if kana_session is not _MISSING and kana_session is not None else None
    if page in _SESSION_PAGES:
        for name in ("session_id", "question_index", "session_right", "script", "use_full_keyboard"):
            raw_val = getattr(ks, name) if ks is not None else c.attr(app, name, "practice/" + name)
            result[name] = c.copy(raw_val, "practice/" + name)
        queue = ks.questions if ks is not None else c.attr(app, "questions", "practice/queue", ())
        from .domain import _QuestionSequence
        if isinstance(queue, (list, tuple, _QuestionSequence)):
            result["queue_length"] = len(queue)
            result["queue_scope"] = "current_question_only; other queued answers are not exported"
        store = c.attr(app, "store", "practice/lane")
        result["lane"] = c.copy(c.attr(store, "practice_lane", "practice/lane", "main"), "practice/lane")
        db = c.attr(store, "_db", "practice/session")
        session_id = result.get("session_id")
        if db is not None and isinstance(session_id, str):
            try:
                row = db.execute("SELECT session_id,started_at_utc,timezone,random_seed,policy_version "
                    "FROM study_session WHERE session_id=?", (session_id,)).fetchone()
                result["session"] = c.copy(dict(row) if row else None, "practice/session")
            except Exception as exc:
                c.warn("practice/session", "session_read_failed", error_type=type(exc).__name__)
    if page in _QUESTION_PAGES:
        cur_question = ks.question if ks is not None else c.attr(app, "question", "practice/question")
        result.update(_question_capture(c, cur_question, "practice"))
        ev = getattr(ks, "evidence", None) if ks is not None else None
        for name in ("answer_revealed", "answered_text", "answer_correct", "question_audio_ok"):
            if ev is not None:
                value = getattr(ev, name)
                if name == "answer_correct" and value is None:
                    continue
            else:
                value = c.attr(app, name, "practice/draft/" + name, _MISSING)
            if value is not _MISSING:
                result.setdefault("draft", {})[name] = c.copy(value, "practice/draft/" + name)
        for name in ("word_answer", "romaji_answer", "word_romaji_parts", "word_romaji_plan", "word_romaji_unit_mode"):
            if ks is not None:
                value = getattr(ks, name)
                if name == "word_romaji_parts":
                    value = list(value)
                if name == "word_answer" and page != "word_question" and not value:
                    continue
                if name == "romaji_answer" and page != "question" and not value:
                    continue
                if name in ("word_romaji_parts", "word_romaji_plan", "word_romaji_unit_mode"):
                    if ks.word_romaji_plan is None and not ks.word_romaji_unit_mode and not ks.word_romaji_parts:
                        continue
            else:
                value = c.attr(app, name, "practice/draft/" + name, _MISSING)
            if value is not _MISSING:
                result.setdefault("draft", {})[name] = c.copy(value, "practice/draft/" + name)
        wrp_raw = c.attr(app, "_word_romaji_page", "practice/draft/word_romaji_page", _MISSING)
        wrp = wrp_raw if wrp_raw is not _MISSING and wrp_raw is not None else None
        for name, wrp_attr in (
            ("word_romaji_position", "position"),
            ("word_romaji_choices", "choices"),
            ("word_romaji_current", "current"),
        ):
            if wrp is not None and hasattr(wrp, wrp_attr):
                value = getattr(wrp, wrp_attr)
            else:
                value = c.attr(app, name, "practice/draft/" + name, _MISSING)
            if value is not _MISSING:
                result.setdefault("draft", {})[name] = c.copy(value, "practice/draft/" + name)
        index = ks.question_index if ks is not None else c.attr(app, "question_index", "practice/index")
        attempts = c.attr(app, "_kana_attempts", "practice/attempts", _MISSING)
        session_id = ks.session_id if ks is not None else c.attr(app, "session_id", "practice/session_id")
        for name, field_name in (("_assisted_attempts", "assisted"), ("_answered_attempts", "answered")):
            if attempts is not _MISSING and hasattr(attempts, field_name):
                indices = getattr(attempts, field_name)
            else:
                indices = c.attr(app, name, "practice/" + name, ())
            if isinstance(indices, (set, list, tuple)):
                result[name.removeprefix("_")] = index in indices or (session_id, index) in indices
    if page in _LEARNING_QUESTION_PAGES:
        session = c.attr(app, "_course_answer", "practice/question")
        q = getattr(session, "question", None)
        result.update(_question_capture(c, q, "practice"))
        # The report keeps its keys. A field the question pages have not set yet (None) is left out, as its
        # attribute was while it did not exist yet.
        for name, field in (("_learning_question_state", "state"), ("_learning_parts", "parts"),
                            ("_learning_used", "used"), ("_learning_audio_ok", "audio_ok")):
            value = getattr(session, field, None)
            if value is not None:
                result[name.removeprefix("_")] = c.copy(value, "practice/" + name)
        if isinstance(q, Mapping) and q.get("id"):
            saved = c.read(c.attr(app, "learning_store", "practice/saved"), "get_question", "practice/saved", q["id"])
            if isinstance(saved, Mapping):
                result["saved_state"] = c.copy({key: saved.get(key) for key in ("question_id", "status", "draft", "result", "not_before_utc")}, "practice/saved_state")
    if page == "learning_guide":
        teaching = c.attr(app, "_course_teaching", "practice/guide")
        result.update(_question_capture(c, getattr(teaching, "guide", None), "practice"))
        # The checkpoint of the scope this guide belongs to (a separated ability scope when there is one):
        # it holds the learner's pick (guide_answer), which the original row's checkpoint does not (J6 R7).
        item = getattr(c.attr(app, "_course_teaching", "practice/guide_scope"), "item", None)
        if isinstance(item, Mapping) and item.get("id"):
            scope = item.get("instruction_scope")
            saved = c.read(c.attr(app, "learning_store", "practice/guide_scope"), "instruction_item",
                           "practice/guide_scope", item["id"], scope)
            if isinstance(saved, Mapping):
                result["guide_scope"] = c.copy({"content_id": item["id"], "instruction_scope": scope,
                                                "stage": saved.get("stage"), "checkpoint": saved.get("checkpoint")},
                                               "practice/guide_scope")
    if page in {"free_ink", "ink_question"}:
        ip_raw = c.attr(app, "_ink_page", "practice/ink/page", _MISSING)
        ip = ip_raw if ip_raw is not _MISSING and ip_raw is not None else None
        ir_raw = c.attr(app, "_ink_runtime", "practice/ink/runtime", _MISSING)
        ir = ir_raw if ir_raw is not _MISSING and ir_raw is not None else None
        ink_map = {
            "strokes": (ip, "strokes"),
            "_active_stroke": (ir, "active_stroke"),
            "ink_width": (ip, "ink_width"),
            "ink_height": (ip, "ink_height"),
            "_ink_view_width": (ip, "view_width"),
            "_ink_view_height": (ip, "view_height"),
            "_ink_revision": (ir, "revision"),
        }
        result["ink"] = {}
        for name, (holder, field_name) in ink_map.items():
            val = getattr(holder, field_name) if holder is not None and hasattr(holder, field_name) else c.attr(app, name, "practice/ink/" + name)
            result["ink"][name] = c.copy(val, "practice/ink/" + name)
    # Input controls in widget_tree are authoritative for unsaved keystrokes;
    # state above distinguishes the last persisted draft from the live view.
    return result


def _capture_progress(c, app, ids):
    store = c.attr(app, "store", "learner_progress")
    learning = c.attr(app, "learning_store", "learner_progress")
    selected = sorted(ids)
    if len(selected) > MAX_TARGETS:
        c.warn("learner_progress", "target_limit", original_items=len(selected), limit=MAX_TARGETS)
        selected = selected[:MAX_TARGETS]
    result = {"scope": "targets referenced by this page only", "targets": {}}
    for target in selected:
        record = {}
        if learning is not None:
            item = c.read(learning, "get_item", "learner_progress/" + target, target)
            record["enrolled"] = item is not None
            if isinstance(item, Mapping):
                record["learning"] = c.copy({key: item.get(key) for key in (
                    "content_id", "stage", "introduction_id", "checkpoint", "exposure_group",
                    "introduced_at_utc", "retrieval_at_utc", "units")}, "learner_progress/" + target)
        db = c.attr(store, "_db", "learner_progress/kana_cards")
        if db is not None:
            try:
                rows = db.execute("SELECT card_id,content_id,content_version,skill,script,scheduler_state_json,"
                    "scheduler_version,due_at_utc,introduced_at_utc,review_count,suspended FROM study_card WHERE content_id=?",
                    (target,)).fetchall()
                record["kana_cards"] = c.copy([dict(row) for row in rows], "learner_progress/" + target + "/kana_cards")
            except Exception as exc:
                c.warn("learner_progress/" + target, "card_read_failed", error_type=type(exc).__name__)
        result["targets"][target] = record
    return result


def sanitize_feedback_fragment(value):
    """Redact and bound maintenance evidence before attaching it to a widget."""
    capture = _Capture()
    result = capture.copy(value, "fragment")
    if isinstance(result, dict):
        result["sanitization"] = {"redaction_count": capture.redaction_count,
                                  "warnings": capture.warnings}
    return result


PRIVATE_READER_PAGES = frozenset({"material_reader", "material_local"})


def capture_feedback_context(app, *, overlay=None):
    """Capture the current page without changing navigation, drafts or schedules.

    Consumers must inspect completeness, not infer that a screenshot/tree is a
    complete content backup. Preview only page/environment/widget_tree; content,
    fragments and practice may contain unshown solutions for maintainers.
    """
    c = _Capture()
    page = c.attr(app, "page", "page/name", "unknown")
    title = ""
    for name in ("title_label", "page_title"):
        label = c.attr(app, name, "page/title")
        title = c.text_value(c.attr(label, "text", "page/title", ""), "page/title")
        if title:
            break
    if not title:
        title = c.attr(app, "title", "page/title", "")
        if not isinstance(title, str):
            title = c.text_value(c.attr(title, "text", "page/title", ""), "page/title")
    key = c.copy(c.attr(app, "_view_key", "page/view_key"), "page/view_key")
    result = {"format": FORMAT, "version": VERSION,
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "page": {"name": c.copy(page, "page/name"), "title": c.copy(title, "page/title"), "view_key": key},
        "environment": {}, "preview_policy": "Only page, environment, visible widget_tree and completeness; semantic payload may include hidden solutions."}
    scroll = c.attr(app, "_page_scroll", "page/scroll")
    if scroll is not None:
        for name in ("position", "horizontal_position", "vertical_position"):
            value = c.attr(scroll, name, "page/scroll/" + name, _MISSING)
            if value is not _MISSING:
                result["page"].setdefault("scroll_position", {})[name] = c.copy(value, "page/scroll/" + name)
    try:
        from .build_info import VERSION as app_version, BUILD_NUMBER, BUILD_DATE
        result["environment"].update(app_version=app_version, build_number=BUILD_NUMBER, build_date=BUILD_DATE)
    except ImportError:
        c.warn("environment/build", "build_information_unavailable")
    try:
        from .text_layout import font_scale
        result["environment"]["font_scale"] = c.copy(font_scale(), "environment/font_scale")
    except Exception as exc:
        c.warn("environment/font_scale", "font_scale_unavailable", error_type=type(exc).__name__)
    window = c.attr(app, "main_window", "environment/window")
    size = c.attr(window, "size", "environment/window_size")
    if size is not None:
        result["environment"]["window_size"] = {name: c.copy(c.attr(size, name, "environment/window_size/" + name), "environment/window_size/" + name) for name in ("width", "height")}
    for name in ("model_state",):
        value = c.attr(app, name, "environment/" + name, _MISSING)
        if value is not _MISSING:
            result["environment"][name] = c.copy(value, "environment/" + name)
    platform = c.attr(app, "platform", "environment/platform")
    if callable(c.attr(platform, "feedback_environment", "environment/native")):
        result["environment"]["native"] = c.copy(c.read(platform, "feedback_environment", "environment/native"), "environment/native")
    root = None
    for name in ("root", "content_slot", "body"):
        root = c.attr(app, name, "widget_tree")
        if root is not None:
            break
    private_reader = page in PRIVATE_READER_PAGES
    private_settings = page == "ai_service"
    if private_reader or private_settings:
        # A selection can contain all the sentences, even when only one is visible.
        omission = "sensitive_settings" if private_settings else "personal_material"
        result["widget_tree"] = {"path": "root", "capture_omitted": omission}
        result["page"]["view_key"] = None
        c.redact("widget_tree")
        c.warn("widget_tree", omission + "_omitted")
    else:
        bridge = c.attr(app, "_native_ui", "widget_tree")
        snapshot = c.attr(bridge, "feedback_frame", "widget_tree")
        frame = c.read(bridge, "feedback_frame", "widget_tree") if callable(snapshot) else None
        if isinstance(frame, dict) and frame.get("route") == page:
            result["widget_tree"] = c.native_tree(frame, root)
        else:
            result["widget_tree"] = c.widget(root)
    result["fragments"] = c.fragments
    result["content"] = {} if private_reader or private_settings else _capture_content(c, app, page, key)
    result["practice"] = {} if private_reader or private_settings else _capture_practice(c, app, page)
    if page == "report_list":
        from . import feedback_runtime as _feedback_rt

        selected = sorted(_feedback_rt.peek_selected_ids(app))
        result["feedback_manager"] = c.copy({
            "applied_filter": _feedback_rt.manager_state(app) or {},
            "draft_filter": {key: control.value for key, control in _feedback_rt.manager_controls(app).items()},
            "selected_ids": selected[:MAX_CONTAINER_ITEMS], "selected_count": len(selected),
            "truncated": len(selected) > MAX_CONTAINER_ITEMS,
            "visible_ids": [identity for identity, _ in _feedback_rt.page_switches(app)],
            "export": {**app._feedback_export_settings(),
                "pending": _feedback_rt.export_pending(app),
                **_feedback_rt.export_state(app)},
        }, "feedback_manager")
    if page == "report_editor":
        from . import feedback_runtime as _feedback_rt

        # Reporting the feedback editor is valid, but its title alone cannot
        # reproduce the lesson which prompted the original report. Retain one
        # bounded origin, without recursively accumulating editor captures.
        editor = _feedback_rt.editor(app)
        if editor is None:
            editor = c.attr(app, "_report_editor", "related_page_context", {})
        origin = editor.get("context") if isinstance(editor, Mapping) else None
        if isinstance(origin, Mapping):
            origin = origin.get("related_page_context", origin)
            if isinstance(origin, Mapping):
                result["related_page_context"] = c.copy({
                    key: value for key, value in origin.items()
                    if key != "related_page_context"
                }, "related_page_context")
    ids, source_ids = set(), set()
    _walk_ids(c.fragments, ids, source_ids)
    _walk_ids(result["content"], ids, source_ids)
    _walk_ids(result["practice"].get("question"), ids, source_ids)
    if result["content"].get("selected_id"):
        ids.add(result["content"]["selected_id"])
    result["learner_progress"] = _capture_progress(c, app, ids)
    source_map = c.attr(app, "source_map", "content/sources", {})
    if isinstance(source_map, Mapping):
        result["content"]["sources"] = c.copy({key: source_map[key] for key in sorted(source_ids) if key in source_map}, "content/sources")
    unresolved_sources = source_ids - set(result["content"].get("sources", {}))
    if unresolved_sources:
        try:
            from .learning_content import learning_sources
            sources = {source["id"]: source for source in learning_sources() if source["id"] in unresolved_sources}
            result["content"].setdefault("sources", {}).update(c.copy(sources, "content/learning_sources"))
            unresolved_sources -= set(sources)
        except Exception as exc:
            c.warn("content/sources", "learning_sources_unavailable", error_type=type(exc).__name__)
    if unresolved_sources:
        result["content"]["unresolved_source_ids"] = sorted(unresolved_sources)
    result["settings"] = {}
    store = c.attr(app, "store", "settings")
    if store is not None:
        for name in _SETTING_KEYS:
            result["settings"][name] = c.copy(c.read(store, "get_setting", "settings/" + name, name, None), "settings/" + name)
    result["settings"]["active_practice_preferences"] = c.copy(c.attr(app, "_practice_preferences", "settings/active_practice_preferences", {}), "settings/active_practice_preferences")
    events = c.attr(app, "_feedback_events", "recent_events", ())
    if not private_reader and isinstance(events, (list, tuple)):
        result["recent_events"] = c.copy(events[-12:], "recent_events")
    from .diagnostic_events import error_events
    result["diagnostic_events"] = error_events()
    # Code locations of errors that escaped a handler (this and earlier runs).
    from .crash_events import unhandled_errors
    result["unhandled_errors"] = unhandled_errors()
    if overlay is not None and not private_reader:
        result["overlay"] = c.copy(overlay, "overlay")
    result["completeness"] = {"complete": c.warning_count == 0, "warnings": c.warnings,
        "warning_count": c.warning_count, "redactions": c.redactions, "redaction_count": c.redaction_count, "widget_count": c.widget_count,
        "text_bytes": c.text_bytes, "scope": "attached widget tree plus page-related semantic snapshots; viewport visibility is unknown when the backend cannot measure it",
        "limits": {"widgets": MAX_WIDGETS, "depth": MAX_DEPTH, "text_bytes": MAX_TEXT_BYTES,
            "string_bytes": MAX_STRING_BYTES, "container_items": MAX_CONTAINER_ITEMS, "values": MAX_VALUES,
            "progress_targets": MAX_TARGETS, "warning_details": MAX_WARNINGS}}
    from .feedback_bindings import capture_bindings
    result['fragment_bindings'] = capture_bindings(result)
    result["sha256"] = context_sha256(result)
    return result
