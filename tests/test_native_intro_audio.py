"""Android first lesson. Exercise retained controls, including a delayed example list."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kanamemory import course_teaching_runtime as teaching, example_runtime, home_runtime
from kanamemory import learning_ui, native_answer_ui, native_ui, sentence_annotation_ui, text_layout, ui_components as ui
from kanamemory.course_line.teaching_model import Introduce
from kanamemory.native_answer_ui import answer_page


def nodes(parts):
    for part in parts:
        yield part
        yield from nodes(part.get("children", ()))


def speakers(page):
    result = []
    for row in nodes(page.body):
        if row["kind"] != "row" or row["children"][-1].get("text") != "🔊":
            continue
        content, button = row["children"]
        assert row["align"] == "top" and content["weight"] == 1
        assert button["compact"] and button["repeatable"] and not button.get("weight")
        result.append((content, button["description"], page.actions[button["id"]]))
    return result


class Intro(learning_ui.LearningUIMixin):
    def screen(self, page, title, *children, **options):
        self.page = page
        self.draw = answer_page(self, page, children)

    def show(self, sentences, *, fallback=False, **fields):
        examples = [dict(id=str(i), text=text, hints=[], translation="中文译文",
                         reference={"target_id": "test", "id": str(i), "spans": []})
                    for i, text in enumerate(sentences)]
        rows = [] if fallback else examples[::-1]
        self.catalogue.for_item_page.return_value = {"total": len(rows), "examples": rows}
        item = dict(id="test", title="公園", reading="こうえん", meaning="公园", family="word",
                    examples=examples, instruction={"example": sentences[0], "translation": "中文译文"})
        item.update(fields)
        teaching.set_item(self, item)
        self._draw_learning_intro(Introduce(item, None, False))
        return self.draw()


@pytest.fixture
def intro(monkeypatch):
    # Toga's test backend has no Android accessibility methods.
    original = ui.button

    def button(*args, **kwargs):
        with monkeypatch.context() as patch:
            patch.setattr(ui, "current_platform", "desktop")
            return original(*args, **kwargs)

    def speaker(handler, description="播放读音"):
        widget = button("🔊", handler, width=52)
        widget.description = description
        return ui.mark_native_answer(widget, repeatable=True)

    def annotated(text):
        start = text.find("公園")
        segments = [] if start < 0 else [dict(start=start, end=start + 2, surface="公園",
                                              reading="こうえん", accent_number=0)]
        return {"text": text, "segments": segments}

    monkeypatch.setattr(ui, "button", button)
    monkeypatch.setattr(ui, "speaker_button", speaker)
    monkeypatch.setattr(native_answer_ui, "_description", lambda w: getattr(w, "description", ""))
    monkeypatch.setattr(ui, "current_platform", "android")
    monkeypatch.setattr(home_runtime, "course_progress_subtitle", lambda app: "")
    monkeypatch.setattr(learning_ui, "card_page", lambda app: {"known_ids": set()})
    monkeypatch.setattr(sentence_annotation_ui, "_annotation_plan", annotated)
    monkeypatch.setattr(text_layout, "font_scale", lambda: 1.8)
    monkeypatch.setattr(example_runtime, "request_prewarm", lambda app, **kw: app.waiting)
    monkeypatch.setattr(native_ui, "request_refresh", lambda app: app.refresh())
    app = Intro()
    app.main_window = SimpleNamespace(size=SimpleNamespace(width=280))
    app.store = SimpleNamespace(get_setting=lambda key, default: default)
    app.catalogue = Mock()
    app.catalogue.references.return_value = []
    app.catalogue.reference_targets.return_value = {"test"}
    app.catalogue.read_operation.side_effect = nullcontext
    app.example_store = lambda: app.catalogue
    app.learning_reading_label = lambda item: item["reading"] + " ⓪"
    app._intro_batch_known_ids = lambda known: known
    app.speak_text, app.refresh, app.waiting = Mock(), Mock(), False
    return app


def test_delayed_word_and_sentences_have_independent_playback_and_card_guards(intro):
    intro.waiting = True
    sentences = ["公園に行きます。", "あそこは公園です。"]
    pending = intro.show(sentences)
    assert len(speakers(pending)) == 1
    example_runtime.runtime(intro).cache_key = ("ready",)
    intro._fill_example_placeholders()
    intro.refresh.assert_called_once()
    page = intro.draw()
    rows = speakers(page)
    assert [name for _, name, _ in rows] == ["朗读单词：公園", *("朗读例句：" + s for s in sentences)]
    buttons = [n for n in nodes(page.body) if n["kind"] == "button"]
    assert [b["text"] for b in buttons if b["text"] in {"开始练习", "🔊"}] == ["🔊", "开始练习", "🔊", "🔊"]
    for content, _, _ in rows:
        cell = next(n for n in nodes([content]) if n.get("text") == "公園")
        assert cell["reading"].replace(" ", "") == "こうえん⓪"
    for index in (2, 0, 1, 1):
        rows[index][2]()
    assert [c.args[0] for c in intro.speak_text.call_args_list] == [sentences[1], "こうえん", sentences[0], sentences[0]]
    page.actions[next(b["id"] for b in buttons if b["text"] == "遮住读音试试")]()
    covered = intro.draw()
    assert not speakers(covered)
    for _, _, play in rows:
        play()
    covered.actions[next(n["id"] for n in nodes(covered.body) if n.get("text") == "回到词卡")]()
    assert len(speakers(intro.draw())) == 3
    intro.show(["そこです。"], title="そこ", reading="そこ")
    for _, _, play in rows:
        play()
    assert intro.speak_text.call_count == 4
    speakers(intro.draw())[0][2]()
    intro.speak_text.assert_called_with("そこ")


def test_switch_before_examples_are_ready_does_not_rebind_old_page(intro):
    intro.waiting = True
    intro.show(["公園に行きます。"])
    previous = intro.draw
    intro.show(["駅です。"], title="駅", reading="えき")
    example_runtime.runtime(intro).cache_key = ("ready",)
    intro._fill_example_placeholders()
    assert len(speakers(previous())) == 1
    assert [name for _, name, _ in speakers(intro.draw())] == ["朗读单词：駅", "朗读例句：駅です。"]
    intro.speak_text.assert_not_called()


def test_long_fallback_reflows_but_reads_only_the_source_and_pending_cannot_play(intro):
    sentence = "あそこは公園です。\nきょうもみんなでいっしょにあそびにいきます。"
    rows = speakers(intro.show([sentence], fallback=True, personal_reading={"pending": True}))
    assert len(rows) == 1
    content, _, play = rows[0]
    assert any(part.get("breakBefore") for part in nodes([content]))
    play()
    intro.speak_text.assert_called_once_with(sentence)
    pending = intro.annotated_sentence("公園", audio=True, reading_pending=True)
    assert not speakers(answer_page(intro, "learning_intro", [pending])())
