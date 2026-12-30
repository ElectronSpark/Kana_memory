"""Pure page builders for voice/handwriting/pitch settings and model controls."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, NamedTuple

import kanamemory.ui_components as u

from ..model import ModelControlsModel, SettingsPageBinding, SettingsPageModel


@dataclass(frozen=True)
class SettingsPageHandles:
    binding: SettingsPageBinding
    children: tuple[Any, ...]


def build_model_controls(
    model: ModelControlsModel,
    *,
    on_download: Callable[..., Any],
    on_check: Callable[..., Any],
) -> Any:
    children: list[Any] = [u.label(model.status_text, size=12, color=u.GREEN, bold=True)]
    if model.compact_ready:
        return u.col(*children)
    if model.message:
        children.append(u.label(model.message, size=12, color=u.MUTED))
    actions: list[Any] = []
    if model.show_download:
        download = u.button(model.download_text, on_download, primary=True)
        download.enabled = model.download_enabled
        actions.append(download)
    if model.show_recheck:
        actions.append(u.button("重新检查模型", on_check))
    return u.col(*children, *actions, margin_bottom=4)


class CourseSpeechControls(NamedTuple):
    enabled: Any
    teaching: Any
    status: Any


def course_speech_controls(*, enabled, teaching, available, save):
    """Keep the controls at the last saved values on a failed or stale edit."""
    saved = (enabled, teaching)
    updating = True

    def change(widget, **kwargs):
        nonlocal saved, updating
        if updating:
            return
        value = (bool(use_pack.value), bool(slow.value))
        if value == saved:
            return
        updating = True
        try:
            if save(*value):
                saved = value
            else:
                use_pack.value, slow.value = saved
            slow.enabled = saved[0]
        finally:
            updating = False

    use_pack = u.switch("优先使用预生成日语语音", value=enabled, on_change=change)
    slow = u.switch("预生成语音使用教学语速", value=teaching, on_change=change)
    slow.enabled = enabled
    updating = False
    label = u.label(course_speech_status(available), size=13, color=u.MUTED, wrap=False)
    return CourseSpeechControls(use_pack, slow, label)


def course_speech_status(available):
    status = ("已载入课程语音包。仅在词义题中使用已审听的完整词头和例句。"
              if available else "当前未载入可用的课程语音包。开启后会保存偏好，仍用系统朗读。")
    return u.wrapped(status + "缺少对应语速时使用系统朗读。此设置不影响系统试播。", columns=40)


def build_settings_page(
    model: SettingsPageModel,
    *,
    model_controls_widget: Any,
    heading_builder: Callable[[str], Any],
    note_builder: Callable[[str], Any],
    entry_card_builder: Callable[..., Any],
    sample_label_widget: Any,
    on_pitch_change: Callable[..., Any],
    on_free_ink: Callable[..., Any],
    on_install_tts: Callable[..., Any],
    on_refresh_services: Callable[..., Any],
    on_open_tts_settings: Callable[..., Any],
    on_speak_japanese: Callable[..., Any],
    on_speak_chinese: Callable[[str], Any],
    on_export_backup: Callable[..., Any],
    on_import_backup: Callable[..., Any],
    on_convert_legacy: Callable[..., Any],
    on_export_previous: Callable[..., Any],
    on_delete_data: Callable[..., Any],
    on_notices: Callable[..., Any],
    on_manage_records: Callable[..., Any] | None = None,
    prompt_controls: tuple[Any, ...] = (),
) -> SettingsPageHandles:
    model_panel = u.col(model_controls_widget)
    settings_message = u.label(model.service_message, size=12, color=u.MUTED)
    pitch_contour_switch = u.switch(
        "高低线（- 高 / _ 低）",
        value=model.pitch_contour,
        on_change=on_pitch_change,
    )
    pitch_number_switch = u.switch(
        "数字调号",
        value=model.pitch_number,
        on_change=on_pitch_change,
    )
    binding = SettingsPageBinding(
        model_panel=model_panel,
        settings_message=settings_message,
        pitch_contour_switch=pitch_contour_switch,
        pitch_number_switch=pitch_number_switch,
        course_speech_status=prompt_controls.status if isinstance(prompt_controls, CourseSpeechControls) else None,
    )
    chinese_cards = [
        entry_card_builder(
            u.label(voice.title, size=17, bold=True),
            u.label(voice.detail, size=13, color=u.MUTED),
            u.button("试播 · " + voice.title, lambda w, lang=voice.language, **kw: on_speak_chinese(lang)),
            index=index,
        )
        for index, voice in enumerate(model.chinese_voices)
    ]
    children = (
        heading_builder("单词音高标注"),
        pitch_contour_switch,
        pitch_number_switch,
        note_builder(
            "两种标注可同时显示。- 表示高音，_ 表示低音；0 为无下降，n 为第 n 拍后下降。只标词典读法；不要求在答案中输入。"
        ),
        heading_builder("离线手写识别"),
        model_panel,
        note_builder("只处理笔迹；笔顺和美观评分不在本版范围。"),
        u.button("自由试写识别", on_free_ink),
        heading_builder("日语合成语音"),
        settings_message,
        note_builder("试播只检查系统朗读。本人版没有联网和录音权限，无法用麦克风录音或识词。即使系统能识别出词，也不能据此判定每一拍是否读对。"),
        note_builder("日语音包由系统管理，与手写模型分开。若试播失败，请检查系统语音设置，再点“重新检查声音”并重试。"),
        u.button("安装日语语音数据", on_install_tts, primary=True),
        note_builder(
            "在打开的语音页面选择日语／日本語并下载。若进入系统设置，请点首选语音引擎旁的齿轮 → 安装语音数据。完成后返回这里，重新检查并试播。"
        ),
        u.row(
            u.button("重新检查声音", on_refresh_services, flex=1, margin_right=6),
            u.button("系统语音设置", on_open_tts_settings, flex=1),
        ),
        sample_label_widget,
        u.button("试播日语", on_speak_japanese),
        *prompt_controls,
        heading_builder("普通话与香港粤语合成"),
        *chinese_cards,
        note_builder("字源及汉字详情中可按字朗读。系统自动选择多音字读法，声音数据由手机语音引擎管理。"),
        u.button("安装中文语音数据", on_install_tts, primary=True),
        note_builder("选择中文（中国）／Chinese (China)、粤语（香港）／Cantonese (Hong Kong) 下载；完成后返回并重新检查。"),
        u.button("重新检查语音包", on_refresh_services),
        heading_builder("数据与学习记录"),
        note_builder(
            "学习记录与词库分开保存。练习设置和未完成练习自动保留；未完成听写的笔迹仅保留在本机进度及手动备份中。"
        ),
        *([u.button("管理学习记录（范围导出 / 清理历史）", on_manage_records)] if on_manage_records is not None else ()),
        u.button("导出学习备份", on_export_backup),
        u.button("从文件恢复学习备份", on_import_backup),
        u.button("转换旧版学习记录", on_convert_legacy),
        u.button("导出恢复前备份", on_export_previous),
        u.button("删除学习数据", on_delete_data, color="#A62A37"),
        u.button("查看内容与许可说明", on_notices),
        u.label(model.version_footer, size=12, color=u.MUTED),
    )
    return SettingsPageHandles(binding=binding, children=children)
