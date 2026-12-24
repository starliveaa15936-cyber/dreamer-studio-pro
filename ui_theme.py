"""The one place that defines how the interface looks: colours, type, spacing and icons.

Other interface modules use the names below and never write a colour code
(tests/test_ui_theme.py enforces it). Colours that end up in the video itself
are part of the video settings and do not belong here.

This stays outside the studio package because ui_widgets needs it, and importing
anything from studio loads the mixins, which import ui_widgets.
"""

import os
import re
import tempfile
from string import Template

from PyQt6.QtCore import QByteArray, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

# ---- surfaces and text ------------------------------------------------------
BG = "#17181A"
DEEP = "#101113"
PANEL = "#1F2023"
RAISED = "#2A2B2F"
BUTTON = "#303136"
HOVER = "#3B3C42"
LINE = "#44464C"
TEXT = "#ECECEE"
TEXT_2 = "#C9CACE"
HINT = "#A3A5AB"
DISABLED = "#74767D"
WHITE = "#FFFFFF"

# ---- accent: export, the current tab, sliders and selection only -------------
ACCENT = "#FF8A66"
ACCENT_HOVER = "#FFA184"
ON_ACCENT = "#26100A"
SELECTED = "#54352C"
ON_SELECTED = "#FFC4B0"

# ---- states -----------------------------------------------------------------
INFO = TEXT_2
OK = "#8FD0A8"
WARN = "#EBC06D"
BAD = "#F59A97"
OK_BG = "#22362B"
WARN_BG = "#3A2F1C"
BAD_BG = "#472A2B"
BAD_LINE = "#7A4544"
SUGGEST = "#7FD6C8"  # Lyrics added by the recogniser, still to be reviewed.
SUGGEST_BG = "#1D3F3B"

# ---- timeline ---------------------------------------------------------------
TRACK_LYRIC = "#5B4A7D"
TRACK_LYRIC_ON = "#7460A0"
TRACK_LYRIC_LINE = "#9C8AC4"
TRACK_MUSIC = "#1F4A45"
WAVEFORM = "#6FC7BA"
TRACK_CLIP = "#3C4048"
TRACK_CLIP_ALT = "#4A4F59"
TRACK_OVERLAY = "#4A4F59"
TRACK_SOUND = "#2C5A54"
PLAYHEAD = WHITE
# One colour per short, so its range on the timeline matches its card.
SHORT_SLOTS = (OK, "#8FB8E8", "#C3A6EC", WARN, "#EFA3C4")

# ---- type, spacing and sizes ------------------------------------------------
SMALL, BASE, LARGE = 13, 14, 16
SPACE = (4, 8, 12, 16)
RADIUS, PANEL_RADIUS = 8, 10
CONTROL_H, ICON_BUTTON = 36, 38
FAMILY = "Microsoft JhengHei UI"
NUMBERS = "Segoe UI"  # Its digits all have the same width.


def color(value, alpha=None):
    c = QColor(value)
    if alpha is not None:
        c.setAlpha(alpha)
    return c


def font(size=SMALL, bold=False, numbers=False):
    f = QFont(NUMBERS if numbers else FAMILY)
    f.setPixelSize(size)
    if bold:
        f.setWeight(QFont.Weight.Bold)
    return f


def text(tone=TEXT, size=SMALL, bold=False, numbers=False, extra=""):
    """Style for one label. Status labels call this again when their tone changes."""
    return (
        f"color: {tone}; font-size: {size}px; font-weight: {700 if bold else 400};"
        + (f' font-family: "{NUMBERS}", "{FAMILY}";' if numbers else "")
        + " border: none; background: transparent;" + extra
    )


# The render engine also reports to the command line, so it names colours itself.
_ENGINE_TONES = {
    "#34D399": OK, "#10B981": OK, "#F59E0B": WARN, "#F5B942": WARN, "#FBBF24": WARN,
    "#FB7185": BAD, "#F43F5E": BAD, "#FDA4AF": BAD,
}
_OWN_TONES = {INFO, OK, WARN, BAD, HINT, TEXT, ACCENT}


def tone(value):
    """The interface's colour for a status reported by the engine."""
    return value if value in _OWN_TONES else _ENGINE_TONES.get(str(value).upper(), INFO)


# ---- wording ----------------------------------------------------------------
_PICTURES = "\u2139\u231a-\u23ff\u2600-\u27bf\u2b00-\u2bff\U0001f000-\U0001faff\ufe0f\u200d"
_LEADING = re.compile(rf"(^|[\]】」]\s*|[：:]\s*|\n[ \t]*)[{_PICTURES}\u3030]+\s*")


def plain(label):
    """A label without its decorative pictures.

    Preset names and many choices are also keys in saved projects, so the stored
    text keeps its pictures and only what is shown goes through here.
    """
    return _LEADING.sub(r"\1", str(label))


# ---- icons ------------------------------------------------------------------
# 24 x 24 line drawings. A path in FILLED is a solid shape instead.
ICONS = {
    "素材": "M3 5h7l2 3h9v12H3z M3 11h18",
    "歌詞": "M5 4h14v16H5z M8 8h8 M8 12h8 M8 16h5",
    "視覺": "M3 4h18v16H3z M3 17l6-6 4 4 3-3 5 5 M15 8h2",
    "排版": "M4 4h16v16H4z M4 10h16 M10 10v10",
    "短片": "M6 2h12v20H6z M10 9l4 3-4 3z",
    "合輯": "M3 6h18v14H3z M6 3h12 M10 10l5 3-5 3z",
    "片段": "M3 5h18v14H3z M8 5v14 M16 5v14 M11 9l3 3-3 3z",
    "匯出": "M5 14v6h14v-6 M12 16V3 M7 8l5-5 5 5",
    "風格": "M12 3a9 9 0 1 0 0 18c1.5 0 2-1 1.6-2-.6-1.600.4-3 2-3H18a3 3 0 0 0 3-3c0-5.500-4-10-9-10z M8 10v.5 M12 7.500v.5 M16 10v.5",
    "元素": "M4 4h6v6H4z M17 4a3 3 0 1 0 0 6 3 3 0 0 0 0-6z M4 14h6v6H4z M14 14h6v6h-6z",
    "menu": "M4 7h16 M4 12h16 M4 17h16",
    "sliders": "M4 7h10 M18 7h2 M16 5v4 M4 17h2 M10 17h10 M8 15v4",
    "cut": "M6 3a3 3 0 1 0 0 6 3 3 0 0 0 0-6z M6 15a3 3 0 1 0 0 6 3 3 0 0 0 0-6z M20 4 8.100 15.900 M14.500 14.500 20 20 M8.100 8.100 12 12",
    "landscape": "M3 6h18v12H3z",
    "mic": "M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3z M5 11a7 7 0 0 0 14 0 M12 18v3",
    "undo": "M9 14 4 9l5-5 M4 9h10a6 6 0 0 1 0 12h-3",
    "redo": "m15 14 5-5-5-5 M20 9H10a6 6 0 0 0 0 12h3",
    "close": "M6 6l12 12 M18 6 6 18",
    "minimize": "M5 12h14",
    "maximize": "M5 5h14v14H5z",
    "restore": "M8 8V4h12v12h-4 M4 8h12v12H4z",
    "folder": "M3 6h7l2 3h9v10H3z",
    "trash": "M4 7h16 M9 7V4h6v3 M6 7l1 13h10l1-13 M10 11v5 M14 11v5",
    "check": "M5 12l5 5 9-10",
    "plus": "M12 5v14 M5 12h14",
    "search": "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14z M16 16l5 5",
    "up": "M12 19V5 M6 11l6-6 6 6",
    "down": "M12 5v14 M6 13l6 6 6-6",
    "chevron-down": "M6 9l6 6 6-6",
    "chevron-up": "M6 15l6-6 6 6",
    "chevron-right": "M9 6l6 6-6 6",
    "reset": "M4 5v5h5 M5 10a8 8 0 1 1-1 5",
    "shuffle": "M3 7h4l10 10h4 M3 17h4l3-3 M14 10l3-3h4 M18 4l3 3-3 3 M18 14l3 3-3 3",
    "copy": "M8 8h12v12H8z M16 8V4H4v12h4",
    "link": "M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1 M14 10a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1-1",
    "person": "M12 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8z M4 21a8 8 0 0 1 16 0",
    "heart": "M12 20S3 14.5 3 8.5A4.5 4.5 0 0 1 12 7a4.5 4.5 0 0 1 9 1.5C21 14.5 12 20 12 20z",
    "comment": "M4 4h16v12H10l-5 4v-4H4z",
    "bookmark": "M6 3h12v18l-6-5-6 5z",
    "share": "M4 19c0-7 4-10 10-10V5l7 7-7 7v-4c-5 0-8 1-10 4z",
    "send": "M3 11 21 3l-7 18-3-7z M11 14l10-11",
    "more": "M5 12h.5 M12 12h.5 M19 12h.5",
    "like": "M7 11v9H3v-9z M7 11l5-8a2 2 0 0 1 2 2v4h6l-2 11H7",
    "dislike": "M7 13V4H3v9z M7 13l5 8a2 2 0 0 0 2-2v-4h6L18 4H7",
    "eye": "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z",
    "music": "M9 18V5l11-2v13 M9 18a3 3 0 1 1-3-3 3 3 0 0 1 3 3z M20 16a3 3 0 1 1-3-3 3 3 0 0 1 3 3z",
    "error": "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z M9 9l6 6 M15 9l-6 6",
    "warning": "M12 4 2 20h20z M12 10v5 M12 17.5v.5",
    "info": "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z M12 11v6 M12 7v.5",
    "play": "M7 4.5v15l12-7.5z",
    "pause": "M7 5h4v14H7z M14 5h4v14h-4z",
    "stop": "M6 6h12v12H6z",
    "previous": "M5 5h3v14H5z M20 5v14L9 12z",
    "next": "M16 5h3v14h-3z M4 5v14l11-7z",
}
FILLED = {"play", "pause", "stop", "previous", "next"}


def _svg(name, tint):
    paint = (
        f'fill="{tint}"' if name in FILLED else
        f'fill="none" stroke="{tint}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"'
    )
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
            f'<path {paint} d="{ICONS[name]}"/></svg>').encode()


def draw_icon(painter, name, rect, tint=TEXT_2):
    QSvgRenderer(QByteArray(_svg(name, tint))).render(painter, QRectF(rect))


def pixmap(name, tint=TEXT_2, size=20):
    pix = QPixmap(size * 3, size * 3)  # Sharp up to 300 % display scaling.
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    draw_icon(painter, name, QRectF(0, 0, size * 3, size * 3), tint)
    painter.end()
    pix.setDevicePixelRatio(3)
    return pix


def icon(name, tint=TEXT_2, checked=None):
    result = QIcon(pixmap(name, tint))
    result.addPixmap(pixmap(name, DISABLED), QIcon.Mode.Disabled)
    if checked:
        result.addPixmap(pixmap(name, checked), QIcon.Mode.Normal, QIcon.State.On)
    return result


def set_icon(button, name, tint=TEXT_2, size=18):
    button.setIcon(icon(name, tint))
    button.setIconSize(QSize(size, size))
    return button


def icon_only(button, name, label, tint=TEXT_2, size=18):
    """An icon button. The label is what a screen reader announces."""
    button.setText("")
    button.setProperty("iconOnly", True)
    button.setAccessibleName(label)
    if not button.toolTip():
        button.setToolTip(label)
    return set_icon(button, name, tint, size)


def tag(tone_name):
    """A small filled label, such as a state badge."""
    fill = {OK: OK_BG, WARN: WARN_BG, BAD: BAD_BG}.get(tone_name, BUTTON)
    return f"background-color: {fill}; color: {tone_name}; border-radius: {RADIUS}px; padding: 4px 8px; font-size: {SMALL}px;"


def fold(button, opened, more, less="收合"):
    """Label and arrow of a button that shows or hides the part below it."""
    button.setText(less if opened else more)
    button.setLayoutDirection(Qt.LayoutDirection.RightToLeft)  # Arrow after the text.
    set_icon(button, "chevron-up" if opened else "chevron-down")
    button.setIconSize(QSize(22, 14))  # The extra width keeps the arrow off the text.
    return button


def attach_menu(button, menu):
    button.setProperty("hasMenu", True)
    button.setMenu(menu)


def _icon_file(name, tint):
    """Style sheets can only load an image from a file."""
    path = os.path.join(tempfile.gettempdir(), f"dreamer_studio_{name}_{tint[1:]}.svg")
    data = _svg(name, tint)
    try:
        if not os.path.exists(path) or os.path.getsize(path) != len(data):
            with open(path, "wb") as f:
                f.write(data)
    except OSError:
        return ""
    return path.replace("\\", "/")


# ---- the application style sheet --------------------------------------------
APP_QSS = Template("""
QWidget {
    background-color: transparent; color: $TEXT;
    font-family: "$FAMILY", "$NUMBERS", sans-serif; font-size: ${BASE}px;
}
QMainWindow, #RootShell, #StagePane, #TimelineDock { background-color: $BG; border: none; }
QDialog, QMessageBox, QInputDialog { background-color: $PANEL; }
QToolTip { background-color: $RAISED; color: $TEXT; border: 1px solid $LINE; padding: 4px; font-size: ${SMALL}px; }

/* panels */
#TitleBar, #InspectorPane, #LeftPane, #MediaShelf { background-color: $PANEL; border: none; }
#StudioCard, #StudioCardAlt { background-color: $RAISED; border: none; border-radius: ${PANEL_RADIUS}px; }
#ShortCard { background-color: $BUTTON; border: none; border-radius: ${RADIUS}px; }
#Notice { background-color: $BUTTON; color: $TEXT; border-radius: ${RADIUS}px; padding: 8px 12px; font-size: ${SMALL}px; }
#ElementRow { background-color: $RAISED; border-radius: ${RADIUS}px; }
#UnmatchedBar { background-color: $BAD_BG; border-radius: ${RADIUS}px; }
#SupplementedBar { background-color: $BUTTON; border-radius: ${RADIUS}px; }
QSplitter::handle { background-color: $DEEP; width: 4px; height: 4px; }
QSplitter::handle:hover { background-color: $LINE; }

/* text */
#BrandTitle { font-size: ${BASE}px; font-weight: 700; }
#CardTitle { font-size: ${BASE}px; font-weight: 700; }
#CardSub, #MutedHint, #VersionBadge { color: $HINT; font-size: ${SMALL}px; }
#FieldLabel { color: $TEXT_2; font-size: ${SMALL}px; }
#ResolutionPill, #DualBadge {
    background-color: $RAISED; color: $TEXT_2; border-radius: ${RADIUS}px; font-size: ${SMALL}px; padding: 4px 8px;
}
QLabel[heading="true"], #ToolTitle { font-size: ${LARGE}px; font-weight: 700; }
#ToolSection { color: $HINT; font-size: ${SMALL}px; }

/* buttons */
QPushButton {
    background-color: $BUTTON; color: $TEXT; border: 1px solid $BUTTON; border-radius: ${RADIUS}px;
    padding: 0px 12px; min-height: ${INNER_H}px;
}
QPushButton:hover { background-color: $HOVER; border-color: $HOVER; }
QPushButton:pressed { background-color: $RAISED; }
QPushButton:focus { border-color: $ACCENT; }
QPushButton:checked { background-color: $SELECTED; color: $ON_SELECTED; border-color: $SELECTED; }
QPushButton:disabled { background-color: $RAISED; color: $DISABLED; border-color: $RAISED; }
QPushButton::menu-indicator { image: url($CHEVRON); width: 12px; height: 12px; right: 8px; subcontrol-position: right center; }
QPushButton[hasMenu="true"] { padding-right: 26px; }
QPushButton[iconOnly="true"] { padding: 0px; }
QPushButton[iconOnly="true"]::menu-indicator { image: none; width: 0px; }
QPushButton[compact="true"] { padding: 0px 4px; font-size: ${SMALL}px; }
QPushButton[variant="primary"] { background-color: $ACCENT; color: $ON_ACCENT; border-color: $ACCENT; font-weight: 700; }
QPushButton[variant="primary"]:hover { background-color: $ACCENT_HOVER; border-color: $ACCENT_HOVER; }
QPushButton[variant="primary"]:focus { border-color: $WHITE; }
QPushButton[variant="primary"]:disabled { background-color: $BUTTON; color: $DISABLED; border-color: $BUTTON; }
QPushButton[variant="strong"] { background-color: $HOVER; border-color: $LINE; font-weight: 700; }
QPushButton[variant="strong"]:hover { background-color: $LINE; }
QPushButton[variant="strong"]:disabled { background-color: $RAISED; color: $DISABLED; border-color: $BUTTON; }
QPushButton[variant="danger"] { color: $BAD; }
QPushButton[variant="danger"]:hover { background-color: $BAD_BG; border-color: $BAD_LINE; }
QPushButton[variant="danger"]:disabled { color: $DISABLED; }
QPushButton[variant="ghost"], QPushButton[variant="winCtrl"], QPushButton[variant="winClose"] {
    background-color: transparent; border-color: transparent; color: $TEXT_2;
}
QPushButton[variant="ghost"]:hover, QPushButton[variant="winCtrl"]:hover { background-color: $BUTTON; color: $TEXT; }
QPushButton[variant="ghost"]:focus { border-color: $ACCENT; }
QPushButton[variant="ghost"]:disabled { color: $DISABLED; }
QPushButton[variant="winCtrl"], QPushButton[variant="winClose"] { border-radius: 0px; }
QPushButton[variant="winClose"]:hover { background-color: $BAD_LINE; }
QPushButton[variant="playBtn"] {
    background-color: $TEXT; border-color: $TEXT; border-radius: 18px; padding: 0px;
}
QPushButton[variant="playBtn"]:hover { background-color: $WHITE; border-color: $WHITE; }
QPushButton[variant="playBtn"]:focus { border-color: $ACCENT; }

/* the wide / vertical preview switch */
#ModeSegment { background-color: $DEEP; border-radius: ${PANEL_RADIUS}px; }
QPushButton[segBtn="true"] { background-color: transparent; border-color: transparent; color: $TEXT_2; }
QPushButton[segBtn="true"]:hover { color: $TEXT; }
QPushButton[segBtn="true"][active="main"], QPushButton[segBtn="true"][active="short"] {
    background-color: $HOVER; color: $TEXT;
}

QToolButton { background: transparent; color: $TEXT_2; border: none; border-radius: ${RADIUS}px; font-size: ${SMALL}px; }
QToolButton:hover { background-color: $BUTTON; }
QToolButton:checked { background-color: $SELECTED; color: $ON_SELECTED; }
QToolButton:focus { border: 1px solid $ACCENT; }
#NavTab { border-radius: 0px; border-bottom: 2px solid $PANEL; padding: 4px 0px; }
#NavTab:hover { background-color: $RAISED; }
#NavTab:checked { background: transparent; color: $TEXT; border-bottom: 2px solid $ACCENT; }
#NavTab:focus { border: 1px solid $ACCENT; }
QPushButton[pageTab="true"] { background: transparent; border-color: transparent; color: $TEXT_2; padding: 0px 8px; }
QPushButton[pageTab="true"]:hover { background-color: $BUTTON; }
QPushButton[pageTab="true"]:checked { background-color: $SELECTED; color: $ON_SELECTED; }
QPushButton[pageTab="true"]:focus { border-color: $ACCENT; }
QPushButton[rowName="true"] { text-align: left; color: $TEXT; }
#TimeField { background: transparent; border-color: transparent; font-weight: 700; font-family: "$NUMBERS"; padding: 0px 4px; }
#TimeField:hover { border-color: $LINE; }
#TimeField:focus { background-color: $DEEP; border-color: $ACCENT; }

QCheckBox { color: $TEXT_2; spacing: 8px; }
QCheckBox::indicator, QAbstractItemView::indicator { width: 16px; height: 16px; border-radius: 4px; border: 1px solid $LINE; background-color: $DEEP; }
QCheckBox::indicator:hover, QCheckBox::indicator:focus { border-color: $ACCENT; }
QCheckBox::indicator:checked, QAbstractItemView::indicator:checked { background-color: $ACCENT; border-color: $ACCENT; image: url($CHECK); }

/* fields */
QLineEdit, QComboBox, QAbstractSpinBox {
    background-color: $DEEP; color: $TEXT; border: 1px solid $LINE; border-radius: ${RADIUS}px;
    padding: 0px 8px; min-height: ${INNER_H}px;
    selection-background-color: $SELECTED; selection-color: $ON_SELECTED;
}
QAbstractSpinBox { min-height: ${SPIN_H}px; }
QAbstractSpinBox QLineEdit, QComboBox QLineEdit { border: none; background: transparent; padding: 0px; min-height: 0px; }
QLineEdit:focus, QComboBox:focus, QComboBox:on, QAbstractSpinBox:focus { border-color: $ACCENT; }
QLineEdit[dropHover="true"] { border-color: $ACCENT; background-color: $SELECTED; }
QLineEdit[invalid="true"] { border-color: $BAD; }
QLineEdit:disabled, QComboBox:disabled, QAbstractSpinBox:disabled { color: $DISABLED; border-color: $BUTTON; }
QLineEdit[numbers="true"] { font-family: "$NUMBERS"; }
QComboBox { padding-right: 24px; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: top right; width: 24px; border: none; }
QComboBox::down-arrow { image: url($CHEVRON); width: 14px; height: 14px; margin-right: 6px; }
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {
    subcontrol-origin: border; width: 20px; border: none; background: transparent; margin: 2px;
}
QAbstractSpinBox::up-button { subcontrol-position: top right; }
QAbstractSpinBox::down-button { subcontrol-position: bottom right; }
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover { background-color: $BUTTON; border-radius: 4px; }
QAbstractSpinBox::up-arrow { image: url($CHEVRON_UP); width: 12px; height: 12px; }
QAbstractSpinBox::down-arrow { image: url($CHEVRON); width: 12px; height: 12px; }
QPlainTextEdit, QTextEdit {
    background-color: $DEEP; color: $TEXT; border: 1px solid $LINE; border-radius: ${RADIUS}px; padding: 4px;
    selection-background-color: $SELECTED; selection-color: $ON_SELECTED;
}
QPlainTextEdit:focus, QTextEdit:focus { border-color: $ACCENT; }

/* lists and menus */
QListView, QTreeView, QTableView {
    background-color: $DEEP; border: none; border-radius: ${RADIUS}px; padding: 4px; outline: 0;
    alternate-background-color: $BG;
}
QListView::item, QTreeView::item { padding: 6px; border-radius: 6px; }
QListView::item:hover, QTreeView::item:hover { background-color: $BUTTON; }
QListView::item:selected, QTreeView::item:selected, QTableView::item:selected { background-color: $SELECTED; color: $ON_SELECTED; }
#MediaShelf QListView { background-color: transparent; padding: 0px; }
QHeaderView::section { background-color: $RAISED; color: $TEXT_2; padding: 6px; border: none; }
QComboBox QAbstractItemView, QMenu {
    background-color: $RAISED; color: $TEXT; border: 1px solid $LINE; border-radius: ${RADIUS}px; padding: 4px; outline: 0;
}
QComboBox QAbstractItemView { selection-background-color: $SELECTED; selection-color: $ON_SELECTED; }
QMenu::item { padding: 8px 16px; border-radius: 6px; }
QMenu::item:selected { background-color: $HOVER; }
QMenu::item:disabled { color: $DISABLED; }
QMenu::separator { height: 1px; background-color: $LINE; margin: 4px 8px; }

/* sliders, progress and scroll bars */
QSlider::groove:horizontal { height: 4px; background-color: $LINE; border-radius: 2px; }
QSlider::sub-page:horizontal { background-color: $ACCENT; border-radius: 2px; }
QSlider::sub-page:horizontal:disabled { background-color: $LINE; }
QSlider::handle:horizontal { background-color: $ACCENT; width: 14px; height: 14px; margin: -5px 0px; border-radius: 7px; }
QSlider::handle:horizontal:hover, QSlider::handle:horizontal:focus { background-color: $ACCENT_HOVER; }
QSlider::handle:horizontal:disabled { background-color: $DISABLED; }
QProgressBar { background-color: $BUTTON; border: none; border-radius: 3px; text-align: center; font-size: ${SMALL}px; }
QProgressBar::chunk { background-color: $ACCENT; border-radius: 3px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle { background-color: $LINE; border-radius: 3px; }
QScrollBar::handle:vertical { min-height: 24px; }
QScrollBar::handle:horizontal { min-width: 24px; }
QScrollBar::handle:hover { background-color: $DISABLED; }
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { background: none; width: 0px; height: 0px; }

/* tool windows */
#StudioTool, #ToolBody, #ToolCanvas { background-color: $PANEL; border: none; }
#ToolHeader { background-color: $PANEL; border: none; border-bottom: 1px solid $BUTTON; }
QTabWidget::pane { border: none; }
QTabBar::tab { background: transparent; color: $TEXT_2; padding: 8px 12px; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { color: $TEXT; border-bottom-color: $ACCENT; }
""").substitute(
    {k: v for k, v in globals().items() if k.isupper() and isinstance(v, (str, int))},
    INNER_H=CONTROL_H - 2,
    SPIN_H=CONTROL_H - 5,  # Qt adds a frame of its own around spin boxes.
    CHEVRON=_icon_file("chevron-down", TEXT_2),
    CHEVRON_UP=_icon_file("chevron-up", TEXT_2),
    CHECK=_icon_file("check", ON_ACCENT),
)
