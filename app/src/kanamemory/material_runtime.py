"""Thin outer runtime bridge for material study, references and share inbox (design 13, S7.3).

Holds:
- ``app._material_page``: frozen ``MaterialPageBinding`` snapshotted on ``BackStack``.
- ``app._material_runtime``: mutable ``MaterialRuntimeState`` (file_busy flag,
  share_sync_error flag, reference draft debouncer — never rolled back).

Imports neither Toga nor ui_components nor app. Read-only ``peek_*`` helpers
never mutate an uninitialised object.
"""
from __future__ import annotations

from dataclasses import replace

from .materials.model import MaterialPageBinding, MaterialRuntimeState
from .materials.service import MaterialAppService


# --- Page-bound snapshot accessors -----------------------------------------------------------------------

def peek_page_binding(app) -> MaterialPageBinding | None:
    binding = getattr(app, "_material_page", None)
    return binding if isinstance(binding, MaterialPageBinding) else None


def page_binding(app) -> MaterialPageBinding:
    binding = peek_page_binding(app)
    return binding if binding is not None else MaterialPageBinding()


def _replace_page(app, **changes) -> MaterialPageBinding:
    updated = replace(page_binding(app), **changes)
    app._material_page = updated
    return updated


def begin_selection_page(app):
    context = object()
    _replace_page(app, selection_context=context)
    return context


def selection_context(app):
    binding = peek_page_binding(app)
    return binding.selection_context if binding is not None else None


def study_id(app) -> str | None:
    binding = peek_page_binding(app)
    return binding.study_id if binding is not None else None


def set_study_id(app, identity: str | None) -> None:
    _replace_page(app, study_id=identity)


def begin_lesson_revision_page(app):
    owner = object()
    _replace_page(app, lesson_revision_owner=owner)
    return owner


def lesson_revision_owner(app):
    binding = peek_page_binding(app)
    return binding.lesson_revision_owner if binding is not None else None


def begin_enrollment_page(app, *, identity: str, preview):
    context = {"id": identity, "preview": preview}
    _replace_page(app, enrollment_context=context)
    return context


def enrollment_context(app):
    binding = peek_page_binding(app)
    return binding.enrollment_context if binding is not None else None


def ability_controls(app):
    binding = peek_page_binding(app)
    return binding.ability_controls if binding is not None else None


def set_ability_controls(app, controls) -> None:
    _replace_page(app, ability_controls=controls)


def begin_admission_page(app):
    context = object()
    _replace_page(app, admission_context=context)
    return context


def admission_context(app):
    binding = peek_page_binding(app)
    return binding.admission_context if binding is not None else None


def admission_controls(app):
    binding = peek_page_binding(app)
    return binding.admission_controls if binding is not None else None


def set_admission_controls(app, controls) -> None:
    _replace_page(app, admission_controls=controls)


def begin_reference_form(app, *, key: str, note, saved_text: str | None, save_draft):
    owner = object()
    _replace_page(
        app,
        reference_owner=owner,
        reference_save=save_draft,
        reference_feedback=(owner, key, note, saved_text),
    )
    return owner


def reference_owner(app):
    binding = peek_page_binding(app)
    return binding.reference_owner if binding is not None else None


def reference_save(app):
    binding = peek_page_binding(app)
    return binding.reference_save if binding is not None else None


def clear_reference_save(app) -> None:
    if peek_page_binding(app) is not None:
        _replace_page(app, reference_save=None)


def reference_feedback(app):
    binding = peek_page_binding(app)
    return binding.reference_feedback if binding is not None else None


def begin_senses_page(app):
    owner = object()
    _replace_page(app, sense_owner=owner)
    return owner


def sense_owner(app):
    binding = peek_page_binding(app)
    return binding.sense_owner if binding is not None else None


# --- Runtime-scoped state accessors ----------------------------------------------------------------------

def peek_runtime(app) -> MaterialRuntimeState | None:
    rt = getattr(app, "_material_runtime", None)
    return rt if isinstance(rt, MaterialRuntimeState) else None


def runtime(app) -> MaterialRuntimeState:
    rt = peek_runtime(app)
    if rt is None:
        rt = MaterialRuntimeState()
        app._material_runtime = rt
    return rt


def file_busy(app) -> bool:
    rt = peek_runtime(app)
    return rt.file_busy if rt is not None else False


def set_file_busy(app, value: bool) -> None:
    runtime(app).file_busy = bool(value)


def share_sync_error(app) -> bool:
    rt = peek_runtime(app)
    return rt.share_sync_error if rt is not None else False


def set_share_sync_error(app, value: bool) -> None:
    runtime(app).share_sync_error = bool(value)


def peek_reference_draft(app):
    rt = peek_runtime(app)
    return rt.reference_draft if rt is not None else None


def ensure_reference_draft_debouncer(app, on_due):
    """Return the reference DraftDebouncer, or None when no loop.call_later exists."""
    existing = peek_reference_draft(app)
    if existing is not None:
        return existing
    loop = getattr(app, "loop", None)
    if loop is None or not callable(getattr(loop, "call_later", None)):
        return None
    from .draft_debounce import DraftDebouncer, loop_scheduler

    draft = DraftDebouncer(loop_scheduler(loop), on_due)
    runtime(app).reference_draft = draft
    return draft


# --- Service & coordination helpers ----------------------------------------------------------------------

def service(app) -> MaterialAppService:
    return MaterialAppService(
        app.store,
        getattr(app, "learning_store", None),
        repo=getattr(app, "repo", None),
        example_store_getter=getattr(app, "example_store", None),
    )


def reader_active(app, context, reader_service):
    return (app.page == "material_reader" and selection_context(app) is context
            and app.store is reader_service.store)


def course_reader_actions(app, active):
    """Leave a paused course for a private text. Never retain the text in a wait page."""
    from .material_input import LOCAL_READER, reader_anchor
    from .materials.clips import with_notice

    if not callable(getattr(app, "show_local_reading", None)):
        return ()

    def open_form(widget):
        if active():
            app.show_local_reading(widget)

    fallback = (("本地阅读与摘录", open_form),)
    if not callable(getattr(app, "show_material_reader", None)):
        return fallback
    try:
        text = with_notice(service(app).local_source)()
    except ValueError:
        return fallback
    if not text.strip():
        return fallback
    anchor = reader_anchor(LOCAL_READER, text)

    def resume(listen):
        def open_reader(_widget):
            if active():
                app.show_material_reader(anchor, listen_first=listen, from_wait=True)
        return open_reader

    actions = (("继续读上次原稿", resume(False)),)
    if getattr(getattr(app, "platform", None), "tts_ready", False):
        actions += (("先听上次原稿", resume(True)),)
    return actions


def saved_listening_action(app, owner):
    """Bind a library shortcut to this profile and draft without retaining the text."""
    from .learning_runtime import library_query_control
    from .material_input import LOCAL_READER, reader_anchor
    from .materials.clips import with_notice

    if (not getattr(getattr(app, "platform", None), "tts_ready", False)
            or not callable(getattr(app, "show_material_reader", None))):
        return None
    store = app.store
    try:
        text = with_notice(service(app).local_source)()
    except ValueError:
        return None
    if not text.strip():
        return None
    anchor = reader_anchor(LOCAL_READER, text)

    def open_reader(_widget):
        if app.page == "learning_library" and app.store is store and library_query_control(app) is owner():
            app.show_material_reader(anchor, listen_first=True)

    return open_reader


def sync_shared_material_rows(app, *, sync: bool = True) -> list[dict]:
    svc = service(app)
    set_share_sync_error(app, False)
    if sync:
        read = getattr(app.platform, "pending_material_shares", None)
        try:
            incoming = read() if callable(read) else []
            if incoming:
                for identity in svc.ingest_shared_materials(incoming):
                    app.platform.acknowledge_material_share(identity)
        except Exception:
            # Native entries remain pending; already committed IDs dedupe on retry.
            set_share_sync_error(app, True)
    return svc.list_active_shared_materials()


def restore_material_study(app) -> bool:
    identity = study_id(app)
    if identity is None:
        return False
    app.show_material_study(identity)
    return True
