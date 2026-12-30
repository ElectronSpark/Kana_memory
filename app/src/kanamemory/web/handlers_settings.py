"""Web handlers for Settings hub, Learning Settings, Prompt Settings, General/Audio Settings, and Notices."""
from __future__ import annotations

from typing import Any

from ..app_views.service import PitchSettingsService
from ..build_info import BUILD_DATE, VERSION
from ..learning.service import LearningViewService, SENTENCE_READING_KIND
from ..intro_batch import validate_sizes
from ..learning_questions import KIND_LABELS
from .actor import WebRuntime
from .shell import WebShellController


def register_settings_handlers(shell: WebShellController) -> None:
    def show_settings_hub(runtime: WebRuntime, _identity: Any = None) -> None:
        shell.navigate(
            runtime,
            "settings_hub",
            "设置",
            {
                "version": VERSION,
                "build_date": BUILD_DATE,
                "profile": runtime.content_profile(),
                "tts_ready": bool(runtime.platform.tts_ready),
                "tts_detail": runtime.platform.tts_detail,
            },
            view_key=("show_settings_hub", None),
            replace=True,
        )

    def show_learning_settings(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        lsvc = LearningViewService(runtime.store, runtime.learning_store, repo=runtime.repo)
        enabled = lsvc.saved_learning_kinds(KIND_LABELS)
        shell.navigate(
            runtime,
            "learning_settings",
            "课程题型与输入设置",
            {
                "kinds": [{"code": code, "label": label, "enabled": code in enabled} for code, label in KIND_LABELS.items()],
                "system_japanese": lsvc.system_japanese(),
                "intro_batch_sizes": lsvc.intro_batch_sizes(),
                "learning_steps_preset": lsvc.learning_steps_preset(),
            },
            view_key=("learning_settings", None),
            replace=bool(_params.get("in_place", False)),
        )

    def save_learning_settings(runtime: WebRuntime, params: dict[str, Any]) -> None:
        lsvc = LearningViewService(runtime.store, runtime.learning_store, repo=runtime.repo)
        # Some preference setters interrupt practice. Validate the entire edit first.
        chosen = None
        if "enabled" in params:
            kinds = params["enabled"]
            if not isinstance(kinds, list) or any(not isinstance(k, str) or k not in KIND_LABELS for k in kinds):
                shell.toast("请检查课程题型选择。")
                return
            chosen = list(dict.fromkeys(k for k in kinds if k != SENTENCE_READING_KIND))
            if not chosen:
                shell.toast("请至少保留一种启用的课程题型。")
                return
        if "system_japanese" in params and type(params["system_japanese"]) is not bool:
            shell.toast("请检查日语输入开关。")
            return
        if "learning_steps_preset" in params and not isinstance(params["learning_steps_preset"], str):
            shell.toast("请检查学习步骤设置。")
            return
        sizes = None
        if "word_batch" in params or "grammar_batch" in params:
            current = lsvc.intro_batch_sizes()
            proposed = dict(current)
            try:
                for family in ("word", "grammar"):
                    key = family + "_batch"
                    if key in params:
                        value = params[key]
                        if isinstance(value, str) and value.isascii() and value.isdecimal():
                            value = int(value)
                        proposed[family] = value
                sizes = validate_sizes(proposed)
            except ValueError:
                shell.toast("请填写整数，单词每批 1–8 个，语法每批 1–3 个。")
                return
        if chosen is not None and set(chosen) != set(lsvc.saved_learning_kinds(KIND_LABELS)):
            lsvc.set_learning_kinds(chosen)
        if "system_japanese" in params and params["system_japanese"] != lsvc.system_japanese():
            lsvc.set_system_japanese(params["system_japanese"])
        if sizes is not None and sizes != current:
            lsvc.set_intro_batch_sizes(sizes["word"], sizes["grammar"])
        if "learning_steps_preset" in params and isinstance(params["learning_steps_preset"], str):
            lsvc.set_learning_steps_preset(params["learning_steps_preset"])
        shell.toast("课程设置已保存。")
        show_learning_settings(runtime, {"in_place": True})

    def show_prompt_settings(runtime: WebRuntime, params: dict[str, Any]) -> None:
        lsvc = LearningViewService(runtime.store, runtime.learning_store, repo=runtime.repo)
        prefs = lsvc.prompt_preferences()
        shell.navigate(
            runtime,
            "prompt_settings",
            "题干注音与调号设置",
            {"preferences": prefs},
            view_key=("prompt_settings", None),
            replace=bool(params.get("in_place", False)),
        )

    def save_prompt_settings(runtime: WebRuntime, params: dict[str, Any]) -> None:
        lsvc = LearningViewService(runtime.store, runtime.learning_store, repo=runtime.repo)
        labels = {"furigana": "题干读音", "number": "数字标记"}
        invalid = [label for key, label in labels.items() if key in params and type(params[key]) is not bool]
        if invalid:
            shell.toast("请为" + "、".join(invalid) + "选择开启或关闭。")
            return
        cur = lsvc.prompt_preferences()
        if any(key in params for key in labels):
            lsvc.set_prompt_preferences(
                furigana=params.get("furigana", cur["furigana"]),
                number=params.get("number", cur["number"]),
            )
        shell.toast("题干显示设置已保存。")
        show_prompt_settings(runtime, {"in_place": True})

    def show_general_settings(runtime: WebRuntime, params: dict[str, Any]) -> None:
        pitch = PitchSettingsService(runtime.store).preferences()
        shell.navigate(
            runtime,
            "settings",
            "通用与语音设置",
            {
                "pitch": pitch,
                "capabilities": runtime.platform.capabilities.to_dict(),
                "version": VERSION,
                "build_date": BUILD_DATE,
            },
            view_key=("settings", None),
            replace=bool(params.get("in_place", False)),
        )

    def save_pitch_settings(runtime: WebRuntime, params: dict[str, Any]) -> None:
        fields = ("contour", "number")
        if any(key in params and type(params[key]) is not bool for key in fields):
            shell.toast("音调显示设置无效，请重新选择。")
            return
        if not any(key in params for key in fields):
            return
        svc = PitchSettingsService(runtime.store)
        cur = svc.preferences()
        svc.set_pitch_display(
            contour=params.get("contour", cur["contour"]),
            number=params.get("number", cur["number"]),
        )
        shell.toast("音调显示设置已保存。")
        show_general_settings(runtime, {"in_place": True})

    def toggle_simulate_no_tts(runtime: WebRuntime, params: dict[str, Any]) -> None:
        runtime.platform.update_capabilities({"simulate_no_tts": bool(params.get("enabled", False))})
        shell.toast("语音模拟设置已更新。")
        show_general_settings(runtime, {"in_place": True})

    def test_tts(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        if not runtime.platform.tts_ready:
            shell.toast(runtime.platform.tts_detail)
            return
        runtime.platform.speak("こんにちは。仮名記憶の音声テストです。", language="ja")

    def show_notices(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        notice_path = runtime.resources_dir / "NOTICE.txt"
        text = notice_path.read_text("utf-8", errors="replace") if notice_path.is_file() else "KanaMemory 开源许可与内容说明。"
        shell.navigate(
            runtime,
            "notices",
            "说明与许可",
            {"text": text, "version": VERSION, "build_date": BUILD_DATE},
            view_key=("notices", None),
        )

    shell.register_rebuilder("show_settings_hub", show_settings_hub)
    shell.register_action("settings.hub", show_settings_hub)
    shell.register_action("settings.learning_open", show_learning_settings)
    shell.register_action("settings.learning_save", save_learning_settings)
    shell.register_action("settings.prompt_open", show_prompt_settings)
    shell.register_action("settings.prompt_save", save_prompt_settings)
    shell.register_action("settings.general_open", show_general_settings)
    shell.register_action("settings.pitch_save", save_pitch_settings)
    shell.register_action("settings.simulate_no_tts", toggle_simulate_no_tts)
    shell.register_action("settings.test_tts", test_tts)
    shell.register_action("settings.notices", show_notices)
