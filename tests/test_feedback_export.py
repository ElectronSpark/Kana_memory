"""Synthetic feedback only. Delivery never reaches a platform service."""
from base64 import b64decode
from io import BytesIO
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.feedback_store import FeedbackStore

PNG = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


class FeedbackExport(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = FeedbackStore(":memory:")
        self.addCleanup(self.store.close)
        self.photo = self.store.create("first", {"draft": "A"}, screenshot=PNG)["id"]
        self.plain = self.store.create("second", {"draft": "B"})["id"]
        self.packet = self.store.prepare_export()

    def test_report_matches_attachments_and_context(self):
        with ZipFile(BytesIO(self.packet.payload)) as archive:
            report = archive.read("REPORT.md").decode().split("\n## ")[1:]
            records = json.loads(archive.read("feedback.json"))["records"]
            path = f"screenshots/{self.photo}.png"
            self.assertEqual([p for p in archive.namelist() if p.startswith("screenshots/")], [path])
            self.assertEqual(archive.read(path), PNG)
            self.assertEqual(self.packet.screenshot_count, 1)
            for row, section in zip(records, report, strict=True):
                present = row["id"] == self.photo
                self.assertIn(row["id"], section.splitlines()[0])
                self.assertEqual(row["context"], {"draft": "A" if present else "B"})
                self.assertEqual(row["screenshot"]["path"], path if present else None)
                self.assertEqual("未附截图" in section, not present)
                self.assertEqual(path in section, present)
        self.assertEqual(self.store.prepare_export(format="text").screenshot_count, 0)

    def test_edit_after_preparation_stays_open(self):
        self.store.update(self.photo, note="new")
        outcome = self.store.archive_exported(self.packet.receipt)
        self.assertEqual(outcome["archived_ids"], [self.plain])
        self.assertEqual(outcome["changed"], 1)
        self.assertEqual(self.store.get(self.photo)["status"], "open")
        self.assertEqual(self.store.get(self.photo)["note"], "new")

    async def deliver(self, saved, archive_result):
        from kanamemory import feedback_ui as ui

        status = SimpleNamespace(text="")
        job = SimpleNamespace(
            run=AsyncMock(return_value=SimpleNamespace(prepared=self.packet, timings_ms={}, content_stamp=1)),
            archive=AsyncMock(side_effect=archive_result if isinstance(archive_result, Exception) else None,
                              return_value=archive_result),
        )
        tasks = []
        app = SimpleNamespace(
            page="report_detail", _page_token=1, _feedback_export_status=status,
            loop=SimpleNamespace(create_task=tasks.append), alert=Mock(),
            _feedback_export_settings=lambda: {"format": "zip", "archive": True},
            platform=SimpleNamespace(export_feedback=AsyncMock(return_value=saved)),
        )
        with patch.object(ui._rt, "create_export_job", return_value=job), patch.object(ui, "request_refresh"):
            ui.FeedbackUIMixin.export_feedback_records(app)
            await tasks.pop()
        app.platform.export_feedback.assert_awaited_once()
        self.assertEqual(app.platform.export_feedback.await_args.args[0], self.packet.payload)
        if saved:
            job.archive.assert_awaited_once_with(self.packet.receipt, 1)
            app.alert.assert_called_once_with(status.text)
            self.assertIn("已导出", status.text)
            self.assertIn("1 条未附截图", status.text)
        else:
            job.archive.assert_not_awaited()
        return status.text

    async def test_cancel_does_not_archive(self):
        self.assertIn("未导出", await self.deliver(False, None))

    async def test_archive_error_leaves_delivery_result_visible(self):
        self.assertIn("归档未完成", await self.deliver(True, OSError("busy")))

    async def test_stamp_change_leaves_delivery_result_visible(self):
        self.assertIn("未自动归档", await self.deliver(True, None))
