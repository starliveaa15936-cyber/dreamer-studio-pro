"""Keeps the interface on one set of colours, sizes and icons (ui_theme.py)."""
import ast
import os
import re
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QPushButton

import ui_theme as theme

ROOT = Path(__file__).resolve().parent.parent
FILES = [ROOT / name for name in ("app.py", "studio_app.py", "ui_widgets.py", "ui_tools.py")]
FILES += sorted((ROOT / "studio").glob("*.py"))

# Colours of the video itself come from core/ and mv_renderer.py. If one ever has to be written in an
# interface file, list it here: {"file.py": {"#RRGGBB"}}.
VIDEO_COLOURS = {}
# Saved choices. PlainComboBox and theme.plain hide the picture, the stored text must not change.
SAVED_LABELS = {
    "✨ 奢華金框播放卡（動態字舞台＋滾動歌詞）",
    "🌸 全螢幕日系海報",
    "🔴 YouTube 經典紅白",
    "✨ 奢華金框播放卡（16:9 圓角卡＋動態字舞台＋滾動歌詞）",
}
HEX = re.compile(r"#(?:[0-9A-Fa-f]{8}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{3})\b")
# Emoji and the symbols that used to stand in for icons. Arrows inside sentences (→) are fine.
PICTURES = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u23E9-\u23FA\u2B00-\u2BFF\u25B2\u25B6\u25BC\u25BE\u25C0\u21B6\u21B7\u21BA]")


def strings(path):
    """Every string in the file except docstrings, with its line."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docs.add(id(first.value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            yield node.lineno, node.value


class Rules(unittest.TestCase):
    def offences(self, bad):
        return [f"{p.relative_to(ROOT)}:{n}: {text[:60]!r}" for p in FILES for n, text in strings(p) if bad(p, text)]

    def test_colours_only_in_the_theme(self):
        found = self.offences(lambda p, s: any(c not in VIDEO_COLOURS.get(p.name, ()) for c in HEX.findall(s)))
        self.assertEqual(found, [], "Use a colour from ui_theme.py")

    def test_no_literal_rgb_in_interface_painting(self):
        found = []
        for path in FILES:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "QColor":
                    if node.args and all(isinstance(a, ast.Constant) for a in node.args):
                        found.append(f"{path.relative_to(ROOT)}:{node.lineno}")
        self.assertEqual(found, [], "Use theme.color()")

    def test_type_sizes_only_in_the_theme(self):
        found = self.offences(lambda p, s: re.search(r"font-(?:size|family)\s*:", s))
        self.assertEqual(found, [], "Use theme.text() or theme.font()")
        self.assertEqual(set(re.findall(r"font-size:\s*(\d+)px", theme.APP_QSS)),
                         {str(n) for n in (theme.SMALL, theme.BASE, theme.LARGE)})

    def test_no_pictures_in_text(self):
        found = self.offences(lambda p, s: s not in SAVED_LABELS and PICTURES.search(s))
        self.assertEqual(found, [], "Use theme.set_icon() or theme.icon_only()")


class Theme(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_plain_drops_only_the_picture(self):
        for saved in SAVED_LABELS:
            self.assertEqual(theme.plain(saved), saved[1:].strip())
        self.assertEqual(theme.plain("30fps (推薦)"), "30fps (推薦)")
        self.assertEqual(theme.plain("＋ 匯入 MV"), "＋ 匯入 MV")

    def test_choices_keep_their_saved_text(self):
        from ui_widgets import PlainComboBox
        box = PlainComboBox()
        self.addCleanup(box.deleteLater)
        box.addItems(sorted(SAVED_LABELS))
        for saved in SAVED_LABELS:
            box.setCurrentText(saved)
            self.assertEqual(box.currentText(), saved)
            shown = box.itemDelegate().displayText(box.currentText(), box.locale())
            self.assertEqual(shown, theme.plain(saved))

    def test_every_icon_draws(self):
        for name in theme.ICONS:
            image = theme.pixmap(name).toImage()
            drawn = any(image.pixelColor(x, y).alpha() for x in range(image.width()) for y in range(image.height()))
            self.assertTrue(drawn, name)

    def test_icon_buttons_have_a_spoken_name(self):
        button = theme.icon_only(QPushButton(), "undo", "復原")
        self.addCleanup(button.deleteLater)
        self.assertEqual((button.text(), button.accessibleName(), button.toolTip()), ("", "復原", "復原"))
        self.assertFalse(button.icon().isNull())


class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import tempfile
        cls.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        from unittest.mock import patch
        env = patch.dict(os.environ, DREAMER_CONFIG_DIR=folder.name)
        env.start()
        cls.addClassCleanup(env.stop)
        import studio_app
        cls.old_sheet = cls.app.styleSheet()
        cls.app.setStyleSheet(studio_app.STUDIO_QSS)
        cls.addClassCleanup(lambda: cls.app.setStyleSheet(cls.old_sheet))
        cls.window = studio_app.DreamerStudioWindow(prompt_session=False)
        cls.window.save_last_config = cls.window.save_session_state = lambda *a, **k: None
        cls.addClassCleanup(cls.window.deleteLater)

    def test_fits_a_small_laptop(self):
        hint = self.window.minimumSizeHint()
        self.assertLessEqual(hint.width(), 1366)
        self.assertLessEqual(hint.height(), 768)

    def test_one_solid_accent_button_per_page(self):
        from PyQt6.QtWidgets import QAbstractButton
        w = self.window
        for index, tab in enumerate(w._tab_btns):
            w._switch_tab(tab, index)
            solid = [b.text() for b in w.findChildren(QAbstractButton)
                     if b.property("variant") == "primary" and b.isVisibleTo(w)]
            self.assertEqual(len(solid), 1, (tab, solid))
            self.assertEqual(w.btn_convert.property("variant") == "primary", tab == "export")
        w._switch_tab("studio", 0)


if __name__ == "__main__":
    unittest.main()
