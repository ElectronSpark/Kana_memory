"""Exercise native replay handlers with a device that finishes even after stop."""
import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory import course_answer_runtime
from kanamemory.answer_autoplay import autoplay_answer
from kanamemory.app import KanaMemory
from kanamemory.learning_ui import LearningUIMixin


class ReplayButtons(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events = []
        self.pending = []
        loop = asyncio.get_running_loop()

        async def play(text):
            self.events.append(text)
            done = loop.create_future()
            self.pending.append(done)
            await done

        platform = SimpleNamespace(play=play, stop=lambda: self.events.append("stop"))
        self.app = SimpleNamespace(loop=loop, platform=platform, page="learning_feedback",
                                   _page_token=1, _audio_serial=0, alert=self.fail)

    async def test_manual_prompt_alone_can_mark_heard(self):
        app = self.app
        app.page = "learning_question"
        q = dict(id="synthetic", kind="vocab_audio_word", audio_text="あ")
        app._course_answer = SimpleNamespace(question=q, audio_ok=False)
        app._learning_status = SimpleNamespace(text="")
        with (patch.object(course_answer_runtime, "observe_question_time", return_value=None),
              patch.object(course_answer_runtime, "audio_played") as heard):
            self.assertTrue(LearningUIMixin._autoplay_learning_prompt(app, q))
            await asyncio.sleep(0)  # Dispatch the deferred start.
            await asyncio.sleep(0)  # Enter the player.
            self.assertEqual(self.events, ["あ"])
            replay = LearningUIMixin._learning_prompt_play(app)
            manual = asyncio.create_task(replay())
            await asyncio.sleep(0)
            self.assertEqual(self.events, ["あ", "stop", "あ"])
            self.pending[0].set_result(None)
            await asyncio.sleep(0)
            heard.assert_not_called()
            self.pending[1].set_result(None)
            await manual
            heard.assert_called_once_with(app, q)

    async def test_replay_replaces_answer_and_interrupted_parts_do_not_continue(self):
        app = self.app
        self.assertTrue(autoplay_answer(app, "あ", "synthetic"))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.assertEqual(self.events, ["あ"])
        KanaMemory.speak_reviewed_parts(app, ("い", "う"), (0,), current=lambda: True)
        await asyncio.sleep(0)
        self.assertEqual(self.events, ["あ", "stop", "い"])
        KanaMemory.speak_text(app, "え")
        await asyncio.sleep(0)
        expected = ["あ", "stop", "い", "stop", "え"]
        self.assertEqual(self.events, expected)
        for done in reversed(self.pending):
            done.set_result(None)
        await asyncio.sleep(0)
        await asyncio.sleep(0)  # A stale part could otherwise resume after its pause.
        self.assertEqual(self.events, expected)


if __name__ == "__main__":
    unittest.main()