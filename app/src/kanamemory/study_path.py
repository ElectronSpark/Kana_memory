"""A curriculum overlay over existing memory identities, never a new scheduler.

Only explicit additions write the small enrollment setting. Reading the
path derives progress from real learner records, including older app versions.
"""
from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
import json
import secrets
from types import MappingProxyType

from .domain import WORD_SKILLS, HANDWRITING_SKILLS, LISTENING_SKILLS, _utc, question_identities
from .learning_content import learning_item_views
from .shared_tables import tree_copy
from .kana_question_policy import direction_allowed, question_allowed
from .study_lines import next_sections, section_line
from .study_routes import CORE_LIBRARY_ID, CORE_ROUTE_ID, CORE_ROUTE_TITLE, ROUTES_SETTING

PATH_SETTING = "study_path_v1"
_UNREAD = object()
SELECTION_CHANGED = "学习计划已变化，请检查本次选择并重新确认。"


def selection_change_key(addition, removal):
    """Ordered selections, prerequisite closure and removal policy shown before saving."""
    addition, removal = addition or {}, removal or {}
    return (
        tuple(addition.get("selected_entry_ids", ())),
        tuple(addition.get("entry_ids", ())),
        tuple(removal.get("direct_entry_ids", ())),
        tuple(removal.get("dependent_entry_ids", ())),
        tuple(removal.get("entry_ids", ())),
        bool(removal.get("cascade_dependents")),
    )


def _core_key(kana_rows, items, saved):
    """Digest of what build_study_path reads from its arguments; None when they are not plain data.

    Every field of every lesson except its question templates (which the
    builder never reads), the personal lessons outside the catalogue and the
    kana rows: another catalogue, or the same ids with other content, is
    another key.
    """
    import hashlib

    def small(item):
        return {name: value for name, value in item.items() if name != "question_templates"}
    known = {item["id"] for item in items}
    try:
        encoded = json.dumps([[small(item) for item in items],
                              [small(item) for item in saved if item["id"] not in known],
                              [[row.get(name) for name in ("id", "hiragana", "katakana", "category", "tier")]
                               for row in kana_rows]],
                             ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        return None
    return hashlib.sha256(encoded.encode("utf-8", "surrogatepass")).digest()


@dataclass(frozen=True)
class KanaQueuePlan:
    """Read-only result of one kana queue assembly (candidates, templates, snapshot).

    Built by StudyPathService.plan_kana_queue, inline or on a worker connection
    (plan_kana_queue_in_worker). It grants no write: only ensure_kana_queue
    commits it, on the UI connection, after `current` proves the inputs and
    revision are unchanged; append_prepared_session then re-validates the queue
    token, reservations and due directions inside its own write transaction.
    """
    requested_kinds: tuple
    audio_available: bool
    handwriting_available: bool
    lazy_questions: bool
    now: datetime
    session_id: str | None
    prepared: object | None
    count: int
    # Set only on worker results: the UI connection's read_revision when the
    # worker was launched, and the queue token the worker read.
    revision: tuple | None = None
    append_token: str | None = None

    def current(self, store, requested_kinds, audio_available, handwriting_available, lazy_questions) -> bool:
        return (self.revision is not None and not store.in_transaction
                and self.requested_kinds == tuple(requested_kinds)
                and self.audio_available == bool(audio_available)
                and self.handwriting_available == bool(handwriting_available)
                and self.lazy_questions == bool(lazy_questions)
                and store.read_revision() == self.revision)


def _kana_queue_kinds(kinds, audio_available, handwriting_available):
    from .domain import SKILLS
    if isinstance(kinds, (str, bytes)) or any(k not in SKILLS for k in kinds):
        raise ValueError("未知假名题型。")
    requested = list(kinds)
    usable = [k for k in dict.fromkeys(kinds) if k not in WORD_SKILLS
              and (audio_available or k not in LISTENING_SKILLS)
              and (handwriting_available or k not in HANDWRITING_SKILLS)]
    return requested, usable


def usable_queue_kinds(kinds, audio_available, handwriting_available):
    """The kana kinds the main-lane queue builds from ``kinds`` on this device (no word skills; listening and
    handwriting only when available), in order; extra practice reads its pool with them."""
    return tuple(_kana_queue_kinds(kinds, audio_available, handwriting_available)[1])


def card_questions(repo, store, content_id, kind, script, *, seed, now):
    """The question about one kana scheduling state (content, kind, script), as the main-lane queue builds each:
    the single-skill builder restricted to that content, at most one question, extended tiers included.

    Shared by plan_kana_queue and the early batch of extra practice (kana_early_batch) through
    card_builder; each caller adds its own metadata. Empty when the builder's own eligibility leaves the
    content out. This one-call-per-state path is the reference the per-pass builder is equal to.
    """
    from .domain import build_questions, _BatchQuestionStore
    return build_questions(repo, _BatchQuestionStore(store, [content_id]), kind=kind, script=script, limit=1,
                           seed=seed, now=now, include_extended=True)


# The kana queue and the early batch build their states' questions in one read-only pass
# (domain.KanaCardPass: catalogue, metadata and eligibility read once); False builds each with
# card_questions (the reference the equivalence test compares with).
PER_PASS_CARDS = True


def card_builder(repo, store, *, seed, now):
    """(build(content_id, kind, script) -> card_questions' result, the pass's kana_list() or None) for one
    pass over many states; nothing may be written while it is used."""
    if not PER_PASS_CARDS:
        return (lambda content_id, kind, script: card_questions(repo, store, content_id, kind, script,
                                                                seed=seed, now=now)), None
    from .domain import KanaCardPass
    cards = KanaCardPass(repo, store, seed=seed, now=now)
    return cards.questions, cards.catalogue


def plan_kana_queue_in_worker(content, progress, *, catalogue, kinds, audio_available,
                              handwriting_available, lazy_questions, revision):
    """practice_worker.run_in_background job: assemble on the worker's own connections.

    ``catalogue`` is StudyPathService.kana_catalogue() (detached copies made on
    the UI thread); ``revision`` is the UI connection's read_revision at launch.
    Only reads: the worker never takes the progress write lock.
    """
    from .material_qualification import bind_resources
    bind_resources(progress, repo=content)
    view = StudyPathService.worker_view(content, progress, catalogue)
    plan = view.plan_kana_queue(kinds, audio_available=audio_available,
                                handwriting_available=handwriting_available, lazy_questions=lazy_questions)
    token = None
    if plan.session_id and plan.prepared is not None:
        old_lane = progress.practice_lane
        progress.practice_lane = "main"
        try:
            token = progress.session_append_token(plan.session_id)
        finally:
            progress.practice_lane = old_lane
    return replace(plan, revision=tuple(revision), append_token=token)


def preview_kana_queue(content, progress, **options):
    """A disposable home preview, valid only until a time-dependent input can change."""
    from .domain import CONTENT_CONTROLS_SETTING
    plan = plan_kana_queue_in_worker(content, progress, **options)
    now = plan.now
    deadlines = [progress.study_day_end(now), progress.queries.next_adaptive_event(now)]
    deadlines.extend(datetime.fromisoformat(card["due_at_utc"]) for card in progress.scheduling_cards(aliases=True))
    deadlines.extend(datetime.fromisoformat(control["buried_until_utc"])
                     for control in progress.get_setting(CONTENT_CONTROLS_SETTING, {}).values()
                     if control.get("buried_until_utc"))
    return plan, min(deadline for deadline in deadlines if deadline is not None and deadline > now)


class _StudyPathRead:
    """One synchronous UI action. Never retained by a page or used to enroll.

    No transaction/cache is created. The next action gets current settings,
    content and queue state again; writes independently revalidate their inputs.
    """

    def __init__(self, service: StudyPathService, now: datetime):
        self.service, self.now = service, now
        self._checkpoint, self._states, self._course_rows = _UNREAD, None, None
        self._context, self._route_states = None, {}
        self.active = True

    @property
    def pending(self) -> dict | None:
        self.check_active()
        if self._checkpoint is _UNREAD:
            self._checkpoint = self.service.store.load_session_progress(lane="main", lazy_questions=True)
        return self._checkpoint

    @property
    def course_rows(self) -> list:
        self.check_active()
        if self._course_rows is None:
            self._course_rows = self.service.store.queries.course_progress_rows()
        return self._course_rows

    @property
    def context(self) -> dict:
        """Item-level inputs of every entry state, read once for all routes."""
        self.check_active()
        if self._context is None:
            self._context = self.service._state_context(pending=self.pending, learning_rows=self.course_rows)
        return self._context

    @property
    def states(self) -> Mapping[str, str]:
        self.check_active()
        if self._states is None:
            self._states = MappingProxyType(self.service._entry_states(context=self.context))
        return self._states

    def route_states(self, route_id) -> Mapping[str, str]:
        """States of one route's entries; the core route is ``states``."""
        self.check_active()
        rid = self.service._route_key(route_id)
        if rid == CORE_ROUTE_ID:
            return self.states
        if rid not in self._route_states:
            self._route_states[rid] = MappingProxyType(self.service._route_states(
                rid, context=self.context, core_states=self.states))
        return self._route_states[rid]

    def check_active(self) -> None:
        if not self.active:
            raise RuntimeError("Study path read operation has ended")

    def overview(self, route_id=None):
        self.check_active()
        if route_id is None:
            return self.service._overview(self.states)
        return self.service._overview(self.route_states(route_id), route_id=route_id)

    def preview_entries(self, entry_ids, route_id=None, *, removing=()):
        self.check_active()
        if route_id is None:
            return self.service._entry_plan(entry_ids, states=self.states, removing=removing)[0]
        rid = self.service._route_key(route_id)
        states = self.states if rid == CORE_ROUTE_ID else {**self.states, **self.route_states(rid)}
        return self.service._entry_plan(entry_ids, states=states, route_id=route_id, removing=removing)[0]

    def preview_removal(self, entry_ids, *, cascade_dependents=False, route_id=None):
        self.check_active()
        if route_id is None:
            return self.service._removal_plan(
                entry_ids, cascade_dependents=cascade_dependents, states=self.states
            )[0]
        rid = self.service._route_key(route_id)
        states = self.states if rid == CORE_ROUTE_ID else {**self.states, **self.route_states(rid)}
        return self.service._removal_plan(
            entry_ids, cascade_dependents=cascade_dependents, states=states, route_id=route_id
        )[0]

    def plan_next(self, count=1, route_id=None, line=None):
        self.check_active()
        if type(count) is not int or count < 1:
            raise ValueError("请输入大于零的小节数量。")
        return self.service._plan_next(count, self.overview(route_id), line)


# The child lists of a route tree's levels, outermost first (shared_tables.tree_copy).
ROUTE_LEVELS = ("stages", "units", "sections", "entries")
# _overview copies the route's nodes and shares its static values; False deep-copies the whole tree (the
# reference the equivalence test compares with).
OVERVIEW_TREE_COPY = True


def validate_path_state(value):
    if not isinstance(value, dict) or value.get("version") != 1:
        raise ValueError("学习路线记录版本无效。")
    for key in ("added_sections", "reserved_entries", "reference_read"):
        items = value.get(key)
        if (not isinstance(items, list) or len(items) > 20000
                or any(not isinstance(x, str) or not x or len(x) > 1024 for x in items)
                or len(set(items)) != len(items)):
            raise ValueError("学习路线记录无效：" + key)
    return deepcopy(value)


class _RouteView:
    """One route's tree and indexes (the core route uses the service's own)."""
    __slots__ = ("route_id", "tree", "sections", "by_id", "entries", "entry_sections")

    def __init__(self, route_id, tree, sections, by_id, entries, entry_sections):
        self.route_id, self.tree, self.sections, self.by_id = route_id, tree, sections, by_id
        self.entries, self.entry_sections = entries, entry_sections


class StudyPathService:
    """Study path reads and enrollment over the parallel routes of one catalogue.

    Every public method takes an optional route_id; None means the core route
    (route:kanamemory.core:main) with the unchanged pre-route results. Entry
    states are item-level and shared by all routes.
    The kana queue/advancement candidates are the union of enabled routes.
    library_routes (tests/tools): ((route_id, library_id, spec), ...) used
    instead of reading the installed or bundled content.
    """

    def __init__(self, repo, store, learning_store, catalogue=None, *, library_routes=None, previous=None,
                 route_mix=None, availability=None):
        """``previous``: the service this one replaces in the same app (study_path_service).

        The app rebuilds its service whenever a lesson is enrolled, and each
        rebuild built the core route tree again from the whole catalogue
        although the tree only changes with the catalogue or with a personal
        lesson outside it. With the same inputs (core_key) the previous tree
        is taken over; it is read-only here as it always was (overview copies
        before it adds states). The route rules themselves are fixed for a
        process, so only a service of the same app may be passed.

        ``route_mix`` (route_mix.service.MainRouteMix):
        derivation_path is the tree built as above (section splitting cuts included); path
        is the mixed tree of a stored plan for exactly that tree, else the
        derivation tree itself. Without a route_mix (tests, tools) path is the
        derivation tree, as before. The hand-over takes the previous derivation
        tree, never a mixed one, and applies the current plan to it.
        """
        from .study_path_catalog import build_study_path, flatten_sections
        from . import study_path_cache as _path_cache
        self.repo, self.store, self.learning = repo, store, learning_store
        # content of a disabled/missing library is not in the
        # route; its progress and the saved path strings stay as they are.
        view = availability
        if view is None and callable(getattr(learning_store, "availability", None)):
            view = learning_store.availability()
        self.unavailable_ids = view.unavailable_ids if view is not None else frozenset()
        try:
            all_saved = learning_store.list_items(include_units=False)
        except TypeError:
            all_saved = learning_store.list_items()
        saved = [item for item in all_saved if item["id"] not in self.unavailable_ids]
        # the provider of each lesson, from the effective catalogue (a core id stays
        # core even when an accepted override gives it to a library).
        if view is not None and view.registry is not None:
            from .route_mix.sources import route_library_of
            self.library_of = route_library_of(view.catalogue)
        else:
            self.library_of = None
        self._route_catalogue = (getattr(view.catalogue, "effective", None)
                                 if view is not None and view.registry is not None else None)
        self._route_registry = view.registry if view is not None else None
        self._default_catalogue = catalogue is None
        self._catalogue_token = getattr(self._route_catalogue, "token", None)
        self._builder_fn = build_study_path
        # Fast warm handover: enrolling catalogue lessons never changes the catalogue, kana lexicon or
        # derivation tree. Reuse previous's catalogue views, kana rows and derivation tree without
        # re-copying 1,908 items or JSON-hashing them via _core_key().
        can_fast_handover = (
            catalogue is None
            and previous is not None
            and getattr(previous, "_default_catalogue", False)
            and getattr(previous, "repo", None) is repo
            and getattr(previous, "unavailable_ids", None) == self.unavailable_ids
            and (getattr(previous, "library_of", None) is None) == (self.library_of is None)
            and getattr(previous, "_catalogue_token", None) == self._catalogue_token
            and getattr(previous, "_builder_fn", None) is build_study_path
            and getattr(previous, "_route_inputs", None) is not None
            and getattr(previous, "derivation_path", None) is not None
        )
        if can_fast_handover:
            kana_rows, items, _ = previous._route_inputs
            known_ids = getattr(previous, "_catalogue_item_ids", None)
            if known_ids is None:
                known_ids = frozenset(item["id"] for item in items)
            extra_digest = _path_cache.extra_saved_digest(saved, known_ids)
            if extra_digest != getattr(previous, "_extra_saved_digest", None):
                can_fast_handover = False
        if can_fast_handover:
            self._catalogue_item_ids = known_ids
            self._extra_saved_digest = extra_digest
            base_items = getattr(previous, "_base_items", None)
            self._base_items = base_items if base_items is not None else {item["id"]: item for item in items}
            self.items = dict(self._base_items)
            if all_saved:
                self.items.update({item["id"]: item for item in all_saved})
            self._route_inputs = (kana_rows, items, saved)
            self._core_key_value = getattr(previous, "_core_key_value", _UNREAD)
            self.derivation_path = previous.derivation_path
            self._derivation_cache_key = getattr(previous, "_derivation_cache_key", None)
            self._derivation_cache_dirty = getattr(previous, "_derivation_cache_dirty", False)
        else:
            # Shared read-only views for the default bundled/library catalogue (zero 1,908-item copies).
            items = learning_item_views(shared=True) if catalogue is None else list(catalogue)
            self._base_items = {item["id"]: item for item in items}
            self.items = dict(self._base_items)
            if all_saved:
                self.items.update({item["id"]: item for item in all_saved})
            if view is not None and view.registry is not None:
                items = [item for item in items
                         if item["id"] in view.states or view.available(item["id"], {"dictionary_only": item.get("dictionary_only") is True})]
                items = [item for item in items if item["id"] not in self.unavailable_ids]
            self._catalogue_item_ids = frozenset(item["id"] for item in items)
            self._extra_saved_digest = _path_cache.extra_saved_digest(saved, self._catalogue_item_ids)
            kana_rows = repo.kana_list()
            # Inputs of the other routes, built on first use.
            self._route_inputs = (kana_rows, items, saved)
            self._core_key_value = _UNREAD
            self._derivation_cache_key = None
            self._derivation_cache_dirty = False
            earlier = getattr(previous, "core_key", None)
            key = self.core_key() if callable(earlier) else None
            handed = getattr(previous, "derivation_path", None)
            if (handed is not None and key is not None and key == earlier()
                    and (getattr(previous, "library_of", None) is None) == (self.library_of is None)):
                self.derivation_path = handed
            else:
                loaded = None
                if catalogue is None and _path_cache.is_default_builder(build_study_path):
                    cache_key = _path_cache.derivation_cache_key(
                        kana_rows,
                        unavailable_ids=self.unavailable_ids,
                        has_library_of=self.library_of is not None,
                        extra_digest=self._extra_saved_digest,
                    )
                    self._derivation_cache_key = cache_key
                    loaded = _path_cache.get_memo(cache_key)
                    if loaded is None:
                        loaded = _path_cache.load_derivation_tree(getattr(store, "data_dir", None), cache_key)
                        if (loaded is None and cache_key is not None and not self.unavailable_ids
                                and self.library_of is not None and self._route_registry is not None
                                and not self._extra_saved_digest and all(
                                    item["id"] in self._catalogue_item_ids for item in saved)):
                            loaded = _path_cache.bundled_route(kana_rows, items)
                        if loaded is not None:
                            _path_cache.put_memo(cache_key, loaded)
                    if loaded is None:
                        loaded = build_study_path(kana_rows, items, extra_items=saved, library_of=self.library_of)
                        _path_cache.put_memo(cache_key, loaded)
                        self._derivation_cache_dirty = cache_key is not None
                if loaded is not None:
                    self.derivation_path = loaded
                else:
                    self.derivation_path = build_study_path(kana_rows, items, extra_items=saved, library_of=self.library_of)
        self.route_mix = route_mix
        mixed = route_mix.mixed(self.derivation_path, self.library_of) if route_mix is not None else None
        self.path = self.derivation_path if mixed is None else mixed
        # Review library routes follow the live registry, like dispatch.
        self._library_routes = None if library_routes is None else tuple(library_routes)
        self._route_set, self._route_enabled = None, {}
        if previous is not None and self.path is getattr(previous, "path", None) and hasattr(previous, "_section_lines"):
            self.sections = previous.sections
            self.by_id = previous.by_id
            self.entries = previous.entries
            self.entry_sections = previous.entry_sections
            self.learning_entries = previous.learning_entries
            self._section_lines = previous._section_lines
        else:
            self.sections = flatten_sections(self.path)
            self.by_id = {section["id"]: section for section in self.sections}
            self.entries = {entry["id"]: entry for section in self.sections for entry in section["entries"]}
            self.entry_sections = {entry["id"]: section["id"] for section in self.sections for entry in section["entries"]}
            self.learning_entries = {entry["content_id"]: entry["id"] for entry in self.entries.values()
                                     if entry["kind"] == "learning"}
            self._section_lines = {section["id"]: section_line(section) for section in self.sections}

    def kana_catalogue(self):
        """Detached copies of the kana entries a worker plan reads (cached per service).

        The union of enabled routes; the core route
        alone gives the pre-route value.
        """
        cached = getattr(self, "_kana_catalogue_copy", None)
        if cached is None:
            extra = self._kana_entries(order="entries")[len(self.entries):]
            cached = (tuple(deepcopy(entry) for entry in self._kana_entries(order="sections")
                            if entry["kind"] == "kana"),
                      tuple((key, deepcopy(entry)) for key, entry in
                            [*self.entries.items(), *((entry["id"], entry) for entry in extra)]
                            if entry["kind"] == "kana"))
            self._kana_catalogue_copy = cached
        return cached

    @classmethod
    def worker_view(cls, repo, store, catalogue):
        """A queue-planning view over a worker's own repo/store; no course store."""
        view = cls.__new__(cls)
        view.repo, view.store, view.learning = repo, store, None
        view._route_inputs = None  # the catalogue below is already the route union
        section_entries, entries = catalogue
        view.sections = [{"entries": list(section_entries)}]
        view.entries = dict(entries)
        return view

    def kana_queue_plan_options(self, kinds, *, audio_available=False, handwriting_available=False,
                                lazy_questions=False):
        """Options for plan_kana_queue_in_worker, or None if no kana direction can be planned."""
        requested, usable = _kana_queue_kinds(kinds, audio_available, handwriting_available)
        if not usable:
            return None
        return {"catalogue": self.kana_catalogue(), "kinds": tuple(requested),
                "audio_available": bool(audio_available), "handwriting_available": bool(handwriting_available),
                "lazy_questions": bool(lazy_questions)}

    def core_key(self):
        """What this service's core route tree was built from (_core_key), computed on first use."""
        if self._core_key_value is _UNREAD:
            self._core_key_value = _core_key(*self._route_inputs)
        return self._core_key_value

    def persist_derivation_cache(self) -> bool:
        """Persist the static derivation tree to <data_dir>/derived/ when freshly built (worker-safe)."""
        if not getattr(self, "_derivation_cache_dirty", False):
            return False
        key = getattr(self, "_derivation_cache_key", None)
        data_dir = getattr(self.store, "data_dir", None)
        if key is None or data_dir is None:
            return False
        from . import study_path_cache as _path_cache
        written = _path_cache.save_derivation_tree(data_dir, key, self.derivation_path)
        if written:
            self._derivation_cache_dirty = False
        return written

    def route_mix_job(self):
        """a worker-thread job computing the mix plan of this derivation
        tree (route_mix.service.MainRouteMix.job), or None without a route_mix or when the plan applied
        is the current one. A plan computed for other kind switches is applied but not current (section
        16.10): the job is still made, so the warm-up replaces it."""
        mix = getattr(self, "route_mix", None)
        if mix is None or (self.path is not self.derivation_path and mix.current_for(self.derivation_path)):
            return None
        return mix.job(self.derivation_path, self._route_inputs[1], self.library_of)

    # ------------------------------------------------------------ routes

    def _library_route_rows(self):
        """(rows, cache token): library routes whose library the live registry still serves.

        The effective catalogue is a process constant; a library disabled,
        damaged or removed since the start drops out of the RouteSet at once
        (status library_unavailable), not only after a restart.
        """
        from .content_availability import library_usable
        registry = getattr(self, "_route_registry", None)
        if self._library_routes is not None:
            rows, token = self._library_routes, None
        else:
            effective = self._route_catalogue
            read_extensions = getattr(effective, "study_routes", None)
            extensions = tuple(read_extensions()) if callable(read_extensions) else ()
            core = self._core_route_rows() if library_usable(registry, CORE_LIBRARY_ID) else ()
            rows, token = (*core, *extensions), getattr(effective, "token", None)
        return tuple(row for row in rows if library_usable(registry, row[1])), token

    @staticmethod
    def _core_route_rows():
        """Non-main parallel routes from the actual core package, never from an extension merge."""
        from . import content_pack, diagnostic_events
        from .content_library_merge import route_library_id

        try:
            document = content_pack.load_core_namespace("study_routes", None)
            if document is None:
                return ()
            table = document.get("routes") if isinstance(document, Mapping) else None
            if not isinstance(table, Mapping):
                raise ValueError("核心包的学习路线目录无效。")
            return tuple((rid, CORE_LIBRARY_ID, spec) for rid, spec in table.items()
                         if rid != CORE_ROUTE_ID and route_library_id(rid) == CORE_LIBRARY_ID)
        except (OSError, ValueError) as error:
            diagnostic_events.record_error("content_library", "read", error)
            return ()

    def _refused_route_ids(self):
        """route_ids the merge's prefix rule refused (status refused, not library_unavailable)."""
        effective = getattr(self, "_route_catalogue", None)
        return frozenset(str(row[2]) for row in getattr(effective, "refused_routes", ()) or ())

    def _routes_state(self, *, raw=False):
        from .content_library_rules import INTEGRATED_CURRICULUM
        from .study_routes import integrated_routes, routes_state
        state = routes_state(self.store.get_setting(ROUTES_SETTING, None))
        if not raw and any(row["library_id"] == INTEGRATED_CURRICULUM for row in state["routes"].values()):
            return integrated_routes(state, self.route_set(), INTEGRATED_CURRICULUM)
        return state

    def route_set(self):
        """This service's RouteSet; library and personal routes are built once.

        A route that fails validation is skipped, kept in RouteSet.diagnostics
        and recorded as a content_library/read diagnostic event.
        """
        if self._route_set is None:
            from .content_library_rules import INTEGRATED_CURRICULUM
            from .study_routes import build_route_set, integrated_routes
            from . import diagnostic_events
            state = self._routes_state(raw=True)
            local = [(rid, row["spec"]) for rid, row in sorted(state["routes"].items())
                     if row["source"] == "local" and "spec" in row]
            rows, token = self._library_route_rows()
            kana_rows, items, saved = self._route_inputs
            route_set = build_route_set(self.path, library_rows=rows, local_specs=local, catalogue=items,
                                        kana_rows=kana_rows, extra_items=saved, cache_token=token)
            for error in route_set.errors:
                diagnostic_events.record_error("content_library", "read", error)
            integrated_routes(state, route_set, INTEGRATED_CURRICULUM)
            self._route_enabled = {rid: row["enabled"] for rid, row in state["routes"].items()}
            self._route_set = route_set
        return self._route_set

    def _route_key(self, route_id):
        if route_id is None or route_id == CORE_ROUTE_ID:
            return CORE_ROUTE_ID
        if not isinstance(route_id, str) or route_id not in self.route_set():
            raise ValueError("学习路线不存在或所属库未启用。")
        return route_id

    def _route_view(self, rid):
        if rid == CORE_ROUTE_ID:
            return _RouteView(rid, self.path, self.sections, self.by_id, self.entries, self.entry_sections)
        route_set = self.route_set()
        return _RouteView(rid, route_set.route(rid), route_set.sections(rid), route_set.sections_by_id(rid),
                          route_set.entries(rid), route_set.entry_sections(rid))

    def _enabled_other_routes(self):
        if getattr(self, "_route_inputs", None) is None:
            return ()
        route_set = self.route_set()
        return tuple(rid for rid in route_set.route_ids()
                     if rid != CORE_ROUTE_ID and self._route_enabled.get(rid, True))

    def _kana_entries(self, route_id=None, *, order):
        """Entries a kana queue/advancement pass enumerates.

        None: the core route's entries (``order`` "sections" or "entries", as
        before) followed by the other enabled routes' kana entries not already
        present (union by identity). A route_id limits
        the pass to that route.
        """
        rid = None if route_id is None else self._route_key(route_id)
        if rid is not None and rid != CORE_ROUTE_ID:
            view = self._route_view(rid)
            return ([e for s in view.sections for e in s["entries"]] if order == "sections"
                    else list(view.entries.values()))
        base = ([e for s in self.sections for e in s["entries"]] if order == "sections"
                else list(self.entries.values()))
        others = self._enabled_other_routes() if rid is None else ()
        if others:
            seen = {entry["id"] for entry in base}
            for other in others:
                view = self._route_view(other)
                for entry in ([e for s in view.sections for e in s["entries"]] if order == "sections"
                              else view.entries.values()):
                    if entry["kind"] == "kana" and entry["id"] not in seen:
                        seen.add(entry["id"])
                        base.append(entry)
        return base

    def entry_owners(self, identity):
        """Route IDs (core first, then by route_id) whose tree contains identity."""
        owners = [CORE_ROUTE_ID] if identity in self.entries else []
        route_set = self.route_set()
        owners += [rid for rid in route_set.route_ids()
                   if rid != CORE_ROUTE_ID and identity in route_set.entries(rid)]
        return owners

    def _closure_by_route(self, rid, identities):
        """split an enrollment closure by the routes holding each item.

        An identity outside this route counts once under every other route
        that has it; one held by no route counts as no_route.
        """
        this_route = self._route_view(rid).entries
        mine, others, none = [], {}, []
        for identity in identities:
            if identity in this_route:
                mine.append(identity)
                continue
            owners = [owner for owner in self.entry_owners(identity) if owner != rid]
            for owner in owners:
                others.setdefault(owner, []).append(identity)
            if not owners:
                none.append(identity)
        counts = {"this_route": len(mine), "other_routes": {owner: len(ids) for owner, ids in others.items()},
                  "no_route": len(none)}
        return counts, {"this_route": mine, "other_routes": others, "no_route": none}

    def _route_source(self, rid):
        route_set = self.route_set()
        return route_set.source(rid), route_set.route(rid)["library_id"]

    def active_route_id(self):
        """The current route; a stored route that is gone or disabled reads as the core route (no write)."""
        state = self._routes_state()
        active = state["active_route"]
        if active != CORE_ROUTE_ID and (active not in self.route_set()
                                        or not state["routes"].get(active, {}).get("enabled", True)):
            return CORE_ROUTE_ID
        return active

    def set_active_route(self, route_id):
        """Make route_id current (study_routes_v1.active_route only); True if written."""
        from .study_routes import with_active_route
        rid = self._route_key(route_id)
        state = self._routes_state()
        if rid != CORE_ROUTE_ID and not state["routes"].get(rid, {}).get("enabled", True):
            raise ValueError("学习路线已停用。")
        if state["active_route"] == rid:
            return False
        source, library_id = self._route_source(rid) if rid != CORE_ROUTE_ID else ("core", CORE_LIBRARY_ID)
        self.store.set_setting(ROUTES_SETTING, with_active_route(
            state, rid, source=source, library_id=library_id, now_utc=_utc(None).isoformat()))
        return True

    def set_route_enabled(self, route_id, enabled):
        """Enable/disable a non-core route (the core route cannot be disabled); True if written."""
        from .study_routes import route_row, validate_routes_state
        if type(enabled) is not bool:
            raise ValueError("启用状态无效。")
        if route_id == CORE_ROUTE_ID:
            raise ValueError("核心主线不能停用。")
        state = self._routes_state()
        if route_id in state["routes"]:
            if state["routes"][route_id]["enabled"] == enabled:
                return False
            row = deepcopy(state["routes"][route_id])
        else:
            rid = self._route_key(route_id)
            source, library_id = self._route_source(rid)
            row = route_row(state, rid, source=source, library_id=library_id, now_utc=_utc(None).isoformat())
        row["enabled"] = enabled
        state["routes"][route_id] = row
        self.store.set_setting(ROUTES_SETTING, validate_routes_state(state))
        self._route_enabled[route_id] = enabled
        self._kana_catalogue_copy = None
        return True

    def route_state(self, route_id=None):
        """Detached route-level state: added_sections, enabled, source, library_id.

        The core route's added_sections are study_path_v1's; another route
        without a stored row reads as an empty, enabled, unsaved row. A stored
        row whose library is unavailable is still returned (stored=True).
        """
        if route_id is None or route_id == CORE_ROUTE_ID:
            return {"route_id": CORE_ROUTE_ID, "added_sections": list(self._state()["added_sections"]),
                    "enabled": True, "source": "core", "library_id": CORE_LIBRARY_ID, "stored": True}
        state = self._routes_state()
        if route_id in state["routes"]:
            return {"route_id": route_id, **deepcopy(state["routes"][route_id]), "stored": True}
        rid = self._route_key(route_id)
        source, library_id = self._route_source(rid)
        return {"route_id": rid, "added_sections": [], "enabled": True, "source": source,
                "library_id": library_id, "stored": False}

    # ------------------------------------------------------------ personal routes

    def _routes_changed(self):
        """A personal spec was written: the RouteSet and kana union rebuild on next use."""
        self._route_set, self._route_enabled = None, {}
        self._kana_catalogue_copy = None

    def _personal_row(self, state, route_id):
        from .study_routes import is_local_route
        try:
            local = isinstance(route_id, str) and is_local_route(route_id)
        except ValueError:
            local = False
        row = state["routes"].get(route_id) if local else None
        if row is None or row["source"] != "local" or "spec" not in row:
            raise ValueError("个人路线不存在。")
        return row

    def create_personal_route(self, title, target_identities, *, now=None):
        """Save the chosen items as a personal route; return its route_id.

        The spec (targets plus their hard-prerequisite closure as a separate
        "前置" stage) is built once before saving, so a stored personal
        route is never skipped. Only study_routes_v1 is written (one
        StudyStore.set_setting); no item is enrolled and no progress changes.
        """
        from .study_routes import LOCAL_LIBRARY_ID, build_route, personal_route_spec, with_personal_route
        moment = _utc(now)
        kana_rows, items, saved = self._route_inputs
        spec = personal_route_spec(title, target_identities, catalogue=items, kana_rows=kana_rows,
                                   extra_items=saved, now=moment)
        build_route(spec, catalogue=items, kana_rows=kana_rows, extra_items=saved, library_id=LOCAL_LIBRARY_ID)
        state = with_personal_route(self._routes_state(), spec, now_utc=moment.isoformat())
        self.store.set_setting(ROUTES_SETTING, state)
        self._routes_changed()
        return spec["route_id"]

    def delete_personal_route(self, route_id):
        """Remove a personal route's spec and route state only; True when written.

        Learning progress, reserved_entries/reference_read (study_path_v1) and
        every progress table stay unchanged; the core route becomes current
        when the deleted route was current.
        """
        from .study_routes import without_route
        state = self._routes_state()
        self._personal_row(state, route_id)
        self.store.set_setting(ROUTES_SETTING, without_route(state, route_id))
        self._routes_changed()
        return True

    def rename_personal_route(self, route_id, title):
        """Give a personal route a new title; True when written."""
        from .study_routes import renamed_route_spec, with_route_spec
        state = self._routes_state()
        row = self._personal_row(state, route_id)
        spec = renamed_route_spec(row["spec"], title)
        if spec == row["spec"]:
            return False
        self.store.set_setting(ROUTES_SETTING, with_route_spec(state, route_id, spec))
        self._routes_changed()
        return True

    @staticmethod
    def _route_summary(overview):
        keys = ("required_total_sections", "required_added_sections", "required_partial_sections",
                "required_completed_sections", "total_sections", "added_sections", "partial_sections",
                "completed_sections", "in_progress_sections")
        return {key: overview[key] for key in keys}

    def has_route_list(self) -> bool:
        """Whether routes_overview would list at least two rows (avoids a full overview on core-only learners)."""
        route_set = self.route_set()
        if len(route_set.route_ids()) >= 2 or route_set.diagnostics:
            return True
        return any(rid != CORE_ROUTE_ID for rid in self._routes_state()["routes"])

    def other_routes_overview(self, current):
        """Available, enabled routes apart from the route the caller just read."""
        route_set = self.route_set()
        state = self._routes_state()
        route_ids = [rid for rid in route_set.route_ids() if rid != current
                     and (rid == CORE_ROUTE_ID or state["routes"].get(rid, {}).get("enabled", True))]
        return self._route_overview_rows(route_set, state, self.active_route_id(), route_ids)

    def _route_overview_rows(self, route_set, state, active, route_ids):
        rows = []
        with self.read_operation() as read:
            for rid in route_ids:
                overview = read.overview(None if rid == CORE_ROUTE_ID else rid)
                following = overview["next_section"]
                if rid == CORE_ROUTE_ID:
                    title, library_id, source = CORE_ROUTE_TITLE, CORE_LIBRARY_ID, "core"
                    recorded = len(self._state()["added_sections"])
                else:
                    tree = route_set.route(rid)
                    title, library_id, source = tree["title"], tree["library_id"], route_set.source(rid)
                    recorded = len(state["routes"].get(rid, {}).get("added_sections", ()))
                rows.append({"route_id": rid, "title": title, "library_id": library_id, "source": source,
                             "available": True, "status": "available",
                             "enabled": rid == CORE_ROUTE_ID or state["routes"].get(rid, {}).get("enabled", True),
                             "active": rid == active, "progress": self._route_summary(overview),
                             "next_section": None if following is None else {
                                 "id": following["id"], "title": following["title"],
                                 "new_count": following["new_count"]},
                             "in_progress_sections": overview["in_progress_sections"],
                             "recorded_added_sections": recorded})
        return rows

    def routes_overview(self):
        """Every route for the route list page.

        {"active_route_id", "stored_active_route_id", "routes": [row...],
         "diagnostics": [{code, route_id, library_id, source, error_type, reason}]}
        A row: route_id, title, library_id, source (core/library/local),
        available, status (available / library_unavailable / invalid / refused:
        the merge refused its route_id prefix),
        enabled, active, progress (overview counters or None), next_section
        ({id, title, new_count} or None), in_progress_sections,
        recorded_added_sections. Stored rows whose route is not in the set
        (library disabled or not installed, or a broken personal spec) are
        listed read-only after the available routes.
        """
        route_set = self.route_set()
        state = self._routes_state()
        active = self.active_route_id()
        rows = self._route_overview_rows(route_set, state, active, route_set.route_ids())
        skipped = {row["route_id"] for row in route_set.diagnostics}
        refused = self._refused_route_ids()
        for rid, row in sorted(state["routes"].items()):
            if rid in route_set:
                continue
            title = row.get("spec", {}).get("title") if row["source"] == "local" else None
            rows.append({"route_id": rid, "title": title if isinstance(title, str) and title.strip()
                         else rid.split(":", 2)[2], "library_id": row["library_id"],
                         "source": row["source"], "available": False,
                         "status": ("invalid" if rid in skipped else "refused" if rid in refused
                                    else "library_unavailable"),
                         "enabled": row["enabled"], "active": False, "progress": None, "next_section": None,
                         "in_progress_sections": 0, "recorded_added_sections": len(row["added_sections"])})
        return {"active_route_id": active, "stored_active_route_id": state["active_route"], "routes": rows,
                "diagnostics": [dict(row) for row in route_set.diagnostics]}

    def _state(self):
        return validate_path_state(self.store.get_setting(PATH_SETTING, {
            "version": 1, "added_sections": [], "reserved_entries": [], "reference_read": []}))

    @contextmanager
    def read_operation(self, *, now: datetime | None = None) -> Iterator[_StudyPathRead]:
        """Share reads only inside one synchronous action, with no await/write."""
        read = _StudyPathRead(self, _utc(now))
        try:
            yield read
        finally:
            read.active = False
            read._checkpoint = read._states = read._course_rows = read._context = None
            read._route_states = {}

    def _state_context(self, *, pending=_UNREAD, learning_rows=None):
        """Item-level inputs of entry states; independent of any route."""
        state = self._state()
        reserved, read = set(state["reserved_entries"]), set(state["reference_read"])
        if learning_rows is None:
            learning_rows = self.store.queries.course_progress_rows()
        from .read_only_lessons import retired_ability
        stages = {}
        for row in learning_rows:
            scope = row.get('instruction_scope') if isinstance(row, dict) else None
            if scope is not None and retired_ability(row['content_id'], scope):
                continue   # the scope of an ability the lesson no longer lists does not hold the lesson
            stages.setdefault(row['content_id'], []).append(row['stage'])
        learning = {cid: 'done' if all(s == 'done' for s in values)
                    else 'intro' if all(s == 'intro' for s in values) else 'guide'
                    for cid, values in stages.items()}
        # a lesson that is only read is complete once read, else new content of its section.
        read_only = getattr(self.store.queries, 'read_only_lessons', None)
        # learning_rows hold every enrolled lesson (course_progress_rows): with none there is nothing to read.
        lesson_ids = {row['content_id'] for row in learning_rows}
        read_only_map = read_only(lesson_ids=lesson_ids) if callable(read_only) else {}
        for cid, value in read_only_map.items():
            learning[cid] = 'done' if value['read'] else 'intro'
        # A non-read-only lesson is "completed" (初学完成) only once every active unit has graduated
        # out of initial FSRS learning (state != 1); single-tap learning steps stay "started" (学习中).
        grad_fn = getattr(self.store.queries, 'course_graduation_states', None)
        done_candidates = {cid for cid, stage in learning.items() if stage == 'done'} - set(read_only_map)
        if done_candidates and callable(grad_fn):
            graduated = grad_fn(done_candidates)
            for cid in done_candidates:
                if not graduated.get(cid, False):
                    learning[cid] = 'guide'
        needs_teaching = {row["content_id"] for row in learning_rows
                          if json.loads(row["checkpoint_json"]).get("initial_familiarity", {}).get(
                              "diagnostic_state") == "needs_teaching"}
        reviewed = {(row["content_id"], row["script"]) for row in self.store.queries.reviewed_kana_rows()
            if row["skill"] not in WORD_SKILLS}
        if pending is _UNREAD:
            pending = self.store.load_session_progress(lane="main", lazy_questions=True)
        # Progress needs only identity headers, including completed history.
        # The public header projection avoids constructing/decorating old Questions.
        queued = {(cid, script) for cid, kind, script in
                  (self.store.session_question_headers(pending["session_id"]) if pending else ())
                  if kind not in WORD_SKILLS}
        introductions = self.store.get_setting("kana_introductions_v1", {}).get("introduced", {})
        return {"reserved": reserved, "read": read, "learning": learning, "needs_teaching": needs_teaching,
                "reviewed": reviewed, "queued": queued, "introductions": introductions}

    @staticmethod
    def _entry_status(context, entry):
        """entry_state(item progress, item intent, entry): the same in every route."""
        eid, cid = entry["id"], entry["content_id"]
        status = "added" if eid in context["reserved"] else "new"
        if entry["kind"] == "reference":
            if eid in context["read"] or (entry.get("practice_retired")
                                          and (cid, entry["script"]) in context["reviewed"]):
                status = "completed"
        elif entry["kind"] == "learning":
            stage = context["learning"].get(cid)
            if stage == "done":
                status = "completed"
            elif stage and (stage != "intro" or cid in context["needs_teaching"]):
                status = "started"
            elif stage:
                status = "added"
        else:
            key = cid, entry["script"]
            if key in context["reviewed"]:
                status = "completed"
            elif cid + "|" + entry["script"] in context["introductions"]:
                status = "started"
            elif key in context["queued"]:
                status = "added"
        return status

    def _entry_states(self, *, pending=_UNREAD, learning_rows=None, context=None):
        """Core route entry states (identity -> new/added/started/completed)."""
        if context is None:
            context = self._state_context(pending=pending, learning_rows=learning_rows)
        result = {}
        for section in self.sections:
            for entry in section["entries"]:
                result[entry["id"]] = self._entry_status(context, entry)
        return result

    def _route_states(self, rid, *, context=None, core_states=None):
        """One route's entry states, projected from the same item-level context.

        An identity the core route holds with the same kind reuses its core
        state; only a differing kind (e.g. a route's reference view of a kana
        identity) is evaluated again, with the same context.
        """
        if context is None:
            context = self._state_context()
        if core_states is None:
            core_states = self._entry_states(context=context)
        if rid == CORE_ROUTE_ID:
            return core_states
        result = {}
        for section in self._route_view(rid).sections:
            for entry in section["entries"]:
                core = self.entries.get(entry["id"])
                if core is not None and core["kind"] == entry["kind"] and entry["id"] in core_states:
                    result[entry["id"]] = core_states[entry["id"]]
                else:
                    result[entry["id"]] = self._entry_status(context, entry)
        return result

    def _states_for(self, rid):
        """Core states plus (for another route) its own entry states, one context."""
        context = self._state_context()
        core_states = self._entry_states(context=context)
        if rid == CORE_ROUTE_ID:
            return core_states
        return {**core_states, **self._route_states(rid, context=context, core_states=core_states)}

    @staticmethod
    def _progress(states):
        states = list(states)
        return {"total": len(states), "added": sum(s != "new" for s in states),
                "started": sum(s in {"started", "completed"} for s in states),
                "completed": sum(s == "completed" for s in states)}

    @staticmethod
    def _summary_state(progress):
        if progress["total"] and progress["completed"] == progress["total"]:
            return "completed"
        if progress["started"]:
            return "started"
        if progress["added"] == progress["total"]:
            return "added"
        return "partial" if progress["added"] else "new"

    @staticmethod
    def _section_progress(sections):
        """Parent progress counts whole sections, retaining a partial subtotal."""
        return {"total": len(sections),
                "added": sum(bool(s["progress"]["total"]) and s["new_count"] == 0 for s in sections),
                "partial": sum(0 < s["progress"]["added"] < s["progress"]["total"] for s in sections),
                "started": sum(s["progress"]["started"] > 0 for s in sections),
                "completed": sum(s["state"] == "completed" for s in sections)}

    def overview(self, route_id=None):
        if route_id is None:
            return self._overview(self._entry_states())
        rid = self._route_key(route_id)
        return self._overview(self._states_for(rid), route_id=rid)

    def _overview(self, states, route_id=None):
        rid = self._route_key(route_id)
        tree = self.path if rid == CORE_ROUTE_ID else self._route_view(rid).tree
        # The route's own nodes are this overview's (the learner's states and counts are set on them); the
        # static values below them are the route's, shared read-only (shared_tables.tree_copy).
        result = tree_copy(tree, ROUTE_LEVELS) if OVERVIEW_TREE_COPY else deepcopy(tree)
        section_lines = getattr(self, "_section_lines", None) if rid == CORE_ROUTE_ID else None
        sections = []
        for stage in result["stages"]:
            stage_sections = []
            for unit in stage["units"]:
                for section in unit["sections"]:
                    for entry in section["entries"]:
                        entry["state"] = states[entry["id"]]
                    section["progress"] = self._progress(states[e["id"]] for e in section["entries"])
                    section["state"] = self._summary_state(section["progress"])
                    section["new_count"] = section["progress"]["total"] - section["progress"]["added"]
                    # The two-line view: the section's line, derived (study_lines).
                    if section_lines is not None and section["id"] in section_lines:
                        section["line"] = section_lines[section["id"]]
                    else:
                        section["line"] = section_line(section)
                unit["progress"] = self._section_progress(unit["sections"])
                stage_sections.extend(unit["sections"])
            stage["progress"] = self._section_progress(stage_sections)
            sections.extend(stage_sections)
        required = [s for s in sections if not s.get("optional")]
        def fully_added(section):
            return bool(section["progress"]["total"]) and section["new_count"] == 0
        def partially_added(section):
            return 0 < section["progress"]["added"] < section["progress"]["total"]
        result.update(required_total_sections=len(required),
            required_added_sections=sum(fully_added(s) for s in required),
            required_partial_sections=sum(partially_added(s) for s in required),
            required_completed_sections=sum(s["state"] == "completed" for s in required),
            total_sections=len(sections),
            added_sections=sum(fully_added(s) for s in sections),
            partial_sections=sum(partially_added(s) for s in sections),
            completed_sections=sum(s["state"] == "completed" for s in sections),
            in_progress_sections=sum(s["progress"]["added"] > 0 and s["state"] != "completed" for s in sections),
            # Added (learned) content whose library is currently unavailable.
            unavailable_added=len(getattr(self, "unavailable_ids", ())),
            queued_section_ids=[s["id"] for s in sections if s["progress"]["added"] > 0 and s["state"] != "completed"],
            next_section=next((s for s in sections if s["new_count"] and not s.get("optional")), None))
        return result

    def section(self, section_id, route_id=None):
        for stage in self.overview(route_id)["stages"]:
            for unit in stage["units"]:
                for section in unit["sections"]:
                    if section["id"] == section_id:
                        return section
        raise KeyError(section_id)

    def plan_next(self, count=1, route_id=None, line=None):
        if type(count) is not int or count < 1:
            raise ValueError("请输入大于零的小节数量。")
        return self._plan_next(count, self.overview(route_id), line)

    def recommend_new(self, overview, *, route_id=None, kinds, paused_members=None):
        """One optional recommendation for the active core route's next study step."""
        from .arrangement.settings import GRAMMAR_FIRST_KEY

        read_setting = getattr(self.store, "get_setting", None)
        if (self._route_key(route_id) != CORE_ROUTE_ID or not callable(read_setting)
                or read_setting(GRAMMAR_FIRST_KEY, False) is not True
                or self.active_route_id() != CORE_ROUTE_ID):
            return None
        from .arrangement.services.preferences import ArrangementPreferences
        from .new_course_recommendation import MAX_OPTIONAL_PROBES, MAX_OPTIONAL_WORDS, MIN_READY, near_frontier
        from .study_lines import BackgroundAnswers, BackgroundReview, OptionalWord, Recommendation
        preferences = ArrangementPreferences(self.store)
        review = preferences.review_filter()
        if preferences.focus().scope is not None or review.only:
            return None
        if paused_members is None and review.excluded:
            return None  # A caller without the scope catalogue cannot resolve these exclusions.
        paused = set(paused_members() if paused_members is not None else review.excluded_members)
        candidates = [entry for entry in near_frontier(overview) if entry["content_id"] not in paused]
        if not candidates:
            return None

        from functools import cache
        from .course_practice_source import compatible_background_word
        from .answer_input import course_non_typing, system_japanese_enabled
        from .course_planning import known_ids
        from .learning_dependencies import independent_ready_ids, prerequisite_status
        from .learning_practice_policy import practice_candidates
        from .learning_questions import KIND_ABILITIES, practice_templates, template_requires, variant_template
        from .material_review import reviewed_item
        enabled = tuple(kinds())
        selected_kinds = tuple(kind for kind in enabled if KIND_ABILITIES.get(kind) == "understanding")
        if not selected_kinds:
            return None
        system_input = system_japanese_enabled(self.store)
        non_typing_only = course_non_typing(self.store)

        @cache
        def compatible(cid):
            # Enrolments shadow catalogue rows in self.items. Check only the
            # background words of the tasks considered in this recommendation.
            return compatible_background_word(self.items.get(cid), self._base_items.get(cid))

        known = known_ids(self.learning.queries)
        ready = independent_ready_ids(self.learning)
        for entry in candidates:
            content = self.items.get(entry["content_id"])
            if content is None or content["id"] in self.unavailable_ids:
                continue
            status = prerequisite_status(self.learning, content, ready_ids=ready, catalogue_view=self._route_catalogue)
            if not status["ready"]:
                continue
            item = reviewed_item(content)
            optional = {}
            templates = None

            @cache
            def requirements(kind, variant):
                nonlocal templates
                if templates is None:
                    templates = practice_templates(item)
                raw = variant_template(item, kind, variant, templates)
                return template_requires(item, kind, raw) or frozenset()

            def compatible_words(required):
                return all(compatible(cid) for cid in required if cid.startswith("word:"))

            def strict(descriptor, _raw):
                if (descriptor.get("fallback") or descriptor.get("relaxed")
                        or descriptor.get("early_rules") or descriptor.get("stem_gloss")):
                    return False
                return compatible_words(requirements(descriptor["kind"], descriptor["variant"]))

            def admit(descriptor, _raw):
                if descriptor.get("relaxed") == 1:
                    kind = descriptor["kind"]
                    required = requirements(kind, descriptor["variant"])
                    missing = required - known
                    if len(missing) == 1 and compatible_words(required):
                        word_id = next(iter(missing))
                        if word_id.startswith("word:") and word_id not in paused:
                            optional.setdefault(word_id, set()).add((KIND_ABILITIES[kind], descriptor["fingerprint"]))
                return strict(descriptor, _raw)

            def eligible(background, rule, allowed):
                return tuple(practice_candidates(
                    item, allowed, known_background_ids=background, system_japanese=system_input, admit=rule,
                    non_typing_only=non_typing_only))

            def stimuli(rows):
                return {(KIND_ABILITIES[row["kind"]], row["fingerprint"]) for row in rows}

            meaning_rows = eligible(known, admit, selected_kinds)
            available = stimuli(meaning_rows)
            if len(available) < MIN_READY:
                continue
            try:
                plan = self.preview_entries((entry["id"],))
            except (KeyError, ValueError):
                continue
            if tuple(plan["entry_ids"]) != (entry["id"],):
                continue
            application = non_typing = None
            application_kinds = ()
            rows = ()
            direct = available
            if "application" in item.get("abilities", ()):
                application_kinds = tuple(kind for kind in enabled if KIND_ABILITIES.get(kind) == "application")
                rows = eligible(known, admit, application_kinds)
                applications = stimuli(rows)
                application = len(applications)
                non_typing = len({row["fingerprint"] for row in rows
                                  if row["input_mode"] in {"choice", "reorder", "multi_cloze"}})
                direct = available | applications
            # Re-run both abilities with just this word added. A word that only
            # opens application tasks is still useful, even with typing off.
            enrolled = set(self.learning.queries.course_ids()) if optional else frozenset()
            extras = []
            pending = []
            ranked = sorted(optional, key=lambda word_id: (-len(optional[word_id] - direct), word_id))
            for word_id in ranked[:MAX_OPTIONAL_PROBES]:
                word_entry = self.entries.get(self.learning_entries.get(word_id))
                if not word_entry or word_id in self.unavailable_ids:
                    continue
                gains = {}
                for row in eligible(known | {word_id}, strict, selected_kinds + application_kinds):
                    key = KIND_ABILITIES[row["kind"]], row["fingerprint"]
                    if key not in direct:
                        gains.setdefault(key, row)
                if gains:
                    target = pending if word_id in enrolled else extras
                    target.append(OptionalWord.from_gains(word_entry["id"], word_entry["title"], gains))
            for group in (extras, pending):
                group.sort(key=lambda word: (-(word.more_questions + word.more_applications), word.entry_id))
            prerequisites = tuple(self.items.get(row["id"], {}).get("title", row["title"])
                                  for row in status["dependencies"])
            # Only the usable, unguided tasks of this recommendation contribute.
            # Keep this evidence separate from the introduction-based admission gate.
            uses = {}
            for row in (*meaning_rows, *rows):
                for cid in requirements(row["kind"], row["variant"]):
                    if cid.startswith("word:"):
                        uses.setdefault(cid, set()).add((KIND_ABILITIES[row["kind"]], row["fingerprint"]))
            words = set(uses)
            answers = self.learning.queries.word_background_answers(words - self.unavailable_ids) if words else {}
            reviews = []
            for cid in sorted(words - paused - self.unavailable_ids, key=lambda key: (-len(uses[key]), key)):
                missing = tuple(label for ability, label in (("understanding", "词义"), ("reading", "读音"))
                                if ability not in answers.get(cid, ()))
                word_entry = self.entries.get(self.learning_entries.get(cid))
                if missing and word_entry:
                    from .new_course_recommendation import background_recall
                    title = word_entry["title"]
                    recall = background_recall(self.learning, self.items.get(cid), title, missing)
                    reviews.append(BackgroundReview(title, len(uses[cid]), missing, recall))
                    if len(reviews) == 3:
                        break
            return Recommendation(entry["id"], entry["title"], len(available), prerequisites,
                                  tuple(extras[:MAX_OPTIONAL_WORDS]), application, non_typing,
                                  BackgroundAnswers.for_words(words, answers), tuple(reviews),
                                  tuple(pending[:MAX_OPTIONAL_WORDS]))
        return None

    @staticmethod
    def _plan_next(count, overview, line=None):
        """The next ``count`` sections in route order; ``line`` (study_lines.WORD / GRAMMAR): of that line only."""
        if type(count) is not int or count < 1:
            raise ValueError("请输入大于零的小节数量。")
        return next_sections(overview, count, line)

    def line_readiness(self, content_ids, *, kinds=None):
        """Estimate from cached templates and current kinds. The add page supplies device-filtered kinds."""
        mix = getattr(self, "route_mix", None)
        if mix is None or not getattr(self, "_route_inputs", None):
            return None
        def enabled_abilities():
            from .learning.model import LEARNING_PREFS
            from .learning_questions import KIND_ABILITIES, stored_enabled_kinds
            enabled = (kinds() if kinds is not None else
                       stored_enabled_kinds(self.store.get_setting(LEARNING_PREFS, {})))
            if not isinstance(enabled, (list, tuple, set, frozenset)):
                return {}
            return {kind: KIND_ABILITIES[kind] for kind in enabled if isinstance(kind, str) and kind in KIND_ABILITIES}

        from .answer_input import course_non_typing
        return mix.lesson_readiness(content_ids, self._route_inputs[1], enabled_abilities=enabled_abilities,
                                    non_typing=course_non_typing(self.store))

    def line_readiness_job(self, content_ids):
        """A callable for a worker thread that reads the readiness of these lessons for line_readiness
        (True when it read something), or None when nothing is missing or there is no route_mix."""
        mix = getattr(self, "route_mix", None)
        if mix is None or not getattr(self, "_route_inputs", None):
            return None
        return mix.lesson_readiness_job(content_ids, self._route_inputs[1])

    def add_sections(self, section_ids, *, start_learning=False, action_id=None, route_id=None,
                     preview_if_expanded=False):
        """Enroll whole sections of one route (default: the core route).

        The hard-prerequisite closure is the items' own (build_dependency_plan,
        including items outside the route). The route's added_sections go to
        study_path_v1 (core) or study_routes_v1 (other routes) in the
        enrollment transaction; reserved_entries stay item-level. With an
        explicit route_id the result also has closure_by_route.

        For a learner shortcut with preview_if_expanded, return None before
        any writes if the shortcut would select more than the named sections.
        The caller then opens item-level admission for explicit confirmation.
        """
        if type(start_learning) is not bool:
            raise ValueError('Invalid explicit start choice')
        rid = self._route_key(route_id)
        view = self._route_view(rid)
        lookup = self.entries if rid == CORE_ROUTE_ID else {**self.entries, **view.entries}
        initial_states = self._states_for(rid) if start_learning or preview_if_expanded else {}
        started_at = _utc(None)
        if isinstance(section_ids, str):
            section_ids = [section_ids]
        section_ids = tuple(section_ids)
        chosen, visiting = set(), set()
        def visit(sid):
            if sid in chosen:
                return
            if sid not in view.by_id or sid in visiting:
                raise ValueError("学习小节或前置顺序无效。")
            visiting.add(sid)
            for dep in view.by_id[sid].get("depends_on", []):
                visit(dep)
            visiting.remove(sid)
            chosen.add(sid)
        for sid in section_ids:
            visit(sid)
        sections = [s for s in view.sections if s["id"] in chosen]
        if preview_if_expanded:
            explicit = {e["id"] for sid in section_ids for e in view.by_id[sid]["entries"]}
            fresh = {eid for eid in explicit if initial_states[eid] == "new"}
            if any(e["id"] not in explicit and initial_states[e["id"]] == "new"
                   for s in sections for e in s["entries"]):
                return None
            # Include kana prerequisites and legacy sign → reading rule redirects.
            preview, _, _ = self._entry_plan(explicit, states=initial_states, route_id=route_id)
            if set(preview["entry_ids"]) != fresh:
                return None
        targets = [self.items[e["content_id"]] for s in sections for e in s["entries"] if e["kind"] == "learning"]
        from .learning_dependencies import build_dependency_plan
        planned_items = []
        if targets:
            plan = build_dependency_plan([item["id"] for item in targets], self.items, self.learning)
            if preview_if_expanded and any(self.learning_entries.get(cid) not in explicit for cid in plan["to_enroll"]):
                return None
            planned_items = plan["items"]
        state = self._state()
        routes_encoded = None
        if rid == CORE_ROUTE_ID:
            added = [s["id"] for s in sections if s["id"] not in state["added_sections"]]
            state["added_sections"] = list(dict.fromkeys([*state["added_sections"], *(s["id"] for s in sections)]))
        else:
            from .study_routes import with_route_sections
            routes = self._routes_state()
            before = routes["routes"].get(rid, {}).get("added_sections", [])
            added = [s["id"] for s in sections if s["id"] not in before]
            source, library_id = self._route_source(rid)
            routes = with_route_sections(routes, rid, [s["id"] for s in sections], source=source,
                                         library_id=library_id, now_utc=started_at.isoformat())
            routes_encoded = json.dumps(routes, ensure_ascii=False, allow_nan=False)
        state["reserved_entries"] = list(dict.fromkeys([*state["reserved_entries"], *(e["id"] for s in sections for e in s["entries"])]))
        validate_path_state(state)
        encoded = json.dumps(state, ensure_ascii=False, allow_nan=False)
        roots = list(dict.fromkeys([*(e['id'] for s in sections for e in s['entries']),
            *(self.learning_entries[item['id']] for item in planned_items if item['id'] in self.learning_entries)]))
        def reserve(db):
            # Keep whole-section enrollment and reservations in one transaction,
            # including kana-only sections and retries after a failed save.
            db.execute("INSERT INTO app_setting VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
                       (PATH_SETTING, encoded))
            if routes_encoded is not None:
                db.execute("INSERT INTO app_setting VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
                           (ROUTES_SETTING, routes_encoded))
            if start_learning and any(initial_states.get(eid) == 'new'
                    and lookup[eid]['kind'] in {'learning', 'kana'} for eid in roots):
                from .explicit_learning_start import arm, candidates
                arm(db, candidates(self, roots), action_id=action_id, now=started_at, service=self)
        added_learning = self.learning.enroll(planned_items, _after_enroll=reserve)
        result = {"added_sections": added, "added_learning": added_learning,
                  "reserved_entries": state["reserved_entries"], "sections": sections}
        if route_id is not None:
            result["closure_by_route"], result["closure_entry_ids_by_route"] = self._closure_by_route(rid, roots)
        return result

    def _entry_plan(self, entry_ids, *, states=None, route_id=None, removing=()):
        """Resolve exact new entries and their own prerequisites, without writes.

        Section dependencies aggregate every member's prerequisites. They are
        intentionally not used here: selecting one member must not enroll its
        siblings or their unrelated prerequisites. An enrolled but unstarted
        prerequisite still needs its own foundations; actual prior study and
        preserved answer drafts keep their existing route.
        """
        from .learning_dependencies import dependencies_of, effective_dependencies, prerequisite_status
        if isinstance(entry_ids, str):
            entry_ids = [entry_ids]
        try:
            requested = list(entry_ids)
        except TypeError as exc:
            raise ValueError("学习项选择无效。") from exc
        rid = self._route_key(route_id)
        view = self._route_view(rid)
        # Prerequisites are items of the whole catalogue: an
        # entry of this route keeps its own kind, any other is the core entry.
        lookup = self.entries if rid == CORE_ROUTE_ID else {**self.entries, **view.entries}
        order = (self.entries if rid == CORE_ROUTE_ID
                 else [*view.entries, *(eid for eid in self.entries if eid not in view.entries)])
        if any(not isinstance(eid, str) or eid not in view.entries for eid in requested):
            raise ValueError("学习项选择含无效标识。")
        # Old bookmarks for standalone signs now open the one shared rule.
        # Keep historical entries/records intact; only a new selection maps.
        requested = [self.learning_entries.get(view.entries[eid].get("reading_rule_id"), eid)
                     for eid in requested]
        if states is None:
            states = self._entry_states() if rid == CORE_ROUTE_ID else self._states_for(rid)
        requested = set(requested)
        selected = [eid for eid in order if eid in requested and states[eid] == "new"]
        visited, visiting, dependency_order = set(), set(), []
        removing = frozenset(removing)
        kana_state = None

        def visit(eid):
            nonlocal kana_state
            entry = lookup[eid]
            if eid in removing:
                raise ValueError(f"新选内容仍需要「{entry['title']}」。请保留该学习项，或取消依赖它的新选内容。")
            if eid in visited:
                return
            if eid in visiting:
                raise ValueError("学习项前置关系成环。")
            visiting.add(eid)
            source = self.items.get(entry["content_id"]) if entry["kind"] == "learning" else entry
            if source is None:
                raise ValueError("学习项缺少教学材料。")
            dependencies = dependencies_of(source)
            if entry["kind"] == "learning":
                dependencies = effective_dependencies(self.learning, source)
                if states[eid] != "new":
                    status = prerequisite_status(self.learning, source)
                    if status["grandfathered"] or status["waived"]:
                        dependencies = []
            elif entry["kind"] == "kana" and states[eid] != "new":
                from .kana_dependency_runtime import kana_dependency_state
                if kana_state is None:
                    kana_state = kana_dependency_state(self.store)
                if eid in kana_state.reviewed:
                    dependencies = []
            elif states[eid] != "new":
                dependencies = []
            for dependency in dependencies:
                target = self.learning_entries.get(dependency, dependency)
                if target not in lookup:
                    raise ValueError("学习路线缺少前置内容：" + dependency)
                visit(target)
            visiting.remove(eid)
            visited.add(eid)
            if states[eid] == "new":
                dependency_order.append(eid)

        for eid in selected:
            visit(eid)
        # Route order can place a target before its off-route prerequisites.
        combined = dependency_order
        prerequisites = [eid for eid in combined if eid not in requested]
        section_set = {view.entry_sections[eid] for eid in combined if eid in view.entry_sections}
        sections = [s["id"] for s in view.sections if s["id"] in section_set]
        summary = "尚未选择新内容"
        if selected:
            parts = [f"已选 {len(selected)} 项"]
            if prerequisites:
                parts.append(f"自动加入前置 {len(prerequisites)} 项")
            parts.append(f"涉及 {len(sections)} 小节")
            summary = " · ".join(parts)
        preview = {"selected_entry_ids": selected, "prerequisite_entry_ids": prerequisites,
                   "entry_ids": combined, "selected_count": len(selected),
                   "prerequisite_count": len(prerequisites), "total_count": len(combined),
                   "section_ids": sections, "section_count": len(sections),
                   "selected_section_count": len({view.entry_sections[eid] for eid in selected
                                                  if eid in view.entry_sections}),
                   "summary": summary}
        if route_id is not None:
            preview["closure_by_route"], preview["closure_entry_ids_by_route"] = self._closure_by_route(rid, combined)
        return preview, dependency_order, states

    def preview_entries(self, entry_ids, route_id=None):
        """Return a stable, read-only preview of explicit and prerequisite entries."""
        return self._entry_plan(entry_ids, route_id=route_id)[0]

    def add_entries(self, entry_ids, *, start_learning=False, action_id=None, route_id=None):
        """Append exact selected identities; never replace a queue or schedule."""
        if type(start_learning) is not bool:
            raise ValueError('Invalid explicit start choice')
        plan = self._entry_plan(entry_ids, route_id=route_id)
        return self._apply_entry_plan(plan, enroll=self.learning.enroll, start_learning=start_learning,
                                      action_id=action_id, route_id=route_id)

    def _apply_entry_plan(self, plan, *, enroll, start_learning, route_id, action_id=None):
        started_at = _utc(None)
        rid = self._route_key(route_id)
        view = self._route_view(rid)
        lookup = self.entries if rid == CORE_ROUTE_ID else {**self.entries, **view.entries}
        preview, dependency_order, states = plan
        state = self._state()
        if not preview["entry_ids"]:
            return {**preview, "added_sections": [], "added_learning": [],
                    "reserved_entries": state["reserved_entries"], "sections": []}
        added_ids = set(preview["entry_ids"])
        sections = [view.by_id[sid] for sid in preview["section_ids"]]
        full_sections = [s["id"] for s in sections if s["entries"] and all(
            states[e["id"]] != "new" or e["id"] in added_ids for e in s["entries"])]
        routes_encoded = None
        if rid == CORE_ROUTE_ID:
            added_sections = [sid for sid in full_sections if sid not in state["added_sections"]]
            state["added_sections"] = list(dict.fromkeys([*state["added_sections"], *full_sections]))
        else:
            from .study_routes import with_route_sections
            routes = self._routes_state()
            before = routes["routes"].get(rid, {}).get("added_sections", [])
            added_sections = [sid for sid in full_sections if sid not in before]
            if full_sections:
                source, library_id = self._route_source(rid)
                routes = with_route_sections(routes, rid, full_sections, source=source,
                                             library_id=library_id, now_utc=started_at.isoformat())
                routes_encoded = json.dumps(routes, ensure_ascii=False, allow_nan=False)
        state["reserved_entries"] = list(dict.fromkeys([*state["reserved_entries"], *preview["entry_ids"]]))
        validate_path_state(state)
        encoded = json.dumps(state, ensure_ascii=False, allow_nan=False)
        targets = [self.items[lookup[eid]["content_id"]] for eid in dependency_order
                   if lookup[eid]["kind"] == "learning"]
        def reserve(db):
            # Use the enrollment transaction directly. Calling set_setting
            # here would open a nested context and could commit too early.
            db.execute("INSERT INTO app_setting VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
                       (PATH_SETTING, encoded))
            if routes_encoded is not None:
                db.execute("INSERT INTO app_setting VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
                           (ROUTES_SETTING, routes_encoded))
            if start_learning and any(lookup[eid]['kind'] in {'learning', 'kana'}
                                      for eid in preview['entry_ids']):
                from .explicit_learning_start import arm, candidates
                arm(db, candidates(self, preview['entry_ids']), action_id=action_id, now=started_at, service=self)
        added_learning = enroll(targets, _after_enroll=reserve)
        return {**preview, "added_sections": added_sections, "added_learning": added_learning,
                "reserved_entries": state["reserved_entries"], "sections": deepcopy(sections)}

    def _removal_plan(self, entry_ids, *, cascade_dependents=False, states=None, route_id=None):
        """Resolve enrolled entries to remove and any enrolled dependents under the current dependency graph."""
        from .learning_dependencies import dependencies_of, effective_dependencies

        if isinstance(entry_ids, str):
            entry_ids = [entry_ids]
        try:
            requested = list(entry_ids)
        except TypeError as exc:
            raise ValueError("移出学习项选择无效。") from exc
        if type(cascade_dependents) is not bool:
            raise ValueError("级联移出选项必须是布尔值。")
        rid = self._route_key(route_id)
        view = self._route_view(rid)
        lookup = self.entries if rid == CORE_ROUTE_ID else {**self.entries, **view.entries}
        order = (
            list(self.entries)
            if rid == CORE_ROUTE_ID
            else [*view.entries, *(eid for eid in self.entries if eid not in view.entries)]
        )
        if any(not isinstance(eid, str) or eid not in lookup for eid in requested):
            raise ValueError("移出学习项含无效标识。")
        if states is None:
            states = self._entry_states() if rid == CORE_ROUTE_ID else self._states_for(rid)
        requested_set = set(requested)
        direct = [eid for eid in order if eid in requested_set and states.get(eid, "new") != "new"]
        if not direct:
            return {
                "direct_entry_ids": [],
                "dependent_entry_ids": [],
                "entry_ids": [],
                "direct_count": 0,
                "dependent_count": 0,
                "total_count": 0,
                "cascade_dependents": cascade_dependents,
            }, lookup

        enrolled_order = [eid for eid in order if states.get(eid, "new") != "new"]
        enrolled_set = set(enrolled_order)
        base_items = getattr(self, "_base_items", None) or {}
        dependents_of: dict[str, list[str]] = {}
        for eid in enrolled_order:
            entry = lookup[eid]
            deps: list[str] = []
            if entry["kind"] == "learning":
                cid = entry["content_id"]
                base = base_items.get(cid)
                if base is not None:
                    deps.extend(dependencies_of(base))
                saved = self.items.get(cid)
                if saved is not None:
                    deps.extend(effective_dependencies(self.learning, saved))
            else:
                deps.extend(dependencies_of(entry))
            for dep in dict.fromkeys(deps):
                dep_eid = self.learning_entries.get(dep, dep)
                if dep_eid in enrolled_set and dep_eid != eid:
                    dependents_of.setdefault(dep_eid, []).append(eid)

        direct_set = set(direct)
        found_dependents: set[str] = set()
        queue = list(direct)
        while queue:
            current = queue.pop(0)
            for nxt in dependents_of.get(current, ()):
                if nxt not in direct_set and nxt not in found_dependents:
                    found_dependents.add(nxt)
                    queue.append(nxt)

        dependents = [eid for eid in enrolled_order if eid in found_dependents]
        effective = (
            [eid for eid in enrolled_order if eid in (direct_set | found_dependents)]
            if cascade_dependents
            else list(direct)
        )
        return {
            "direct_entry_ids": direct,
            "dependent_entry_ids": dependents,
            "entry_ids": effective,
            "direct_count": len(direct),
            "dependent_count": len(dependents),
            "total_count": len(effective),
            "cascade_dependents": cascade_dependents,
        }, lookup

    def preview_removal(self, entry_ids, *, cascade_dependents=False, route_id=None):
        """Return a read-only preview of enrolled items to remove and affected enrolled dependents."""
        return self._removal_plan(entry_ids, cascade_dependents=cascade_dependents, route_id=route_id)[0]

    def removal_record_count(self, entry_ids, *, route_id=None):
        """Impact of the preview's exact effective removal, without re-planning or writing."""
        from .learning_removal import count_removal_records
        rid = self._route_key(route_id)
        local = self._route_view(rid).entries
        return count_removal_records(self.store.queries, (local.get(eid) or self.entries[eid] for eid in entry_ids))

    def remove_entries(self, entry_ids, *, cascade_dependents=False, route_id=None):
        """Remove enrolled items from the plan and clear their stored learning and review records."""
        plan, lookup = self._removal_plan(entry_ids, cascade_dependents=cascade_dependents, route_id=route_id)
        if not plan["entry_ids"]:
            return {
                **plan,
                "removed_entry_ids": [],
                "removed_learning": [],
                "removed_kana": [],
                "removed_references": [],
                "deleted_rows": {},
            }
        result = self.store.remove_study_path_entries(self, [lookup[eid] for eid in plan["entry_ids"]])
        return {**plan, **result}

    def change_entries(self, entry_ids, removal_ids, *, expected, cascade_dependents=False, route_id=None,
                       expected_record_count=None):
        """Commit exactly the previewed additions and/or removals in one transaction."""
        def prepare():
            states = self._states_for(self._route_key(route_id))
            rem, lookup = self._removal_plan(removal_ids, cascade_dependents=cascade_dependents,
                                             states=states, route_id=route_id)
            plan = self._entry_plan(entry_ids, states=states, route_id=route_id, removing=rem["entry_ids"])
            preview, order, _ = plan
            if selection_change_key(preview, rem) != expected:
                raise ValueError(SELECTION_CHANGED)
            entries = [lookup[eid] for eid in rem["entry_ids"]]
            if expected_record_count is not None:
                from .learning_removal import count_removal_records
                if count_removal_records(self.store.queries, entries) != expected_record_count:
                    raise ValueError(SELECTION_CHANGED)
            # A removed entry must not make a partially re-enrolled section look complete.
            after_removal = {**states, **dict.fromkeys(rem["entry_ids"], "new")}
            return entries, (preview, order, after_removal) if order else None

        def enroll(plan):
            return self._apply_entry_plan(plan, enroll=self.learning._enroll_in_transaction,
                                          start_learning=True, route_id=route_id)

        return self.store.change_study_path_entries(self, prepare, enroll)

    def reference_entry(self, entry_id, route_id=None):
        """Return one reference's saved state without enrolling its siblings."""
        rid = self._route_key(route_id)
        view = self._route_view(rid)
        entry = view.entries.get(entry_id)
        if not entry or entry["kind"] != "reference":
            raise ValueError("参考项无效。")
        section = view.by_id[view.entry_sections[entry_id]]
        states = self._entry_states() if rid == CORE_ROUTE_ID else self._states_for(rid)
        return {**deepcopy(entry), "state": states[entry_id],
                "section_id": section["id"], "section_title": section["title"]}

    def next_reference_entry(self, route_id=None):
        """Resume the first unread enrolled reference in catalogue order."""
        rid = self._route_key(route_id)
        view = self._route_view(rid)
        states = self._entry_states() if rid == CORE_ROUTE_ID else self._states_for(rid)
        for entry in view.entries.values():
            if entry["kind"] == "reference" and states[entry["id"]] == "added":
                section = view.by_id[view.entry_sections[entry["id"]]]
                return {**deepcopy(entry), "state": "added", "section_id": section["id"],
                        "section_title": section["title"]}
        return None

    def mark_reference_entry_read(self, entry_id, route_id=None):
        """Acknowledge only the displayed, already enrolled reference.

        This is deliberately stricter than the legacy section-level browsing
        action. Opening or completing one item must never add or read siblings.
        reference_read is item-level: every route sees the reference as read.
        """
        entry = self._route_view(self._route_key(route_id)).entries.get(entry_id)
        state = self._state()
        if (not entry or entry["kind"] != "reference"
                or entry_id not in state["reserved_entries"]):
            raise ValueError("只能标记已加入的参考项。")
        if entry_id in state["reference_read"]:
            return False
        state["reference_read"].append(entry_id)
        self.store.set_setting(PATH_SETTING, state)
        return True

    def mark_reference_read(self, section_id, route_id=None):
        state = self._state()
        section = self._route_view(self._route_key(route_id)).by_id[section_id]
        refs = [e["id"] for e in section["entries"] if e["kind"] == "reference"]
        if not refs:
            return
        reserved = set(state["reserved_entries"])
        selected_refs = [eid for eid in refs if eid in reserved]
        if selected_refs:
            # An entry-level selection must remain exact when its reference
            # page is later marked read. Do not silently enroll its siblings.
            refs = selected_refs
        else:
            # Directly browsing a wholly unselected section and explicitly
            # marking that section read retains the existing whole-section UI.
            if route_id is None:
                self.add_sections([section_id])
            else:
                self.add_sections([section_id], route_id=route_id)
            state = self._state()
        state["reference_read"] = list(dict.fromkeys([*state["reference_read"], *refs]))
        self.store.set_setting(PATH_SETTING, state)

    def kana_advancement_targets(self, kinds, *, now=None, pending=_UNREAD, stages=None, lazy_questions=False,
                                 cards=None, unavailable=None, route_id=None):
        """Read-only unlocked, ungraded directions shared by home and resume.

        cards (scheduling_cards(aliases=True)) and unavailable (item controls)
        may come from the caller's same synchronous read; None reads live.
        Candidates are the kana entries of every enabled route (union by
        identity), or of route_id only when given.
        """
        from .domain import _adaptive_stages, _ADAPTIVE_LEVELS
        kinds = [kind for kind in kinds if kind not in WORD_SKILLS and _ADAPTIVE_LEVELS[kind] > 0]
        if not kinds:
            return []
        now = _utc(now)
        pending = self.store.load_session_progress(lane="main", lazy_questions=lazy_questions) if pending is _UNREAD else pending
        active = {(q.content_id, q.kind, q.script) for q in
                  (pending["questions"][pending["question_index"]:] if pending else [])
                  if question_allowed(q)}
        cards = {(r["content_id"], r["skill"], r["script"]): r for r in
                 (self.store.scheduling_cards(aliases=True) if cards is None else cards)}
        unavailable = self.store.unavailable_content_ids(now) if unavailable is None else unavailable
        from .kana_routing import identity
        occupied = {identity(self.store, cid, kind, script) for cid, kind, script in active}
        reviewed = {(cid, script) for (cid, _, script), card in cards.items() if card["review_count"] > 0}
        blocked = active | cards.keys()
        stages = stages if stages is not None else {
            script: _adaptive_stages(self.store, script, now) for script in ("hiragana", "katakana")}
        targets = []
        for entry in self._kana_entries(route_id, order="entries"):
            cid, script = entry["content_id"], entry.get("script")
            if (entry["kind"] != "kana" or (cid, script) not in reviewed
                    or cid in unavailable):
                continue
            stage = stages[script].get(cid, 0)
            for kind in kinds:
                if (_ADAPTIVE_LEVELS[kind] <= stage and (cid, kind, script) not in blocked
                        and identity(self.store, cid, kind, script) not in occupied
                        and direction_allowed(cid, kind, script)):
                    targets.append((entry, kind, stage))
        return targets

    def ensure_kana_queue(self, kinds, *, audio_available=False, handwriting_available=False, now=None,
                          lazy_questions=False, plan=None, route_id=None):
        """Append exact reserved script identities, retaining old snapshots/drafts.

        Current settings are authoritative. An unavailable stimulus leaves the
        reservation visible for later, without inventing a question or success.
        plan: a worker's KanaQueuePlan for these same inputs. It is committed
        only while KanaQueuePlan.current holds; otherwise the queue is assembled
        here again (identical to passing no plan). A worker plan always covers
        the route union, so a route_id (one route only) assembles here.
        """
        from .kana_dependency_repair import ensure_kana_prerequisites
        requested_kinds, kinds = _kana_queue_kinds(kinds, audio_available, handwriting_available)
        def with_prerequisites(result):
            repaired = ensure_kana_prerequisites(self.repo, self.store, kinds, now=now,
                audio_available=audio_available, handwriting_available=handwriting_available,
                lazy_questions=lazy_questions)
            from .kana_context_words import ensure_kana_context_word
            context = ensure_kana_context_word(self.repo, self.store, requested_kinds,
                audio_available=audio_available, now=now)
            return {"added": result["added"] + repaired["added"] + context["added"],
                    "session_id": result["session_id"] or repaired["session_id"] or context["session_id"]}
        if not kinds:
            return with_prerequisites({"added": 0, "session_id": None})
        if plan is not None and (route_id is not None or not plan.current(
                self.store, requested_kinds, audio_available, handwriting_available, lazy_questions)):
            plan = None
        if plan is None:
            if route_id is None:
                plan = self.plan_kana_queue(requested_kinds, audio_available=audio_available,
                    handwriting_available=handwriting_available, now=now, lazy_questions=lazy_questions)
            else:
                plan = self.plan_kana_queue(requested_kinds, audio_available=audio_available,
                    handwriting_available=handwriting_available, now=now, lazy_questions=lazy_questions,
                    route_id=route_id)
        now = plan.now
        if plan.prepared is None:
            return with_prerequisites({"added": 0, "session_id": None})
        old_lane = self.store.practice_lane
        self.store.practice_lane = "main"
        try:
            if plan.session_id:
                sid = plan.session_id
                token = plan.append_token if plan.append_token is not None else self.store.session_append_token(sid)
                self.store.append_prepared_session(sid, plan.prepared, expected_token=token,
                    distinct_scripts=True, curriculum_directions=True, now=now)
            else:
                sid = self.store.start_prepared_session(plan.prepared, now=now)
                self.store.save_session_progress(sid, 0, 0, state={})
        finally:
            self.store.practice_lane = old_lane
        return with_prerequisites({"added": plan.count, "session_id": sid})

    def plan_kana_queue(self, kinds, *, audio_available=False, handwriting_available=False, now=None,
                        lazy_questions=False, route_id=None) -> KanaQueuePlan:
        """Read-only half of ensure_kana_queue: candidates, templates and snapshot.

        Nothing here writes; it runs on the UI connection or a worker's own one.
        Candidates: reserved kana of every enabled route (union by identity,
        all enabled routes), or of route_id only when given.
        """
        from .domain import (_adaptive_stages, _adaptive_new_kinds,
                             _eligible_kana, _check_build_cancelled, prepare_session_snapshot)
        requested_kinds, kinds = _kana_queue_kinds(kinds, audio_available, handwriting_available)
        now = _utc(now)
        # One read of item controls, card projection and adaptive stages for
        # this queue pass; nothing below writes before the final append.
        unavailable = self.store.unavailable_content_ids(now)
        reserved = set(self._state()["reserved_entries"])
        pending = self.store.load_session_progress(lane="main", lazy_questions=lazy_questions)
        active = (set(question_identities(pending["questions"], pending["question_index"],
                                         excluded_kinds=WORD_SKILLS)) if pending else set())
        active_scripts = {(cid, script) for cid, _, script in active}
        reviewed = {(r["content_id"], r["script"]) for r in self.store.queries.reviewed_kana_rows()}
        targets = [e for e in self._kana_entries(route_id, order="sections") if e["kind"] == "kana"
                   and e["id"] in reserved and (e["content_id"], e["script"]) not in reviewed | active_scripts
                   and e["content_id"] not in unavailable]
        seed, questions = secrets.randbits(32), []
        audio_candidates = None
        from .kana_routing import identity, candidate_cards, deduplicate_questions, project_cards
        projected = project_cards(self.store, aliases=True)
        stages = {script: _adaptive_stages(self.store, script, now) for script in ("hiragana", "katakana")}
        occupied = {identity(self.store, cid, kind, script) for cid, kind, script in active}
        # Group competing directions by ability before creating prompts,
        # distractors or handwriting metadata. Each card uses its own RNG
        # seeded with the same session seed, independent of discarded peers.
        cards = None
        if PER_PASS_CARDS:
            from .domain import KanaCardPass
            cards = KanaCardPass(self.repo, self.store, seed=seed, now=now)
            catalogue = cards.catalogue
            def build(cid, kind, script):
                return cards.targets([cid], kind, script)
        else:
            build, catalogue = card_builder(self.repo, self.store, seed=seed, now=now)

        def can_build(content_id, kind, script):
            nonlocal audio_candidates
            if identity(self.store, content_id, kind, script) in occupied:
                return False
            if not direction_allowed(content_id, kind, script):
                _check_build_cancelled(self.store)
                return False
            if kind != "kana_handwriting":
                return True
            if audio_candidates is None:
                # Advancement can repeatedly offer an intrinsically ambiguous
                # isolated sound (e.g. お/を). The single-skill builder already
                # excludes it, but would reread the entire catalogue each time.
                # Use that same predicate once per visit; retain no stale cache
                # across repository or settings changes. Other builders keep
                # their original eligibility and choice generation unchanged.
                rows = catalogue() if catalogue is not None else self.repo.kana_list()
                audio_candidates = {
                    alphabet: {row.get("id", row.get("entry_id")) for row in rows
                               if _eligible_kana(row, alphabet, True, audio_only=True)}
                    for alphabet in ("hiragana", "katakana")}
            eligible = content_id in audio_candidates[script]
            if not eligible:
                # The skipped builder would still honor a worker cancellation.
                _check_build_cancelled(self.store)
            return eligible

        # Reuse existing due cards without bringing future reviews forward.
        for card in candidate_cards(self.store, kinds, now, cards=projected, stages=stages):
            if datetime.fromisoformat(card["due_at_utc"]) > now:
                continue
            cid, script, kind = card["content_id"], card["script"], card["skill"]
            if (kind not in kinds or (cid, kind, script) in active
                    or cid in unavailable):
                continue
            if not can_build(cid, kind, script):
                continue
            made = build(cid, kind, script)
            for q in made:
                q.metadata.update(study_path_due_v1=True, not_before_utc=card["due_at_utc"])
                q.metadata["practice_config"].update(schedule_mode="spaced", kinds=kinds, rounds=1)
            questions.extend(made)
        for entry in targets:
            cid, script = entry["content_id"], entry["script"]
            selected = _adaptive_new_kinds(kinds, stages[script].get(cid, 0))
            for kind in selected:
                card = self.store.get_scheduling_card(cid, kind, script)
                if card and card.get("suspended"):
                    continue
                if not can_build(cid, kind, script):
                    continue
                made = build(cid, kind, script)
                for q in made:
                    q.metadata.update(kana_intro_v1=True, kana_familiarity_v1=True, study_path_entry=entry["id"],
                                      schedule_mode="spaced", adaptive_policy="scaffold-v1",
                                      adaptive_stage=stages[script].get(cid, 0))
                    q.metadata["practice_config"].update(schedule_mode="spaced", adaptive=True,
                        kinds=kinds, requested_script=script, rounds=1)
                questions.extend(made)
        # Initial enrollment is not the only opportunity to unlock a direction.
        # Later independent recalls can support typing/grid/writing while the
        # original cards retain their own due dates. Include legacy learned
        # symbols too: the path already treats them as enrolled/completed.
        for entry, kind, stage in self.kana_advancement_targets(kinds, now=now, pending=pending, stages=stages,
                                                                cards=projected, unavailable=unavailable,
                                                                route_id=route_id):
            cid, script = entry["content_id"], entry["script"]
            if not can_build(cid, kind, script):
                continue
            made = build(cid, kind, script)
            for q in made:
                q.metadata.update(study_path_entry=entry["id"], schedule_mode="spaced",
                                  adaptive_policy="scaffold-v1", adaptive_stage=stage)
                q.metadata["practice_config"].update(schedule_mode="spaced", adaptive=True,
                    kinds=kinds, requested_script=script, rounds=1)
            questions.extend(made)
        questions = deduplicate_questions(self.store, questions, now, new_abilities=True)
        if cards is not None:
            rendered = []
            for target in questions:
                question, = cards.questions(target.content_id, target.kind, target.script)
                config = question.metadata["practice_config"]
                config.update(target.metadata["practice_config"])
                question.metadata.update(target.metadata, practice_config=config)
                rendered.append(question)
            questions = rendered
        prepared = prepare_session_snapshot(questions, seed) if questions else None
        return KanaQueuePlan(tuple(requested_kinds), bool(audio_available), bool(handwriting_available),
                             bool(lazy_questions), now, pending["session_id"] if pending and questions else None,
                             prepared, len(questions))
