"""Web handlers for AI Service Settings, Budget, AI Tutor, and AI Custom Materials (M3).

Directly reuses the local tutor, material workflow and share inbox services.
"""
from __future__ import annotations

from typing import Any

from ..ai_assistant.service import AIAssistantAppService
from ..ai_connection import AUTH_MODES, OUTPUT_MODES, PRESETS, PROTOCOLS, load_connection
from ..ai_settings.model import CONNECTION_SETTING
from ..material_budget import DEFAULT_LIMITS, policy_for
from ..tutor.service import TutorAppService
from .actor import WebRuntime
from .serialize import to_jsonable
from .shell import WebShellController


TUTOR_CHAT_UNAVAILABLE = "Web 版助教聊天暂不可用。"


def register_ai_handlers(shell: WebShellController) -> None:
    def _load_conn(runtime: WebRuntime) -> dict[str, Any]:
        return load_connection(runtime.store.get_setting(CONNECTION_SETTING, {}))

    def _tutor_svc(runtime: WebRuntime) -> TutorAppService:
        return TutorAppService(runtime.store, runtime.learning_store)

    def _assistant_svc(runtime: WebRuntime) -> AIAssistantAppService:
        return AIAssistantAppService(runtime.store, runtime.learning_store)

    # --- AI Service & Budget Settings ---

    def open_ai_settings(runtime: WebRuntime, params: dict[str, Any]) -> None:
        conn = _load_conn(runtime)
        safe_conn = {k: v for k, v in (conn or {}).items() if k != "api_key"}
        has_key = bool(runtime.store.get_setting("ai_credentials_present", False) or (conn or {}).get("has_key"))
        shell.navigate(
            runtime,
            "ai_service",
            "AI 服务设置",
            {
                "connection": to_jsonable(safe_conn),
                "has_key": has_key,
                "presets": to_jsonable(PRESETS),
                "protocols": to_jsonable(PROTOCOLS),
                "auth_modes": to_jsonable(AUTH_MODES),
                "output_modes": to_jsonable(OUTPUT_MODES),
            },
            view_key=("ai_service", None),
            replace=bool(params.get("in_place", False)),
        )

    def save_ai_settings(runtime: WebRuntime, params: dict[str, Any]) -> None:
        runtime.store.set_setting(CONNECTION_SETTING, {k: v for k, v in params.items() if k != "api_key"})
        shell.toast("AI 连接设置已保存。")
        open_ai_settings(runtime, {"in_place": True})

    def open_budget_settings(runtime: WebRuntime, params: dict[str, Any]) -> None:
        policy = policy_for(runtime.store, _load_conn(runtime))
        shell.navigate(
            runtime,
            "material_budget_settings",
            "AI 费用与额度设置",
            {
                "policy": to_jsonable(policy),
                "defaults": to_jsonable(DEFAULT_LIMITS),
            },
            view_key=("material_budget_settings", None),
            replace=bool(params.get("in_place", False)),
        )

    # --- AI Tutor ---

    def open_tutor_center(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        profile, _ = _tutor_svc(runtime).load_profile({}, {})
        conn = _load_conn(runtime)
        shell.navigate(
            runtime,
            "tutor_center",
            "AI 助教",
            {
                "configured": bool((conn or {}).get("endpoint") or (conn or {}).get("base_url")),
                "profile": to_jsonable(profile),
                "chat_available": False,
                "chat_message": TUTOR_CHAT_UNAVAILABLE,
            },
            view_key=("tutor_center", None),
        )

    def open_tutor_profile(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        profile, _ = _tutor_svc(runtime).load_profile({}, {})
        shell.navigate(
            runtime,
            "tutor_profile",
            "助教学习画像",
            {"profile": to_jsonable(profile)},
            view_key=("tutor_profile", None),
        )

    def open_tutor_chat(runtime: WebRuntime, params: dict[str, Any]) -> None:
        question_id = str(params.get("question_id") or "")
        shell.navigate(
            runtime,
            "tutor_chat",
            TUTOR_CHAT_UNAVAILABLE,
            {
                "question_id": question_id,
                "messages": [],
                "configured": False,
                "available": False,
                "message": TUTOR_CHAT_UNAVAILABLE,
            },
            view_key=("tutor_chat", question_id or "general"),
            replace=bool(params.get("in_place", False)),
        )

    def send_tutor_message(_runtime: WebRuntime, _params: dict[str, Any]) -> None:
        raise ValueError(TUTOR_CHAT_UNAVAILABLE)

    # --- AI Custom Materials Center ---

    def open_ai_center(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        svc = _assistant_svc(runtime)
        wf = svc.material_workflow()
        tasks = wf.list()
        shell.navigate(
            runtime,
            "ai_center",
            "AI 自定义学习材料",
            {
                "task_count": len(tasks),
                "tasks": to_jsonable(tasks[:20]),
                "configured": bool((_load_conn(runtime) or {}).get("endpoint")),
            },
            view_key=("ai_center", None),
        )

    def open_ai_form(runtime: WebRuntime, params: dict[str, Any]) -> None:
        shell.navigate(
            runtime,
            "ai_form",
            "生成学习材料",
            {
                "topic": str(params.get("topic") or ""),
                "source_text": str(params.get("source_text") or ""),
                "target_id": str(params.get("target_id") or ""),
            },
            view_key=("ai_form", params.get("target_id") or "new"),
        )

    def open_material_tasks(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        wf = _assistant_svc(runtime).material_workflow()
        tasks = wf.list()
        shell.navigate(
            runtime,
            "material_tasks",
            "材料生成任务",
            {"tasks": to_jsonable(tasks)},
            view_key=("material_tasks", None),
        )

    def open_ai_inbox(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        from ..ai_materials import AIMaterialStore

        store = AIMaterialStore(runtime.store)
        proposals = store.list_proposals()
        shell.navigate(
            runtime,
            "ai_inbox",
            "待审核材料",
            {"proposals": to_jsonable(proposals)},
            view_key=("ai_inbox", None),
        )

    def open_share_inbox(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        from ..material_share import MaterialShareStore

        store = MaterialShareStore(runtime.store)
        items = store.list()
        shell.navigate(
            runtime,
            "material_share_inbox",
            "共享材料收件箱",
            {"items": to_jsonable(items)},
            view_key=("material_share_inbox", None),
        )

    shell.register_action("ai_settings.open", open_ai_settings)
    shell.register_action("ai_settings.save", save_ai_settings)
    shell.register_action("ai_settings.budget_open", open_budget_settings)
    shell.register_action("tutor.open", open_tutor_center)
    shell.register_action("tutor.profile", open_tutor_profile)
    shell.register_action("tutor.chat", open_tutor_chat)
    shell.register_action("tutor.send", send_tutor_message)
    shell.register_action("ai.open_center", open_ai_center)
    shell.register_action("ai.open_form", open_ai_form)
    shell.register_action("ai.open_tasks", open_material_tasks)
    shell.register_action("ai.open_inbox", open_ai_inbox)
    shell.register_action("ai.open_share_inbox", open_share_inbox)
