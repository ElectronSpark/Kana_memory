"""Synthetic course playback and pronunciation examples, without device or catalogue."""
import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory import course_answer_runtime as runtime, learning_ui
from kanamemory.speech_pack import Utterance
from kanamemory.speech_prompt import PromptReview, PromptSpeech


class PromptSources(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.q = dict(id="test", kind="vocab_audio_word", audio_text="あ")
        self.device = SimpleNamespace(play=AsyncMock(), play_recording=AsyncMock(), stop=lambda: None)
        self.app = SimpleNamespace(page="learning_question", _page_token=1, _audio_serial=0,
                                   platform=self.device, _learning_status=SimpleNamespace(text=""),
                                   _course_answer=SimpleNamespace(question=self.q))
        self.enterContext(patch.object(runtime, "observe_question_time", return_value=None))
        self.heard = self.enterContext(patch.object(runtime, "audio_played"))
        self.enterContext(patch("kanamemory.diagnostic_events.record_error"))

    async def test_pack_then_missing_rate_uses_system(self):
        target = Utterance("test", "1", "word", "あ", "あ", "normal")
        lesson = dict(id="test", revision=1, title="あ", reading="あ", family="word")
        self.q.update(kind="vocab_meaning", content_id="test", revision=1, prompt="あ", audio_text="")
        rate = "normal"
        owner = PromptSpeech(self.device, SimpleNamespace(resolve=lambda t: "synthetic"),
                             lookup_lesson=lambda cid: lesson, lookup_reading=lambda *args: "あ",
                             lookup_review=lambda *args: PromptReview(target, True, True), rate=lambda: rate)
        self.app._course_prompt_speech = owner
        owner.set_enabled(True)
        self.enterContext(patch("kanamemory.question_presentation.has_public_prompt", return_value=True))
        self.enterContext(patch.object(learning_ui, "prompt_audio_text", return_value="あ"))
        await learning_ui.LearningUIMixin._learning_prompt_play(self.app)()
        self.device.play_recording.assert_awaited_once_with("synthetic")
        self.assertIn("预制音", self.app._learning_status.text)
        started = asyncio.Event()
        finished = asyncio.Event()
        events = []

        async def recording(path):
            started.set()
            await finished.wait()

        self.device.play_recording.side_effect = recording
        self.device.stop = lambda: events.append("stop")
        self.device.play.side_effect = lambda text: events.append("system")
        pending = asyncio.create_task(learning_ui.LearningUIMixin._learning_prompt_play(self.app)())
        await started.wait()
        events.clear()
        rate = "teaching"
        await learning_ui.LearningUIMixin._learning_prompt_play(self.app)()
        finished.set()
        await pending
        self.assertEqual(events[0], "stop")
        self.assertEqual(events[-1], "system")
        self.assertEqual(self.heard.call_count, 2)
        self.assertEqual(self.device.play_recording.await_count, 2)
        self.device.play.assert_awaited_once_with("あ")
        self.assertIn("系统朗读", self.app._learning_status.text)

    async def test_no_voice_and_focus_loss_are_not_completions(self):
        self.device.tts_status = "not_installed"
        self.device.play.side_effect = RuntimeError()
        await learning_ui.LearningUIMixin._learning_prompt_play(self.app)()
        self.assertIn("未安装日语声音", self.app._learning_status.text)
        self.device.tts_status = "ready"
        failure = RuntimeError()
        failure.audio_focus_lost = True
        self.device.play.side_effect = failure
        await learning_ui.LearningUIMixin._learning_prompt_play(self.app)()
        self.heard.assert_not_called()

    async def test_leave_during_play(self):
        self.device.play.side_effect = lambda text: setattr(self.app, "_page_token", 2)
        await learning_ui.LearningUIMixin._learning_prompt_play(self.app)()
        self.heard.assert_not_called()
        self.assertEqual(self.app._learning_status.text, "")


class PitchExamples(unittest.TestCase):
    def render(self, **instruction):
        app = SimpleNamespace(_pitch_preferences=lambda: dict(number=True, contour=False))
        ui = SimpleNamespace(label=lambda text, **kw: text, col=lambda *items, **kw: items, MUTED=None)
        with (patch.object(learning_ui, "u", ui),
              patch("kanamemory.structured_lessons.lesson_view", return_value={"blocks": []})):
            return learning_ui.LearningUIMixin.pronunciation_pitch_examples(
                app, dict(domain="pronunciation", instruction=instruction))

    def test_word_length_and_missing_sentence_review(self):
        word = dict(morae=["あ", "い"], levels=["H", "L"], number=1)
        result = self.render(pitch_examples=[word, dict(word, levels=["H"])])
        self.assertIn("片段过短", result[0])
        self.assertIn("[1]", result[1][0])
        result = self.render(sentence_pitch_examples=[dict(pitch_practice={"version": 2})],
                             pitch_examples=[word])
        self.assertIn("缺少整句音高依据", result[0])
        self.assertEqual(len(result), 1)
