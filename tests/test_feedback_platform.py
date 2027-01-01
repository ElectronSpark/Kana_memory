"""Feedback ZIPs stay binary; reporting a dialog never grants its confirmation."""
import asyncio
import base64
from io import BytesIO
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock
import zipfile

import pytest

from kanamemory.platform_android import AndroidPlatform, PlatformError
from kanamemory.platform_desktop import DesktopPlatform, PlatformError as DesktopError


@pytest.fixture
def platform():
    service = AndroidPlatform.__new__(AndroidPlatform)
    service._closed = False
    service._backup_native = service._backup_events = None
    service._dynamic_proxy = lambda interface: interface
    service.documents = []

    class Document:
        def __init__(self, activity, events):
            self.events = events
            self.cancelled = False
            self.exportJson = Mock()
            self.exportZipBase64 = Mock()
            self.exportStream = Mock()
            self.writeExportBlock = Mock()
            self.finishExport = Mock()
            self.importJson = Mock()
            service.documents.append(self)

        def cancel(self):
            self.cancelled = True
            self.events.onComplete(None, True, None)

        def isCancelled(self): return self.cancelled

    classes = {
        "org.example.kanamemory.KanaBackupDocuments": Document,
        "org.example.kanamemory.KanaBackupDocuments$Events": object,
        "org.beeware.android.MainActivity": SimpleNamespace(singletonThis=object()),
        "android.content.DialogInterface$OnClickListener": object,
    }
    service._jclass = classes.__getitem__
    return service


def zip_payload():
    output = BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("feedback.json", '{"note":"假名の字迹"}'.encode())
        archive.writestr("screenshots/evidence.png", bytes(range(256)))
    return output.getvalue()


def test_feedback_export_routes_exact_binary_zip_and_waits_for_write(platform):
    async def run():
        payload = zip_payload()
        task = asyncio.create_task(platform.export_feedback(payload, "页面反馈.zip"))
        await asyncio.sleep(0)
        request = platform.documents[-1]
        filename, mime = request.exportStream.call_args.args
        assert filename == "页面反馈.zip"
        assert mime == 'application/zip'
        request.exportZipBase64.assert_not_called()
        request.exportJson.assert_not_called()
        request.importJson.assert_not_called()
        assert not task.done()
        request.events.onComplete('kana-backup-export-stream-v1', False, None)
        assert await task is True
        assert b''.join(base64.b64decode(call.args[0], validate=True) for call in request.writeExportBlock.call_args_list) == payload
        request.finishExport.assert_called_once_with()
        assert request.cancelled
        assert platform._backup_native is platform._backup_events is None
    asyncio.run(run())


@pytest.mark.parametrize("result", ["cancel", "error"])
def test_feedback_export_picker_cancellation_or_write_error_is_not_success(platform, result):
    async def run():
        task = asyncio.create_task(platform.export_feedback(zip_payload()))
        await asyncio.sleep(0)
        request = platform.documents[-1]
        request.events.onComplete(None, result == "cancel", "目标文件写入失败" if result == "error" else None)
        if result == "cancel":
            assert await task is False
        else:
            with pytest.raises(PlatformError, match="写入失败"):
                await task
        assert request.cancelled
        assert platform._backup_native is platform._backup_events is None
    asyncio.run(run())


def test_cancelled_export_cannot_complete_a_later_export_from_a_late_callback(platform):
    async def run():
        abandoned = asyncio.create_task(platform.export_feedback(zip_payload()))
        await asyncio.sleep(0)
        old = platform.documents[-1]
        abandoned.cancel()
        with pytest.raises(asyncio.CancelledError):
            await abandoned
        assert old.cancelled
        assert platform._backup_native is None
        current = asyncio.create_task(platform.export_feedback(zip_payload()))
        await asyncio.sleep(0)
        new = platform.documents[-1]
        old.events.onComplete(None, False, None)
        await asyncio.sleep(0)
        assert not current.done()
        assert platform._backup_native is new
        new.events.onComplete('kana-backup-export-stream-v1', False, None)
        assert await current is True
    asyncio.run(run())


def test_feedback_export_respects_existing_native_picker(platform):
    async def run():
        import_task = asyncio.create_task(platform.import_backup())
        await asyncio.sleep(0)
        with pytest.raises(PlatformError, match="当前的文件选择"):
            await platform.export_feedback(zip_payload())
        assert len(platform.documents) == 1
        request = platform.documents[0]
        request.importJson.assert_called_once_with()
        request.events.onComplete(None, True, None)
        assert await import_task is None
    asyncio.run(run())


@pytest.mark.parametrize("failure", [None, "window", "text", "screenshot"])
def test_reporting_dialog_cancels_before_capture_and_never_authorizes_action(platform, failure):
    async def run():
        future = asyncio.get_running_loop().create_future()
        text = SimpleNamespace(getText=Mock(return_value="删除全部学习数据？"))
        view = SimpleNamespace(getChildCount=lambda: 1, getChildAt=lambda index: text)
        native = SimpleNamespace(setButton=Mock(), getWindow=Mock(
            return_value=SimpleNamespace(getDecorView=lambda: view)))
        if failure == "window":
            native.getWindow.side_effect = RuntimeError("window destroyed")
        elif failure == "text":
            text.getText.side_effect = RuntimeError("view detached")
        class ConfirmDialog:
            _impl = SimpleNamespace(native=native, future=future)
        dialog = ConfirmDialog()
        platform.feedback_callback = Mock()

        def capture(actual_view):
            # The destructive action is already cancelled even if capture fails.
            assert future.done() and future.result() is False
            assert actual_view is view
            if failure == "screenshot":
                raise RuntimeError("bitmap unavailable")
            return b"image evidence"
        platform.capture_feedback_screenshot = Mock(side_effect=capture)
        destructive_action = Mock()

        async def confirm():
            if await future:
                destructive_action()
        pending = asyncio.create_task(confirm())
        platform.attach_feedback_dialog(dialog)
        which, caption, listener = native.setButton.call_args.args
        assert which == -3 and caption == "反馈"
        listener.onClick(native, which)
        assert future.done() and future.result() is False
        platform.feedback_callback.assert_not_called()  # Deferred until modal handler returns.
        await asyncio.sleep(0)
        await pending
        destructive_action.assert_not_called()
        platform.feedback_callback.assert_called_once()
        evidence = platform.feedback_callback.call_args.kwargs
        assert evidence["overlay"]["kind"] == "ConfirmDialog"
        if failure:
            assert evidence["screenshot"] is None
            assert evidence["overlay"]["capture_error"] == "RuntimeError"
        else:
            assert evidence["screenshot"] == b"image evidence"
            assert evidence["overlay"]["visible_text"] == ["删除全部学习数据？"]
        listener.onClick(native, which)
        await asyncio.sleep(0)
        platform.feedback_callback.assert_called_once()  # Duplicate native events are ignored.
    asyncio.run(run())


@pytest.fixture(params=["android", "desktop"])
def clipboard_platform(request, monkeypatch):
    """Native clipboard doubles only: these tests never access the real clipboard."""
    owner_thread = threading.get_ident()
    writes, events = [], []

    def forbidden_read(*args):
        raise AssertionError("Clipboard text must never be read.")

    monkeypatch.setattr(asyncio, "to_thread", Mock(side_effect=AssertionError("Must stay on UI thread.")))
    if request.param == "android":
        service = AndroidPlatform.__new__(AndroidPlatform)
        service._closed = False
        description = None

        def set_clip(clip):
            nonlocal description
            assert threading.get_ident() == owner_thread
            events.append("write")
            writes.append(clip.text)
            description = SimpleNamespace(getLabel=lambda: clip.label)

        def get_description():
            assert writes  # No metadata is read before our own write succeeds.
            events.append("description")
            return description

        manager = SimpleNamespace(setPrimaryClip=Mock(side_effect=set_clip),
            getPrimaryClipDescription=Mock(side_effect=get_description),
            getPrimaryClip=Mock(side_effect=forbidden_read))
        service._context = SimpleNamespace(getSystemService=Mock(return_value=manager))
        create_clip = Mock(side_effect=lambda label, text: SimpleNamespace(label=label, text=text))
        service._jclass = {
            "android.content.Context": SimpleNamespace(CLIPBOARD_SERVICE="clipboard"),
            "android.content.ClipData": SimpleNamespace(newPlainText=create_clip),
        }.__getitem__
        return SimpleNamespace(service=service, error=PlatformError, writes=writes,
            native=manager, events=events, create_clip=create_clip, name=request.param)

    def set_text(text, text_format):
        assert threading.get_ident() == owner_thread
        assert text_format is unicode_format
        events.append("write")
        writes.append(text)

    unicode_format = object()
    clipboard = SimpleNamespace(SetText=Mock(side_effect=set_text), GetText=Mock(side_effect=forbidden_read))
    forms = SimpleNamespace(Clipboard=clipboard, TextDataFormat=SimpleNamespace(UnicodeText=unicode_format))
    monkeypatch.setitem(sys.modules, "System", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "System.Windows", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "System.Windows.Forms", forms)
    return SimpleNamespace(service=DesktopPlatform(), error=DesktopError, writes=writes,
        native=clipboard, events=events, name=request.param)


@pytest.mark.parametrize("text", ["反馈：假名の字迹 😀\n第二行\r\n  保留空格  ",
                                    "字" * (128 * 1024), "😀" * (64 * 1024)],
                         ids=["unicode-newlines", "bmp-limit", "astral-limit"])
def test_copy_text_is_complete_unicode_on_calling_thread(clipboard_platform, text):
    p = clipboard_platform
    assert asyncio.run(p.service.copy_text(text)) is True
    assert p.writes == [text]
    assert p.events == (["write", "description"] if p.name == "android" else ["write"])


@pytest.mark.parametrize("text", [None, b"bytes", "", " \n\t", "before\x00after", "\ud800",
                                    "字" * (128 * 1024 + 1), "😀" * (64 * 1024 + 1)],
                         ids=["none", "bytes", "empty", "whitespace", "nul", "surrogate",
                              "bmp-too-large", "astral-too-large"])
def test_copy_text_invalid_or_large_content_is_never_truncated_or_written(clipboard_platform, text):
    p = clipboard_platform
    with pytest.raises(p.error):
        asyncio.run(p.service.copy_text(text))
    assert p.writes == []
    assert p.events == []
    if p.name == "android":
        p.create_clip.assert_not_called()
        p.service._context.getSystemService.assert_not_called()
    else:
        p.native.SetText.assert_not_called()


def test_copy_text_closed_service_does_not_report_success(clipboard_platform):
    p = clipboard_platform
    p.service._closed = True
    assert asyncio.run(p.service.copy_text("完整反馈")) is False
    assert p.writes == []
    assert p.events == []


def test_copy_text_native_failure_does_not_report_success_or_read_back(clipboard_platform):
    p = clipboard_platform
    setter = p.native.setPrimaryClip if p.name == "android" else p.native.SetText
    setter.side_effect = RuntimeError("native service busy")
    with pytest.raises(p.error, match="未能复制"):
        asyncio.run(p.service.copy_text("完整反馈"))
    assert p.writes == []
    if p.name == "android":
        p.native.getPrimaryClipDescription.assert_not_called()


@pytest.mark.parametrize("failure", ["missing_service", "missing_description", "different_label", "metadata_error"])
@pytest.mark.parametrize("clipboard_platform", ["android"], indirect=True)
def test_android_copy_requires_confirmation_of_its_own_write(clipboard_platform, failure):
    p = clipboard_platform
    if failure == "missing_service":
        p.service._context.getSystemService.return_value = None
    elif failure == "metadata_error":
        p.native.getPrimaryClipDescription.side_effect = RuntimeError("metadata unavailable")
    else:
        p.native.getPrimaryClipDescription.side_effect = None
        p.native.getPrimaryClipDescription.return_value = (None if failure == "missing_description"
            else SimpleNamespace(getLabel=lambda: "another-write"))
    with pytest.raises(p.error):
        asyncio.run(p.service.copy_text("完整反馈"))
    p.native.getPrimaryClip.assert_not_called()
    if failure == "missing_service":
        p.create_clip.assert_not_called()
        assert p.writes == []


@pytest.mark.parametrize("clipboard_platform", ["android"], indirect=True)
def test_android_copy_uses_a_fresh_marker_for_each_request(clipboard_platform):
    p = clipboard_platform
    assert asyncio.run(p.service.copy_text("第一次")) is True
    assert asyncio.run(p.service.copy_text("第二次")) is True
    labels = [call.args[0] for call in p.create_clip.call_args_list]
    assert len(set(labels)) == 2
    p.native.getPrimaryClip.assert_not_called()


@pytest.mark.parametrize("clipboard_platform", ["desktop"], indirect=True)
def test_desktop_copy_unavailable_backend_is_not_success(clipboard_platform, monkeypatch):
    p = clipboard_platform
    monkeypatch.delattr(sys.modules["System.Windows.Forms"], "Clipboard")
    with pytest.raises(p.error, match="未能复制"):
        asyncio.run(p.service.copy_text("完整反馈"))
    assert p.writes == []


def test_feedback_screenshot_copies_native_png_buffer_exactly(platform):
    png = b"\x89PNG\r\n\x1a\n" + bytes(range(256))
    events = []

    class Bitmap:
        @staticmethod
        def createBitmap(width, height, config):
            events.append(("bitmap", width, height))
            return SimpleNamespace(compress=lambda fmt, quality, out: out.write(png) or True,
                                   recycle=lambda: events.append("recycled"))

    class Output:
        def __init__(self): self.data = bytearray()
        def write(self, raw): self.data.extend(raw)
        def toByteArray(self): return self.data  # buffer-protocol array, like Chaquopy byte[]
        def close(self): events.append("closed")

    classes = {
        "android.graphics.Bitmap": Bitmap,
        "android.graphics.Bitmap$Config": SimpleNamespace(ARGB_8888="argb"),
        "android.graphics.Bitmap$CompressFormat": SimpleNamespace(PNG="png"),
        "android.graphics.Canvas": lambda bitmap: SimpleNamespace(scale=lambda x, y: None),
        "java.io.ByteArrayOutputStream": Output,
    }
    platform._jclass = classes.__getitem__
    view = SimpleNamespace(getWidth=lambda: 400, getHeight=lambda: 800, draw=lambda canvas: None)
    raw = platform.capture_feedback_screenshot(view)
    assert type(raw) is bytes and raw == png
    assert events == [("bitmap", 400, 800), "closed", "recycled"]


def _fake_screenshot_env(platform, png=b"\x89PNG\r\n\x1a\nfake"):
    events = []
    bitmaps = []

    class DrawHandlerView:
        def __init__(self, width, height, *, visible_rect=None, offset=(0, 0),
                     visibility=0, draw_error=None):
            self._w, self._h = width, height
            self._visible_rect = visible_rect
            self._offset = offset
            self._visibility = visibility
            self._draw_error = draw_error

        def getWidth(self): return self._w
        def getHeight(self): return self._h
        def getVisibility(self): return self._visibility

        def setVisibility(self, value):
            events.append(("visibility", self, value))
            self._visibility = value

        def getGlobalVisibleRect(self, rect, point):
            if self._visible_rect is None:
                return False
            rect.left, rect.top, rect.right, rect.bottom = self._visible_rect
            point.x, point.y = self._offset
            return True

        def draw(self, canvas):
            # Reproduce toga_android's Context.reset_transform() calling setMatrix(None).
            canvas.setMatrix(None)
            events.append(("canvas_draw", self, canvas.bitmap.width, canvas.bitmap.height, self._visibility))
            if self._draw_error is not None:
                raise self._draw_error

    class FakeRect:
        left = top = right = bottom = 0

    class FakePoint:
        x = y = 0

    class FakePaint:
        def __init__(self):
            self.filtered = False

        def setFilterBitmap(self, enabled):
            self.filtered = bool(enabled)

    class FakeBitmap:
        def __init__(self, width, height):
            self.width, self.height = width, height
            self.recycled = False
            bitmaps.append(self)

        @staticmethod
        def createBitmap(width, height, config):
            events.append(("bitmap", width, height))
            return FakeBitmap(width, height)

        def compress(self, fmt, quality, out):
            out.write(png)
            return True

        def recycle(self):
            self.recycled = True
            events.append(("recycled", self.width, self.height))

    class FakeCanvas:
        def __init__(self, bitmap):
            self.bitmap = bitmap

        def scale(self, x, y):
            events.append(("scale", round(x, 4), round(y, 4)))

        def save(self):
            events.append(("save", self.bitmap.width, self.bitmap.height))

        def restore(self):
            events.append(("restore", self.bitmap.width, self.bitmap.height))

        def setMatrix(self, matrix):
            events.append(("setMatrix", self.bitmap.width, self.bitmap.height, matrix))

        def clipRect(self, left, top, right, bottom):
            events.append(("clipRect", left, top, right, bottom))

        def drawBitmap(self, child_bitmap, dx, dy, paint):
            events.append(("drawBitmap", child_bitmap.width, child_bitmap.height, dx, dy,
                           bool(paint and paint.filtered)))

    class FakeOutput:
        def __init__(self): self.data = bytearray()
        def write(self, raw): self.data.extend(raw)
        def toByteArray(self): return self.data
        def close(self): events.append("closed")

    classes = {
        "android.graphics.Bitmap": FakeBitmap,
        "android.graphics.Bitmap$Config": SimpleNamespace(ARGB_8888="argb"),
        "android.graphics.Bitmap$CompressFormat": SimpleNamespace(PNG="png"),
        "android.graphics.Canvas": FakeCanvas,
        "android.graphics.Paint": FakePaint,
        "android.graphics.Point": FakePoint,
        "android.graphics.Rect": FakeRect,
        "java.io.ByteArrayOutputStream": FakeOutput,
        "org.beeware.android.DrawHandlerView": DrawHandlerView,
    }
    platform._jclass = classes.__getitem__
    return DrawHandlerView, events, bitmaps


def test_feedback_screenshot_composites_scrolled_draw_handler_view_cleanly(platform):
    DrawHandlerView, events, bitmaps = _fake_screenshot_env(platform)
    # Diagram sits at y=120..420 in root coordinates, clipped at y=200 by an ancestor ScrollView;
    # root itself has a non-zero global offset (0, 20) to verify relative subtraction.
    diagram = DrawHandlerView(900, 300, visible_rect=(48, 220, 948, 440), offset=(48, 140))

    class Container:
        def __init__(self, children, *, visibility=0):
            self._children = children
            self._visibility = visibility
        def getVisibility(self): return self._visibility
        def getChildCount(self): return len(self._children)
        def getChildAt(self, index): return self._children[index]

    class Root(Container):
        def getWidth(self): return 1080
        def getHeight(self): return 3200  # triggers scale = 2560 / 3200 = 0.8
        def getGlobalVisibleRect(self, rect, point):
            rect.left, rect.top, rect.right, rect.bottom = (0, 20, 1080, 3220)
            point.x, point.y = (0, 20)
            return True
        def draw(self, canvas):
            # During full-window pass, the diagram must be INVISIBLE so setMatrix(None) never smears.
            assert diagram.getVisibility() == 4
            events.append("root_draw")

    root = Root([Container([diagram])])
    raw = platform.capture_feedback_screenshot(root)
    assert raw == b"\x89PNG\r\n\x1a\nfake"
    assert diagram.getVisibility() == 0
    assert all(b.recycled for b in bitmaps)
    assert ("bitmap", 900, 300) in events
    assert ("canvas_draw", diagram, 900, 300, 0) in events
    assert ("clipRect", 48, 200, 948, 420) in events
    assert ("drawBitmap", 900, 300, 48.0, 120.0, True) in events
    # Root draw happened before diagram was restored and composited.
    assert events.index("root_draw") < events.index(("canvas_draw", diagram, 900, 300, 0))


def test_feedback_screenshot_skips_hidden_and_offscreen_draw_handler_views(platform):
    DrawHandlerView, events, bitmaps = _fake_screenshot_env(platform)
    offscreen = DrawHandlerView(300, 200, visible_rect=None)
    invisible = DrawHandlerView(300, 200, visible_rect=(0, 0, 300, 200), visibility=4)
    in_hidden_parent = DrawHandlerView(300, 200, visible_rect=(0, 0, 300, 200), visibility=0)
    oversized = DrawHandlerView(4000, 4000, visible_rect=(0, 0, 400, 400))

    class Container:
        def __init__(self, children, *, visibility=0):
            self._children, self._visibility = children, visibility
        def getVisibility(self): return self._visibility
        def getChildCount(self): return len(self._children)
        def getChildAt(self, index): return self._children[index]

    class Root(Container):
        def getWidth(self): return 400
        def getHeight(self): return 800
        def draw(self, canvas): events.append("root_draw")

    root = Root([offscreen, invisible, Container([in_hidden_parent], visibility=8), oversized])
    platform.capture_feedback_screenshot(root)
    assert len(bitmaps) == 1 and bitmaps[0].recycled
    assert not any(ev[0] == "visibility" for ev in events if isinstance(ev, tuple))
    assert not any(ev[0] == "drawBitmap" for ev in events if isinstance(ev, tuple))


def test_feedback_screenshot_restores_visibility_on_draw_error_and_isolates_canvas_error(platform):
    DrawHandlerView, events, bitmaps = _fake_screenshot_env(platform)
    diagram = DrawHandlerView(200, 100, visible_rect=(10, 20, 210, 120), offset=(10, 20))

    class FailingRoot:
        def getWidth(self): return 400
        def getHeight(self): return 800
        def getChildCount(self): return 1
        def getChildAt(self, index): return diagram
        def draw(self, canvas):
            assert diagram.getVisibility() == 4
            raise RuntimeError("root draw failed")

    with pytest.raises(RuntimeError, match="root draw failed"):
        platform.capture_feedback_screenshot(FailingRoot())
    assert diagram.getVisibility() == 0
    assert all(b.recycled for b in bitmaps)

    # A failing DrawHandlerView overlay must recycle its bitmap and still return the screenshot.
    broken = DrawHandlerView(200, 100, visible_rect=(10, 20, 210, 120), offset=(10, 20),
                             draw_error=RuntimeError("canvas draw failed"))
    healthy = DrawHandlerView(150, 80, visible_rect=(10, 140, 160, 220), offset=(10, 140))

    class GoodRoot:
        def getWidth(self): return 400
        def getHeight(self): return 800
        def getChildCount(self): return 2
        def getChildAt(self, index): return [broken, healthy][index]
        def draw(self, canvas): events.append("root_draw")

    raw = platform.capture_feedback_screenshot(GoodRoot())
    assert raw == b"\x89PNG\r\n\x1a\nfake"
    assert broken.getVisibility() == 0 and healthy.getVisibility() == 0
    assert all(b.recycled for b in bitmaps)
    assert ("drawBitmap", 150, 80, 10.0, 140.0, False) in events
