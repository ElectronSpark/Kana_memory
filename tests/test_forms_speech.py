"""Forms use the shared autoplay scheduler, with a synthetic round and no device."""
import asyncio
from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.answer_autoplay import interrupt_listening, stop_playback
from kanamemory.verb_drill.forms import Form, Verb, variants
from kanamemory.verb_drill.speech import autoplay_cue, autoplay_solution


def card(source="base", script="ruby", reading="かく", **extra):
    return NS(key="sample", source=source, script=script, given=Form("", "", reading, "", "書く"),
              verb=NS(kana="かく"), answer="いて", result=NS(kana="かいて"), **extra)


async def dispatch():
    # The shared scheduler first posts call_soon, then starts the coroutine.
    await asyncio.sleep(0)
    await asyncio.sleep(0)


class FormsSpeech(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.play = AsyncMock()
        self.app = NS(loop=asyncio.get_running_loop(), page="verb_question", _page_token=1,
                      _audio_serial=0, platform=NS(play=self.play, stop=Mock()), alert=Mock())
        self.r = dict(id="0123456789abcdef", keys=["sample"], pos=0, results=[], heard=False,
                      replays=0, text=False, hint=False, draft="", entered="")
        self.card = card()
        self.drill = self.app._verb_drill = NS(
            app=self.app, view=object(), section="verb", index={"sample": self.card},
            state={"round": self.r, "counts": {}}, update=Mock(), save=Mock(), listen=Mock())
        self.enterContext(patch("kanamemory.answer_autoplay.record_error"))

    async def asyncTearDown(self):
        self.drill.listen.assert_not_called()
        self.drill.save.assert_not_called()
        self.drill.update.assert_not_called()
        self.app.alert.assert_not_called()

    @property
    def identity(self):
        return f"{self.r['id']}.{self.r['pos']}"

    def redraw(self, page):
        self.app.page = page
        self.app._page_token += 1
        self.drill.view = object()

    def reveal(self):
        self.r.update(results=["wrong"], entered="かいた")
        self.redraw("verb_result")

    async def test_cue_and_full_answer_once_each_even_after_redraw(self):
        before = deepcopy(self.drill.state)
        self.assertIs(autoplay_cue(self.drill, self.card, self.identity), True)
        self.assertIs(autoplay_cue(self.drill, self.card, self.identity), False)
        await dispatch()
        self.redraw("verb_question")
        self.assertIs(autoplay_cue(self.drill, self.card, self.identity), False)
        self.assertEqual(self.drill.state, before)
        self.reveal()
        graded = deepcopy(self.drill.state)
        self.assertIs(autoplay_solution(self.drill, "かいて", self.identity), True)
        self.assertIs(autoplay_solution(self.drill, "かいて", self.identity), False)
        await dispatch()
        self.redraw("verb_result")
        self.assertIs(autoplay_solution(self.drill, "かいて", self.identity), False)
        await dispatch()
        self.assertEqual(self.play.await_args_list, [call("かく"), call("かいて")])
        self.assertEqual(self.drill.state, graded)

    async def test_reverse_and_compound_cues_use_the_presented_reading(self):
        for pos, (sample, expected) in enumerate((
                (card("masu", "plain", "かきます"), "かきます"),
                (card("join", reading="て＋かみ", audio_prompt="て、かみ"), "て、かみ"),
                (card("plain", "kana", "あおい"), "あおい"))):
            with self.subTest(source=sample.source):
                self.r.update(pos=pos, keys=["sample"] * (pos + 1), results=["correct"] * pos)
                self.drill.index["sample"] = sample
                self.redraw("verb_question")
                self.assertIs(autoplay_cue(self.drill, sample, self.identity), True)
                await dispatch()
                self.assertEqual(self.play.await_args, call(expected))
        self.assertEqual(self.play.await_count, 3)

    async def test_no_second_listening_path_or_reading_hint_in_mixed_rounds(self):
        for section, source, script in (("verb", "base", "audio"), ("verb", "head", "plain"),
                                        ("number", "quantity", "plain"), ("compound", "read", "ruby")):
            raw = card(source, script)
            # Mixed practice puts the section in Ticket.source and retains the actual card.
            wrapped = NS(card=raw, section=section, source=section, script=script, given=raw.given, key=raw.key)
            for sample in (raw, wrapped):
                with self.subTest(source=source, wrapped=sample is wrapped):
                    self.drill.index["sample"] = sample
                    self.assertIs(autoplay_cue(self.drill, sample, self.identity), False)
        await dispatch()
        self.play.assert_not_awaited()

    async def test_mixed_practice_uses_the_selected_valid_alternative(self):
        verb = Verb("勉強する", "べんきょうする", "suru")
        model, alternate = variants(verb, "imperative")
        raw = NS(key="sample", source="base", script="ruby", verb=verb,
                 given=variants(verb, "base")[0], result=model, answer=model.tail)
        ticket = NS(card=raw, section="verb", source="verb", script=raw.script,
                    given=raw.given, key=raw.key)
        self.drill.index["sample"] = ticket
        self.assertIs(autoplay_cue(self.drill, ticket, self.identity), True)
        await dispatch()
        self.r.update(results=["correct"], entered=alternate.written)
        self.redraw("verb_result")
        self.assertIs(autoplay_solution(self.drill, alternate.kana, self.identity), True)
        await dispatch()
        self.assertEqual(self.play.await_args_list, [call("べんきょうする"), call("べんきょうせよ")])

    async def test_same_word_in_new_round_speaks_again(self):
        for round_id in ("0123456789abcdef", "fedcba9876543210"):
            self.r.update(id=round_id, results=[], entered="")
            self.redraw("verb_question")
            self.assertIs(autoplay_cue(self.drill, self.card, self.identity), True)
            await dispatch()
            self.reveal()
            self.assertIs(autoplay_solution(self.drill, "かいて", self.identity), True)
            await dispatch()
        self.assertEqual(self.play.await_args_list, [call("かく"), call("かいて")] * 2)

    async def test_unstarted_cue_cannot_follow_a_page_change_and_can_retry(self):
        self.assertIs(autoplay_cue(self.drill, self.card, self.identity), True)
        self.redraw("verb_options")
        await dispatch()
        self.play.assert_not_awaited()
        self.redraw("verb_question")
        self.assertIs(autoplay_cue(self.drill, self.card, self.identity), True)
        await dispatch()
        self.play.assert_awaited_once_with("かく")

    async def test_new_token_and_manual_replay_cancel_queued_answers(self):
        self.reveal()
        self.assertIs(autoplay_solution(self.drill, "かいて", self.identity), True)
        self.redraw("verb_result")
        await dispatch()
        self.play.assert_not_awaited()
        self.assertIs(autoplay_solution(self.drill, "かいて", self.identity), True)
        stop_playback(self.app)
        await self.app.platform.play("かく")
        await dispatch()
        self.play.assert_awaited_once_with("かく")

    async def test_background_interrupt_invalidates_both_starts_without_navigation(self):
        self.assertIs(autoplay_cue(self.drill, self.card, self.identity), True)
        interrupt_listening(self.app)
        await dispatch()
        self.reveal()
        self.assertIs(autoplay_solution(self.drill, "かいて", self.identity), True)
        interrupt_listening(self.app)
        await dispatch()
        self.play.assert_not_awaited()
        self.assertEqual(self.app.platform.stop.call_count, 2)

    async def test_late_prompt_completion_cannot_modify_an_already_graded_card(self):
        release = asyncio.Event()
        finished = asyncio.Event()

        async def delayed(text):
            if text == "かく":
                await release.wait()
                finished.set()

        self.play.side_effect = delayed
        self.assertIs(autoplay_cue(self.drill, self.card, self.identity), True)
        await dispatch()
        self.play.assert_awaited_once_with("かく")
        self.reveal()
        graded = deepcopy(self.drill.state)
        self.assertIs(autoplay_solution(self.drill, "かいて", self.identity), True)
        await dispatch()
        release.set()
        await dispatch()
        self.assertTrue(finished.is_set())
        self.assertEqual(self.play.await_args_list, [call("かく"), call("かいて")])
        self.assertEqual(self.drill.state, graded)

    async def test_voice_failure_is_quiet_and_preserves_round_and_score(self):
        self.play.side_effect = RuntimeError("synthetic unavailable voice")
        before = deepcopy(self.drill.state)
        self.assertIs(autoplay_cue(self.drill, self.card, self.identity), True)
        await dispatch()
        self.assertEqual(self.drill.state, before)
        self.reveal()
        graded = deepcopy(self.drill.state)
        self.assertIs(autoplay_solution(self.drill, "かいて", self.identity), True)
        await dispatch()
        self.assertEqual(self.play.await_args_list, [call("かく"), call("かいて")])
        self.assertEqual(self.drill.state, graded)

    async def test_no_sound_on_another_page_or_without_a_player(self):
        self.redraw("verb_options")
        self.assertIs(autoplay_cue(self.drill, self.card, self.identity), False)
        self.assertIs(autoplay_solution(self.drill, "かいて", self.identity), False)
        self.redraw("verb_question")
        self.app.platform.play = None
        self.assertIs(autoplay_cue(self.drill, self.card, self.identity), False)
        self.reveal()
        self.assertIs(autoplay_solution(self.drill, "かいて", self.identity), False)
        await dispatch()
        self.play.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
