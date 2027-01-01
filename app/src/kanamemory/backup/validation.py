"""Validate already decoded settings. No database, restore or registry mutation.

Keep the historical validation order. Unknown keys remain extensible, but
recognised versioned prefixes retain their own exact version and identity rules.
"""
from __future__ import annotations

import re
from typing import NoReturn


def fail(message: str) -> NoReturn:
    raise ValueError("备份无效：" + message)


def validate_setting(key: str, setting: object) -> None:
    """Check one named value after common key, JSON and legacy checks."""
    _learning(key, setting)
    _material_reader(key, setting)
    _material_records(key, setting)
    _retention_sources(key, setting)
    _feedback(key, setting)
    _retention_checks(key, setting)
    _practice(key, setting)


def _learning(key: str, setting: object) -> None:
    from ..arrangement.services import preferences as arrangement_preferences
    from .. import question_delta
    if key.startswith(question_delta.PREFIX):
        question_delta.validate(key, setting)
    if key == "history_compaction_v1":
        from ..record_management import validate_compaction_setting
        validate_compaction_setting(setting)
    if key == "new_dispatch_v1":
        from ..new_dispatch import validate
        validate(setting)
    if key == "explicit_learning_start_v1":
        from ..explicit_learning_start import validate
        validate(setting)
    from .. import intro_batch
    if key == intro_batch.SIZE_SETTING:
        intro_batch.validate_sizes(setting)
    if key == intro_batch.STATE_SETTING:
        intro_batch.validate_state(setting)
    if key == "study_path_v1":
        from ..study_path import validate_path_state
        validate_path_state(setting)
    from .. import content_library_rules
    if key == content_library_rules.RESTORED_HINT_SETTING:
        # Read-only hint of another registry: shape only.
        content_library_rules.validate_registry(setting)
    if key in arrangement_preferences.KEYS:
        # Study orientation and focus: strict shape.
        arrangement_preferences.validate_stored(key, setting)
    if key == "study_routes_v1":
        # Shape only: a route whose library is not installed here stays
        # and the page reads it as unavailable.
        from ..study_routes import validate_routes_state
        validate_routes_state(setting)
    if key == "kana_context_words_v1":
        from ..kana_context_words import validate_state
        validate_state(setting)
    if key == "kana_rule_probes_v1":
        from ..kana_rule_evidence import validate_rule_probe_state
        validate_rule_probe_state(setting)


def _material_reader(key: str, setting: object) -> None:
    if key == "shared_examples_v1":
        from ..example_store import validate_pack
        if validate_pack(setting)['status'] != 'reviewed':
            fail("备份中的例句必须是已启用的材料。")
    if key == "ai_materials_v1":
        from ..ai_materials import validate_ai_material_state
        validate_ai_material_state(setting)
    if key.startswith("material_input_"):
        from ..material_input import SETTING as MATERIAL_INPUT_SETTING, validate_origin
        if key != MATERIAL_INPUT_SETTING:
            fail("材料输入版本无效。")
        validate_origin(setting)
    if key == "material_reader_local_v1":
        from ..material_input import validate_local_source
        validate_local_source(setting)
    elif key == "material_reader_clips_v1":
        from ..materials.clips import validate as validate_clips
        validate_clips(setting)
    elif key.startswith("material_reader_"):
        from ..material_input import READER_SETTING, validate_reader_mark
        if key != READER_SETTING:
            fail("原文书签版本无效。")
        validate_reader_mark(setting)
    if key.startswith("material_selection_"):
        from ..material_input import SELECTION_SETTING, validate_selection
        if key != SELECTION_SETTING and re.fullmatch(re.escape(SELECTION_SETTING) + r":[a-f0-9]{64}", key) is None:
            fail("材料选择版本无效。")
        validate_selection(setting)


def _material_records(key: str, setting: object) -> None:
    if key.startswith("material_share_"):
        from ..material_share import PREFIX as SHARE_PREFIX, validate_record as validate_share_record
        share = validate_share_record(setting)
        if key != SHARE_PREFIX + share["id"]:
            fail("分享材料版本或标识无效。")
    if key.startswith('material_budget_'):
        from ..material_budget import SETTINGS, PREFIX as BUDGET_PREFIX, validate_settings, validate_ledger
        if key == SETTINGS:
            validate_settings(setting)
        else:
            ledger = validate_ledger(setting)
            if key != BUDGET_PREFIX + ledger['id']:
                fail('材料预算版本或标识无效。')
    if key.startswith("material_workflow_"):
        from ..material_workflow import validate_job, PREFIX as MATERIAL_WORKFLOW_PREFIX
        job = validate_job(setting)
        if key != MATERIAL_WORKFLOW_PREFIX + job["id"]:
            fail("材料任务版本或标识无效。")
    if key.startswith("material_verification_"):
        from ..material_verification import validate_report, PREFIX as MATERIAL_VERIFICATION_PREFIX
        report = validate_report(setting)
        if key != MATERIAL_VERIFICATION_PREFIX + report["id"]:
            fail("材料核验版本或标识无效。")
    if key.startswith("material_revision_"):
        from ..material_revision import validate_record, PREFIX as MATERIAL_REVISION_PREFIX
        revision = validate_record(setting)
        if key != MATERIAL_REVISION_PREFIX + revision["id"]:
            fail("材料修订版本或标识无效。")
    if key == 'material_usage_v1':
        from ..material_usage import validate as validate_material_usage
        validate_material_usage(setting)
    if key == 'material_source_decisions_v1':
        from ..material_source_resolution import validate as validate_material_sources
        validate_material_sources(setting)
    if key.startswith("material_study_"):
        from ..material_study import validate_state as validate_material_study, PREFIX as MATERIAL_STUDY_PREFIX
        study = validate_material_study(setting)
        if key != MATERIAL_STUDY_PREFIX + study["id"]:
            fail("材料学习记录版本或标识无效。")
    if key.startswith('material_pretest_'):
        from ..material_pretest import validate, receipt_key
        receipt = validate(setting)
        if key not in {receipt_key(receipt, first=True), receipt_key(receipt)}:
            fail('材料先测回执版本或标识无效。')
    if key.startswith('material_admission_'):
        from ..material_admission import validate, PREFIX as ADMISSION_PREFIX
        receipt = validate(setting)
        if key != ADMISSION_PREFIX + receipt['id']:
            fail('材料能力入学回执版本或标识无效。')


def _retention_sources(key: str, setting: object) -> None:
    if key.startswith('retention_ai_'):
        from ..retention_ai import validate, PREFIX as RETENTION_AI_PREFIX
        plan = validate(setting)
        if key != RETENTION_AI_PREFIX + plan['id']:
            fail('AI 检查建议记录版本或标识无效。')
    if key.startswith('retention_scope_form_'):
        from ..retention_scope_form import validate, PREFIX as SCOPE_FORMS
        form = validate(setting)
        if key != SCOPE_FORMS + form['id']:
            fail('检查范围草稿标识无效。')
    if key.startswith('retention_scope_ai_'):
        from ..retention_scope_ai import validate, PREFIX as SCOPE_AI
        plan = validate(setting)
        if key != SCOPE_AI + plan['id']:
            fail('范围建议标识无效。')
    if key.startswith('retention_source_guard_'):
        from ..retention_sources import validate_guard, guard_key
        guard = validate_guard(setting)
        if key != guard_key(guard['question_id']):
            fail('词典检查来源约束标识无效。')
    if key.startswith('retention_dialogue_'):
        from ..retention_dialogue import validate, validate_form, PREFIX as DIALOGUE, FORM_PREFIX as DIALOGUE_FORM
        form = key.startswith('retention_dialogue_form_')
        checked = validate_form(setting) if form else validate(setting)
        if key != (DIALOGUE_FORM if form else DIALOGUE) + checked['id']:
            fail('检查问答记录版本或标识无效。')


def _feedback(key: str, setting: object) -> None:
    if key.startswith('feedback_analysis_'):
        from ..feedback_analysis import validate, PREFIX as FEEDBACK_ANALYSIS
        checked = validate(setting)
        if key != FEEDBACK_ANALYSIS + checked['id']:
            fail('反馈核查记录版本或标识无效。')
    if key.startswith('feedback_batch_'):
        from ..feedback_batch import validate, PREFIX as FEEDBACK_BATCH
        checked = validate(setting)
        if key != FEEDBACK_BATCH + checked['id']:
            fail('反馈批次版本或标识无效。')
    if key.startswith('content_correction_plan_'):
        from ..content_correction_plan import validate, PREFIX as CORRECTION_PLAN
        checked = validate(setting)
        if key != CORRECTION_PLAN + checked['id']:
            fail('内容修订计划身份无效。')
    if key.startswith('personal_content_note_v'):
        from ..personal_content_notes import validate, PREFIX as PERSONAL_NOTE
        checked = validate(setting)
        if key != PERSONAL_NOTE + checked['id']:
            fail('个人注释版本或身份无效。')
    if key.startswith('feedback_field_support_'):
        from ..feedback_field_support import validate, PREFIX as FIELD_SUPPORT
        checked = validate(setting)
        if key != FIELD_SUPPORT + checked['id']:
            fail('字段支持记录版本或身份无效。')
    if key.startswith('personal_content_version_v'):
        from ..personal_content_versions import validate, PREFIX as PERSONAL_VERSION
        checked = validate(setting)
        if key != PERSONAL_VERSION + checked['id']:
            fail('个人内容版本或身份无效。')
    if key.startswith('personal_content_version_withdrawal_'):
        from ..personal_content_compensation import validate, PREFIX as WITHDRAWAL
        checked = validate(setting)
        if key != WITHDRAWAL + checked['id']:
            fail('内容补偿版本或身份无效。')
    if key.startswith('feedback_review_'):
        from ..feedback_review import validate, PREFIX as FEEDBACK_REVIEW
        checked = validate(setting)
        if key != FEEDBACK_REVIEW + checked['id']:
            fail('反馈复核记录版本或标识无效。')
    if key.startswith('feedback_revision_'):
        from ..feedback_revision import validate, PREFIX as FEEDBACK_REVISION
        checked = validate(setting)
        if key != FEEDBACK_REVISION + checked['id']:
            fail('反馈修订记录版本或标识无效。')
    if key.startswith('feedback_impact_'):
        from ..feedback_impact import validate, PREFIX as FEEDBACK_IMPACT
        checked = validate(setting)
        if key != FEEDBACK_IMPACT + checked['id']:
            fail('反馈影响报告版本或标识无效。')
    if key.startswith('feedback_sources_'):
        from ..feedback_sources import validate, PREFIX as FEEDBACK_SOURCES
        checked = validate(setting)
        if key != FEEDBACK_SOURCES + checked['parent_id']:
            fail('反馈核据资料版本或标识无效。')
    if key.startswith('feedback_field_review_'):
        from ..feedback_field_review import validate, PREFIX as FEEDBACK_FIELD_REVIEW
        checked = validate(setting)
        if key != FEEDBACK_FIELD_REVIEW + checked['id']:
            fail('字段核对回执版本或标识无效。')


def _retention_checks(key: str, setting: object) -> None:
    if key.startswith("retention_check_v1:"):
        from ..retention_check import validate_episode, PREFIX
        checked = validate_episode(setting)
        if key != PREFIX + checked["id"]:
            fail("检查记录标识不匹配。")
    if key.startswith("retention_check_v2:"):
        from ..retention_session import validate_episode as validate_diagnostic, PREFIX as DIAGNOSTIC_PREFIX
        checked = validate_diagnostic(setting)
        if key != DIAGNOSTIC_PREFIX + checked['id']:
            fail('检查记录标识不匹配。')
    if key.startswith('retention_reservation_v1:'):
        from ..retention_session import validate_reservation, RESERVATION_PREFIX
        checked = validate_reservation(setting)
        if key != RESERVATION_PREFIX + checked['unit_id']:
            fail('检查预约标识不匹配。')
    if key == 'retention_active_v2':
        from ..retention_session import _identity
        if setting is not None and not _identity(setting):
            fail('当前检查标识不合法。')
    if key.startswith('retention_handoff_v1:'):
        from ..retention_session import validate_handoff, handoff_key
        checked = validate_handoff(setting)
        if key != handoff_key(checked['question_id']):
            fail('检查转交标识不匹配。')
    if key == 'retention_activity_v1':
        from ..retention_schedule import validate_activity
        validate_activity(setting)
    if key == 'retention_schedule_policy_v1':
        from ..retention_schedule import validate_policy
        validate_policy(setting)
    if key.startswith('retention_confirmation_v1:'):
        from ..retention_schedule import validate_confirmation, PREFIX as CONFIRMATIONS
        checked = validate_confirmation(setting)
        if key != CONFIRMATIONS + checked['id']:
            fail('确认安排标识不匹配。')
    if key.startswith(('retention_activity_', 'retention_confirmation_', 'retention_schedule_policy_')):
        if key not in {'retention_activity_v1', 'retention_schedule_policy_v1'} and not key.startswith('retention_confirmation_v1:'):
            fail('不支持这个版本的复学安排。')
    if key.startswith(('retention_check_', 'retention_reservation_', 'retention_active_', 'retention_exposure_', 'retention_handoff_')):
        if key != 'retention_active_v2' and not key.startswith((
                'retention_check_v1:', 'retention_check_v2:', 'retention_reservation_v1:', 'retention_exposure_v1:', 'retention_handoff_v1:')):
            fail('不支持这个版本的检查记录。')
    if key.startswith("retention_exposure_v1:"):
        from ..retention_check import validate_exposure, EXPOSURE_PREFIX
        from hashlib import sha256
        checked = validate_exposure(setting)
        if key != EXPOSURE_PREFIX + sha256(checked['target_id'].encode()).hexdigest():
            fail("检查曝光记录标识不匹配。")


def _practice(key: str, setting: object) -> None:
    if key.startswith("katakana_drill_"):
        from ..katakana_drill.practice import KEY, validate
        if key != KEY:
            fail("不支持这个版本的片假名练习记录。")
        validate(setting)
    if key == "forms_course_v1":
        from ..free_drill.course import validate
        validate(setting)
    if key == "mixed_forms_v1":
        from ..free_drill.bank import validate
        validate(setting)
    if key == "forms_evidence_v1":
        from ..verb_drill.mastery import validate
        validate(setting)
    if key == "forms_section_v1":
        from ..verb_drill.runtime import SECTIONS
        if not isinstance(setting, str) or setting not in SECTIONS:
            fail("未知的专项练习。")
    if key == "derivation_drill_v1":
        from ..derivation_drill.bank import validate
        validate(setting)
    if key == "compound_drill_v1":
        from ..compound_drill.bank import validate
        validate(setting)
    if key == "honorific_drill_v1":
        from ..honorific_drill.bank import validate
        validate(setting)
    if key == "contraction_drill_v1":
        from ..contraction_drill.bank import validate
        validate(setting)
    if key == "auxiliary_drill_v1":
        from ..auxiliary_drill.progress import validate
        validate(setting)
    if key == "number_drill_v1":
        from ..number_drill.bank import validate
        validate(setting)
    if key in ("adjective_track_v1", "noun_predicate_track_v1", "adjective_drill_v1", "noun_predicate_drill_v1"):
        from ..predicate_drill.progress import validate
        validate(key, setting)
    if key == "verb_track_v1":
        from ..verb_drill.track import validate
        validate(setting)
    if key == "verb_drill_v1":
        from ..verb_drill.session import validate
        validate(setting)
    if key == "ai_practice_v1":
        from ..ai_practice_store import validate_ai_practice_value
        validate_ai_practice_value(setting)
    if key == "ai_tutor_v1":
        from ..tutor_store import validate_tutor_value
        validate_tutor_value(setting)
    if key == "ai_question_preview_v1":
        from ..ai_ui_state import validate_ai_preview_value
        validate_ai_preview_value(setting)
    if key == "ai_form_drafts_v1":
        from ..ai_ui_state import validate_ai_form_value
        validate_ai_form_value(setting)
    if key == "word_drill_preferences" and isinstance(setting, dict) and "direction" in setting:
        # Like the other persisted picker preferences, this stores a
        # display label; question config keeps the internal enum.
        from ..word_romaji_practice import WORD_DRILL_DIRECTIONS
        if setting["direction"] not in WORD_DRILL_DIRECTIONS:
            fail("单词练习方向设置不正确。")
    if key == "scheduler":
        from ..scheduler_long import validate_backup_scheduler
        validate_backup_scheduler(setting)
    if key == "course_review_days_v1":
        from ..scheduler_long import checked_course
        checked_course(setting)
    if key == "course_queue_v1":
        from ..scheduler_profile import validate_rules
        validate_rules(setting)
    if key == "learning_steps_preset_v1":
        from ..domain import LEARNING_STEPS_BY_PRESET
        if not isinstance(setting, str) or (setting != "custom" and setting not in LEARNING_STEPS_BY_PRESET):
            fail("新内容当日复习步骤设置不正确。")
