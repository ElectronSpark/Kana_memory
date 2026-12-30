"""Optional, inert core-library content. Older packs keep the drill's quick reference."""
from hashlib import sha256
import json
import re

from .forms import KANA, LABELS, ruby

NAMESPACE = "verb_tutorial"
MAX_SECTIONS = 24


def _text(value, limit, *, optional=False):
    if (not isinstance(value, str) or len(value) > limit or (not optional and not value.strip())
            or any(ord(c) < 32 and c != "\n" for c in value)):
        raise ValueError("无效的教程文字")


def _fields(value, *keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError("教程字段不匹配")


def _example(example):
    _fields(example, "source", "source_kana", "target", "target_kana", "note")
    _text(example["note"], 100, optional=True)
    for name in ("source", "target"):
        surface, kana = example[name], example[name + "_kana"]
        _text(surface, 32)
        _text(kana, 32)
        if not KANA.fullmatch(kana) or not re.fullmatch(r"[一-龯々]*[ぁ-ゖー]*", surface):
            raise ValueError("无效的活用例词")
        reading = "".join(s.get("reading", s["surface"]) for s in ruby(surface, kana))
        if reading != kana:
            raise ValueError("例词与送假名不一致")


def validate(data, lesson_keys=LABELS):
    _fields(data, "version", "lessons")
    if type(data["version"]) is not int or data["version"] != 1:
        raise ValueError("不支持的动词教程版本")
    _fields(data["lessons"], *lesson_keys)
    for key, lesson in data["lessons"].items():
        _fields(lesson, "title", "sections")
        _text(lesson["title"], 32)
        sections = lesson["sections"]
        if not isinstance(sections, list) or not 3 <= len(sections) <= MAX_SECTIONS:
            raise ValueError("教程小节不完整 " + key)
        count = 0
        for section in sections:
            _fields(section, "heading", "body", "examples")
            _text(section["heading"], 32)
            _text(section["body"], 600)
            examples = section["examples"]
            if not isinstance(examples, list) or len(examples) > 8:
                raise ValueError("教程例词数量无效 " + key)
            for example in examples:
                _example(example)
            count += len(examples)
        if count < 3:
            raise ValueError("教程缺少例词 " + key)


def fingerprint(lesson):
    return sha256(json.dumps(lesson, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def installed():
    from ..content_pack import load_core_namespace
    data = load_core_namespace(NAMESPACE)
    if data is None:
        return {}
    validate(data)
    return data["lessons"]
