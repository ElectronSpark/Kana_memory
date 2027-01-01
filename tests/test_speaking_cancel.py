"""Synthetic session callbacks, with no device or scheduled work."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.speaking.session import Notice, Result, Session, Stage


class Port:
    def __init__(self):
        self.calls = []
        self.permitted = lambda: True

    def request(self, token):
        self.calls.append(("request", token))

    def capture(self, token, seconds):
        self.calls.append(("capture", token))

    def recognize(self, token):
        self.calls.append(("recognize", token))

    def abort_recognition(self):
        self.calls.append(("abort", None))

    def replay(self, token):
        self.calls.append(("replay", token))

    def reset(self):
        self.calls.append(("reset", None))

    def close(self):
        self.calls.append(("close", None))


class SpeakingCancel(unittest.TestCase):
    def session(self, render=lambda view: None):
        self.port = Port()
        self.callbacks = []
        return Session(self.port, lambda delay, fn: self.callbacks.append(fn),
                       render, enabled=True, seconds=1)

    def test_check_cannot_restart_or_overwrite_revoked_session(self):
        for action in ("cancel", "pause", "close"):
            for outcome in (True, False, PermissionError(), RuntimeError()):
                with self.subTest(action=action, outcome=outcome):
                    s = self.session()
                    def check():
                        getattr(s, action)()
                        self.after_action = s.view
                        if isinstance(outcome, Exception):
                            raise outcome
                        return outcome

                    self.port.permitted = check
                    s.record()
                    self.assertEqual(s.view, self.after_action)
                    self.assertFalse(self.callbacks)
                    self.assertEqual([name for name, _ in self.port.calls],
                                     ["reset", "close"] if action == "close" else ["reset"])

    def test_cancel_while_clearing_previous_clip_stops_retry(self):
        def render(view):
            if view.stage is Stage.READY and cancel:
                cancel.pop()
                s.cancel()

        cancel = []
        s = self.session(render)
        s.record()
        s.captured(self.port.calls[-1][1], valid=True)
        s.recognized(self.port.calls[-1][1], Result("first"))
        self.assertTrue(s.view.clip)
        cancel.append(True)
        s.record()
        s.replay()
        self.assertEqual(s.view.stage, Stage.READY)
        self.assertFalse(s.view.clip or s.view.transcript)
        self.assertEqual([name for name, _ in self.port.calls],
                         ["capture", "recognize", "reset", "reset"])

    def test_late_permission_and_capture_cannot_affect_next_input(self):
        s = self.session()
        self.port.permitted = lambda: False
        s.record()
        _, request = self.port.calls[-1]
        s.cancel()
        s.permission(request, True)
        self.assertEqual(s.view.notice, Notice.NONE)
        self.port.permitted = lambda: True
        s.record()
        _, old = self.port.calls[-1]
        s.cancel()
        s.record()
        _, new = self.port.calls[-1]
        s.captured(old, valid=True)
        self.assertEqual(s.view.stage, Stage.RECORDING)
        s.captured(new, valid=False)
        s.replay()
        self.assertEqual(self.port.calls[-1], ("reset", None))
        self.assertFalse(s.view.clip)

    def test_denial_and_silence_leave_nothing_to_replay(self):
        s = self.session()
        self.port.permitted = lambda: False
        s.record()
        _, request = self.port.calls[-1]
        s.permission(request, False)
        s.permission(request, True)
        s.recognized(request, Result("late"))
        self.assertEqual(s.view.notice, Notice.DENIED)
        self.port.permitted = lambda: True
        s.record()
        s.captured(self.port.calls[-1][1], valid=True, silent=True)
        s.replay()
        self.assertEqual(s.view.notice, Notice.NO_SIGNAL)
        self.assertFalse(s.view.clip or s.view.transcript)
        self.assertEqual([name for name, _ in self.port.calls],
                         ["request", "capture", "reset"])

    def test_timeout_and_disconnect_reject_late_transcripts(self):
        s = self.session()
        s.record()
        s.captured(self.port.calls[-1][1], valid=True)
        _, old = self.port.calls[-1]
        self.callbacks[-1]()
        self.assertEqual(self.port.calls[-1], ("abort", None))
        self.assertEqual(s.view.notice, Notice.TIMEOUT)
        s.record()
        s.captured(self.port.calls[-1][1], valid=True)
        _, new = self.port.calls[-1]
        s.recognized(old, Result("late"))
        self.assertEqual(s.view.stage, Stage.RECOGNIZING)
        self.assertFalse(s.view.transcript)
        s.close()
        s.recognized(new, Result("disconnected"))
        s.replay()
        self.assertEqual(s.view.stage, Stage.CLOSED)
        self.assertFalse(s.view.clip or s.view.transcript)


if __name__ == "__main__":
    unittest.main()
