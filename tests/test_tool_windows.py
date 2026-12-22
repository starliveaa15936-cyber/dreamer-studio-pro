import os
import tempfile
import unittest
from unittest.mock import patch


class ToolWindows(unittest.TestCase):
    def test_preflight_actions_stay_visible_with_shorts(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication, QPushButton
        from core.preflight import PreflightReport
        from ui_widgets import PreflightDialog
        from ui_tools import ToolCanvas

        global _app
        _app = QApplication.instance() or QApplication([])
        report = PreflightReport(job_summaries=["主片 16:9 (4 分 04 秒)"] + [
            f"9:16 短片 S{i} (13 秒)" for i in range(1, 4)])
        dlg = PreflightDialog(report)
        self.addCleanup(dlg.close)
        dlg.show()
        go = next(b for b in dlg.findChildren(QPushButton) if "立即開始合成" in b.text())
        canvas = dlg.findChild(ToolCanvas)
        for width in (680, 460):
            dlg.resize(width, 510)
            _app.processEvents()
            self.assertEqual(canvas.horizontalScrollBar().maximum(), 0)
            self.assertTrue(go.visibleRegion().contains(go.rect()))
            self.assertFalse(canvas.isAncestorOf(go))
        go.click()
        self.assertEqual(dlg.result_action, "proceed")

    def test_shared_tools(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication, QLabel, QPushButton
        from PyQt6 import sip
        import ui_widgets as u
        from ui_tools import ToolCanvas
        from core.preflight import PreflightReport
        from core.projects import ProjectLibrary, BatchRenderQueue

        global _app
        _app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temp:
            from types import SimpleNamespace
            from pathlib import Path
            from PyQt6.QtWidgets import QWidget
            from PIL import Image

            owner = QWidget()
            image = str(Path(temp) / "station.png")
            Image.new("RGB", (32, 32)).save(image)
            owner.media_bin = SimpleNamespace(paths=[image, "audio.mp3"])
            board = u.StoryboardEditorDialog([], parent=owner)
            self.assertEqual(board.source.count(), 1)
            for _ in range(3):
                board.append_source.click()
            board.result_items[0]["start_sec"] = 1
            self.assertEqual(len(board.result_items), 3)
            self.assertIsNone(board.result_items[1]["start_sec"])
            tools = [
                u.InsertLyricDialog("00:01.00", [(0, "雨中的月台", True)]),
                u.SessionChoiceDialog("海邊車站", 3, "station.wav", False),
                u.LrclibSearchDialog(),
                board,
                u.PreflightDialog(PreflightReport()),
                u.MissingLyricsDialog([]),
                u.ProjectManagerDialog(ProjectLibrary(temp)),
                u.BatchQueueDialog(BatchRenderQueue(), lambda: None),
                u.WordTimingEditorDialog([]),
                u.LocalTranslateDialog(),
                u.YouTubePublishDialog("海邊車站", "雨中的月台", "", temp, "white"),
                u.AudioExtendDialog("station.wav", 60, temp),
            ]
            for w in tools:
                with self.subTest(tool=type(w).__name__):
                    w.show()
                    _app.processEvents()
                    canvas = w.findChild(ToolCanvas)
                    self.assertTrue(w.findChild(QLabel, "ToolTitle").text())
                    for width, height in [(900, 600), (500, 350)]:
                        w.resize(width, height)
                        _app.processEvents()
                        self.assertLessEqual(w.height(), height)
                        self.assertLessEqual(w.width(), width)
                        buttons = [
                            b for b in w.findChildren(QPushButton) if b.isVisible()
                        ]
                        self.assertTrue(buttons)
                        if isinstance(w, u.PreflightDialog):
                            for button in buttons:
                                self.assertTrue(button.visibleRegion().contains(button.rect()))
                            continue
                        canvas.ensureWidgetVisible(buttons[-1], 0, 0)
                        point = buttons[-1].mapTo(
                            canvas.viewport(), buttons[-1].rect().center()
                        )
                        self.assertTrue(canvas.viewport().rect().contains(point))
                    w.close()
                    sip.delete(w)
            sip.delete(owner)

    def test_payment_rejection(self):
        from core import gen_media as g
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            lib = g.Library(Path(folder))
            try:
                with patch.object(
                    g, "profile", return_value={"studio": "studio-test"}
                ), patch.object(g, "connect", return_value={"x-goog-api-key": "test-only"}), patch.object(
                    g.requests, "request"
                ) as call:
                    call.return_value.status_code = 402
                    with self.assertRaises(g.PaymentRejected):
                        lib.run(g.Job("studio", "雨"), 1, 1, True)
                    call.assert_called_once()
                    self.assertEqual(lib.total(), 0)
                    self.assertEqual(lib.recent()[0]["status"], "付款遭拒")
            finally:
                lib.db.close()

    def test_unused_shelf_media_available_for_cover(self):
        from pathlib import Path
        from studio.render_mixin import RenderMixin
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as folder:
            paths = [str(Path(folder) / name) for name in ("a.png", "b.mp4", "c.wav")]
            for path in paths:
                Path(path).touch()
            project = SimpleNamespace(
                storyboard_paths=[paths[0]],
                media_bin=SimpleNamespace(paths=paths + ["missing.png"]),
            )
            candidates = RenderMixin._collect_cover_candidates(project)
            self.assertEqual([path for _, path in candidates], paths[:2])
