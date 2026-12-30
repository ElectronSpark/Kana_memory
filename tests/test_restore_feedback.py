"""Exercise restore feedback with synthetic summaries and no learner store."""
import errno
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory import backup_ui as ui
from kanamemory.backup_worker import BackupCancelled, BackupResult


class RestoreFeedback(unittest.IsolatedAsyncioTestCase):
    async def restore(self, summary, *, refresh_error=None, reopen_error=None, cancel=False):
        self.messages = []
        window = SimpleNamespace(content=object(), dialog=AsyncMock(return_value=True))
        app = SimpleNamespace(
            main_window=window, alert=self.messages.append,
            platform=SimpleNamespace(import_backup=AsyncMock(return_value=b"synthetic")),
            store=SimpleNamespace(record_management_overview=lambda: {}),
        )

        async def stage(owner, action, title, data):
            if action == "inspect":
                return BackupResult(summary)
            self.assertEqual(action, "restore")
            ui._rt.record_stage_exit(owner, committed=not cancel)
            if cancel:
                raise BackupCancelled()
            if reopen_error is not None:
                raise reopen_error
            return BackupResult(summary, committed=True)

        with (
            patch.object(ui, "_ready"),
            patch.object(ui.progress_backup, "is_legacy_backup", return_value=False),
            patch.object(ui._pages, "build_restore_confirm_dialog", side_effect=lambda model: model),
            patch.object(ui, "_stage", stage),
            patch.object(ui._rt, "refresh_restored_app", Mock(side_effect=refresh_error)),
        ):
            await ui.restore(app)
        self.assertFalse(ui._rt.has_active_request(app))
        self.assertEqual(len(self.messages), 1)
        return window.dialog.await_args.args[0].body, self.messages[0]

    async def test_refresh_error_after_commit_never_invites_another_restore(self):
        for error in (OSError(errno.ENOSPC, "synthetic"), BackupCancelled()):
            with self.subTest(error=type(error)):
                _, notice = await self.restore({}, refresh_error=error)
                self.assertIn("已恢复", notice)
                self.assertIn("重新打开", notice)
                self.assertNotIn("重试", notice)
                self.assertNotIn("已取消", notice)

    async def test_reopen_fails_before_stage_returns_committed_result(self):
        _, notice = await self.restore({}, reopen_error=OSError(errno.ENOSPC, "synthetic"))
        self.assertIn("已恢复", notice)
        self.assertIn("重新打开", notice)
        self.assertIn("核实", notice)
        self.assertIn("请勿重复导入", notice)
        self.assertNotIn("重试", notice)

    async def test_cancel_before_commit(self):
        _, notice = await self.restore({}, cancel=True)
        self.assertIn("已取消", notice)
        self.assertIn("保留", notice)

    async def test_resume_only_for_explicit_true(self):
        key = "has_unfinished_session"
        yes, no, unknown = [await self.restore(data) for data in ({key: True}, {key: False}, {})]
        self.assertIn("首页", yes[1])
        self.assertNotIn("首页", no[1])
        self.assertNotIn("首页", unknown[1])
        for message in no:
            self.assertIn("未完成练习：无", message)
        for message in unknown:
            self.assertIn("未完成练习：未知", message)
        for index in (0, 1):
            self.assertEqual(len({yes[index], no[index], unknown[index]}), 3)
        for invalid in (None, 1, "false"):
            self.assertEqual(await self.restore({key: invalid}), unknown)


if __name__ == "__main__":
    unittest.main()
