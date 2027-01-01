"""Settings validation never needs the live database or a content library."""
import json
import sqlite3

import pytest

from kanamemory import progress_backup
from kanamemory.backup.validation import validate_setting


def test_missing_optional_settings_and_unknown_extensions_remain_acceptable():
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE TABLE learner_record_meta(key, value)")
        db.execute("INSERT INTO learner_record_meta VALUES ('schema_version','1')")
        db.execute("CREATE TABLE app_setting(key, value_json)")
        db.execute("INSERT INTO app_setting VALUES ('scheduler',?)", (json.dumps(progress_backup.Scheduler().to_dict()),))
        settings = []
        tables = {"app_setting": settings}
        progress_backup._validate_settings(db, tables)
        settings.append({"key": "future_unrelated_v2", "value_json": "{}"})
        settings.append({"key": "daily_new_limit", "value_json": "1"})
        progress_backup._validate_settings(db, tables)
        settings[-1]["value_json"] = "true"
        with pytest.raises(ValueError, match="每日新增历史设置"):
            progress_backup._validate_settings(db, tables)
        settings[0]["value_json"] = "NaN"
        with pytest.raises(ValueError, match="非有限数值"):
            progress_backup._validate_settings(db, tables)
    finally:
        db.close()


def test_reader_local_and_bookmark_are_distinct_and_invalid_edits_can_retry():
    validate_setting("material_reader_local_v1", "よみます。")
    mark = {"version": 1, "anchor": "a" * 64, "offset": 2}
    validate_setting("material_reader_v1", mark)
    with pytest.raises(ValueError, match="原文书签无效"):
        validate_setting("material_reader_v1", {**mark, "offset": True})
    validate_setting("material_reader_v1", mark)


@pytest.mark.parametrize("key, message", [
    ("material_input_v99", "材料输入版本无效"),
    ("material_reader_local_v2", "原文书签版本无效"),
    ("material_reader_clips_v3", "原文书签版本无效"),
    ("material_selection_v1:" + "a" * 63, "材料选择版本无效"),
    ("material_selection_v1:" + "A" * 64, "材料选择版本无效"),
    ("retention_check_v9:q", "不支持这个版本的检查记录"),
    ("retention_activity_v9", "不支持这个版本的复学安排"),
])
def test_reserved_prefixes_reject_other_versions_before_payload_validation(key, message):
    with pytest.raises(ValueError, match="备份无效：" + message):
        validate_setting(key, {})


def test_material_receipt_identity_must_match_the_key(monkeypatch):
    from kanamemory import material_admission
    monkeypatch.setattr(material_admission, "validate", lambda value: {"id": "same"})
    with pytest.raises(ValueError, match="材料能力入学回执版本或标识无效"):
        validate_setting(material_admission.PREFIX + "other", {})
    validate_setting(material_admission.PREFIX + "same", {})
