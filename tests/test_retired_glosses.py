"""Only an exact old source and reviewed occurrence can silence an automatic hint."""
from copy import deepcopy
import pytest

from kanamemory import content_links, content_pack, learning_content, learning_questions as lq
from kanamemory.question_support import unmet_requirement_glosses


def test_scoped_gloss_erratum_for_frozen_work(monkeypatch):
    cid, kind, ref = "word:book", "vocab_meaning", "word:height"
    lessons = {cid: dict(title="本"), ref: dict(title="高い", reading="たかい", meaning="高度大"),
               "word:table": dict(title="机", reading="つくえ", meaning="桌子")}
    monkeypatch.setattr(learning_content, "get_learning_item", lessons.get)
    raw = dict(prompt="机の本は高い。", practice={"background_ids": [ref, "word:table"]},
               answer="书籍", choices=["书籍", "交通", "位置"])
    fp, version = lq.template_fingerprint(raw), "e" * 64
    source = dict(schema_version=1, item_fingerprint=version, template_sha256=fp)
    row = [ref, 4, 6, "高い"]
    context = {"omit_auto_glosses": [row], "background_glosses": [{"meaning": "贵"}],
               "option_notes": {"书籍": "书本"}}
    item = dict(item_fingerprint=version, item_revision="r", templates={kind: [raw]}, contexts={fp: context})
    retired = {version: {kind: [fp]}}
    monkeypatch.setattr(lq, "_PRACTICE", {"items": {cid: item}, "template_retirements": {cid: retired}})
    q = dict(**raw, family="word", task="", revision="r", content_id=cid, target_id=cid, kind=kind,
             ability=lq.KIND_ABILITIES[kind], input_mode="choice", options=list(reversed(raw["choices"])),
             accepted_answers=["书籍"], strict=True, practice_source=source)
    original = deepcopy(q)

    def hints(question):
        return [h["surface"] for h in unmet_requirement_glosses(
            question, (), requires=lambda: raw["practice"]["background_ids"])]

    def check():
        return content_links.check_lesson(cid, [("varied_practice", item)], retired, {}, {}, {}, lessons,
                                          complete=True, review=[])

    check()
    assert hints(q) == ["机"]
    assert lq.reviewed_practice_context(q) == {"background_glosses": context["background_glosses"]}
    assert lq.reviewed_option_notes(q) == context["option_notes"]
    assert original == q
    for altered in (dict(prompt="机の山は高い。"), dict(revision="r2"), dict(local_edit={"fields": ["choices"]}),
                    dict(practice_source=dict(source, template_sha256="a" * 64))):
        assert hints(dict(q, **altered)) == ["机", "高い"]
    for invalid in ([ref, 3, 6, "高い"], ["word:table", 4, 6, "高い"]):
        context["omit_auto_glosses"] = [invalid]
        with pytest.raises(content_pack.ContentPackError, match="omit_auto_glosses"):
            check()
        assert hints(q) == ["机", "高い"]
    context["omit_auto_glosses"] = [row]
    retired.clear()
    assert hints(q) == ["机", "高い"]
    with pytest.raises(content_pack.ContentPackError, match="omit_auto_glosses"):
        check()
