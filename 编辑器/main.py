import sys
import copy
import json
import math
from bisect import bisect_right, insort_right
from collections import Counter
from itertools import zip_longest
from pathlib import Path

from PySide6.QtCore import (
    Qt, QTimer, QRectF, QPointF, QPoint, Signal, QEvent,
    QStandardPaths, QSettings, QProcess, QTemporaryDir
)
from PySide6.QtGui import (
    QPixmap, QColor, QPainter, QPen, QBrush, QKeySequence, QShortcut, QFont,
    QPolygonF, QFontMetrics, QLinearGradient, QRegion
)
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QScrollBar,
    QLabel, QPushButton, QSpinBox, QComboBox, QSlider,
    QFrame, QToolButton, QSizePolicy, QMessageBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFormLayout, QToolTip, QScrollArea, QButtonGroup,
    QAbstractSpinBox, QLineEdit, QTextEdit, QPlainTextEdit, QFileDialog, QMenu,
    QRadioButton
)
from editor_audio import EditorAudio
from preview_dialog import PreviewDialog, timestamp
import library
import chart_export
import easing
from sky_templates import TemplateDialog
from event_dialog import EventDialog, draw_curve, draw_custom_curve


MAX_BPM = 1000
PREVIEW_BUTTON_TEXT = "▶ 从当前位置开始预览谱面"
MIN_ZOOM = 20
MAX_ZOOM = 2000
WHEEL_ZOOM_FACTOR = 1.2
# 音符与事件的命中框共用的最小高度。时间范围筛选也要留出这段像素。
MIN_ITEM_HEIGHT = 5.0
# 黄键厚度相对于绿色短键的比例，以及最小像素厚度
YELLOW_THICKNESS_RATIO = 0.45
YELLOW_MIN_HEIGHT = 3.0
# 长键头尾可拖拽区域的像素半径
LONG_NOTE_RESIZE_GRAB = 8.0
# 绿线右端白色拖动三角形的尺寸（像素）
HANDLE_WIDTH = 12.0
HANDLE_HALF_HEIGHT = 7.0
# 绿线默认距画面底部的距离（像素）
DEFAULT_LINE_OFFSET = 40.0
# 相邻轨道面板之间的间隔（也留作常规轨道外侧的节拍量表）
TRACK_GAP = 52
# 常规轨道左侧预留给“秒数”外侧量表的工作区宽度
NORMAL_RULER_LEFT_GAP = 56
# 轨道布局：常规轨道、天键轨道与事件轨道可以自由换位、改宽、折叠
TRACK_TITLES = {
    "notes": "常规轨道", "sky": "天键轨道", "events": "事件轨道"
}
COLLAPSED_TRACK_WIDTH = 40      # 折叠后仅剩的窄条宽度
MIN_NOTES_WIDTH = 180           # 常规轨道最小宽度
MIN_SKY_WIDTH = 180             # 天键轨道最小宽度
MIN_EVENT_WIDTH = 120           # 事件轨道最小宽度
MIN_LANE_WIDTH = 36             # 事件栏（速度 / 旋转）最小宽度
MIN_TRACK_HEIGHT = 220          # 轨道面板最小高度
CORNER_GRIP_SIZE = 16.0         # 右下角缩放手柄的边长
LANE_RESIZE_GRAB = 4.0          # 事件栏分界线的抓取半径（像素）
DEFAULT_ZOOM = 100              # 100% 缩放 = 100 像素/秒
# 事件轨道：左为速度（游戏内音符流速，不影响编辑器滚动），右为旋转
EVENT_LANES = (("speed", "速度"), ("rotate", "旋转"))
# 各事件栏的数值范围（横轴最左 ～ 最右），以及新谱面的默认值
EVENT_RANGES = easing.EVENT_RANGES
EVENT_DEFAULTS = {"speed": 5.0, "rotate": 0.0}
# 天键：kind 只有深蓝键（sky_blue）和白键（sky_white）两种，都是单点键。
# 高度范围 0～8；不透明度从 25% 线性升至 100%，高度 8 时完全不透明。
NORMAL_NOTE_MODES = ("short", "long", "yellow")
SKY_NOTE_MODES = ("sky_blue", "sky_white")
SKY_BLUE_COLOR = QColor("#1D4ED8")
SKY_WHITE_COLOR = QColor("#F5F8FF")
SKY_DEFAULT_HEIGHT = 3.0
SKY_MAX_HEIGHT = 8.0
SKY_MIN_HEIGHT = 0.0
SKY_MIN_OPACITY = 0.25
SKY_WHEEL_STEP = 0.2
SKY_DIALOG_STEP = 0.1
SKY_HEIGHT_DECIMALS = 6
SKY_LINE_WIDTH = 1.25
SKY_LINK_PREVIEW_COLOR = QColor("#FFE08A")
SKY_LINK_REMOVE_COLOR = QColor("#FF6B7A")
# 左上角音符类型单选按钮的顺序与文字。
NOTE_TYPE_CHOICES = (
    ("short", "短键"), ("long", "长键"), ("yellow", "黄键"),
    ("sky_blue", "深蓝键"), ("sky_white", "白键"),
)
# 旋转平移：每转过 π/2 弧度，常规轨道内容就平移一个框架宽度。
ROTATION_RADIANS_PER_FRAME = math.pi / 2.0
# 单文件版只使用 PyInstaller 解包出的资源和预览程序。源码版直接运行游戏工程。
def _resource_dir():
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def _app_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _is_preview_project(folder):
    return all((folder / name).is_file()
               for name in ("project.godot", "game_app.tscn", "main.tscn"))


def _godot_project_dir(saved_path=""):
    # 源码版支持当前工作区和拆分前的目录结构。
    # 优先使用同一工作区的游戏，避免搬家后仍在预览旧副本。
    app = _app_dir()
    for base in (app.parent / "游戏", app / "游戏", app, app.parent, _resource_dir()):
        project = base / "godot_tunnel_player"
        if _is_preview_project(project):
            return project
    if saved_path and _is_preview_project(Path(saved_path)):
        return Path(saved_path)
    return None


# 打击音效（放在本脚本旁边，或随 exe 打包）
HIT_SOUND_FILE = _resource_dir() / "hit.wav"
# 音乐偏移：正值让节拍线后移（更晚），负值让节拍线提早。
MUSIC_OFFSET_LIMIT_MS = 10000
# 撤回/取消撤回最多保留的编辑步数。
UNDO_LIMIT = 100
# 每累计编辑多少个音符自动保存一次到“我的谱面库”
AUTO_SAVE_NOTE_EDIT_COUNT = 50
# 音量设置保存在系统用户配置中（跨项目、跨重启保留）。
SETTINGS_ORGANIZATION = "RhythmEditor"
SETTINGS_APPLICATION = "Trackless"
COLOR_SCHEME_SETTING = "ui/color_scheme"
COLOR_SCHEME_OPTIONS = (
    ("default", "默认"),
    ("kawaii_pink", "卡哇伊粉"),
    ("eye_green", "护眼绿"),
)

THEME_PALETTES = {
    "default": {
        "window": "#1B2331", "text": "#E7EDF6", "label": "#D7DFEA",
        "button_text": "#F3F6FA", "field_text": "#F3F6FA",
        "muted": "#AAB7CB", "surface": "#202A3A",
        "surface_alt": "#222D3F", "button": "#35445D",
        "button_hover": "#435675", "border": "#4A5A73",
        "border_soft": "#354158", "canvas": "#171D2A",
        "canvas_outer": "#1B2331", "canvas_collapsed": "#151B27",
        "canvas_header": "#222B3B", "grid": "#344156",
        "beat": "#53647D", "fence": "#64748B",
        "canvas_text": "#AAB7CB", "canvas_label": "#D8E0EC",
        "canvas_border": "#9AA8BC", "toggle_border": "#4A5A73",
        "toggle_fill": "#2B3749", "toggle_icon": "#C9D6EA",
        "accent": "#579BEB", "accent_soft": "#78A6E8",
        "accent_text": "#101827", "selection": "#35445D",
        "note_hover": "#3B4B65", "note_selected_border": "#BFD9FF",
        "accent_label": "#9FC2F5", "hint_muted": "#93A3BA",
        "hint_accent": "#F5D98B",
        "accordion": "#283244", "accordion_checked": "#35445D",
        "accordion_border": "#3A465B", "accordion_hover": "#283244",
        "scroll_hover": "#5D7190",
        "slider_track": "#43516A", "slider_handle": "#78A6E8",
        "scroll_handle": "#4A5A73",
    },
    "kawaii_pink": {
        "window": "#FFF0F4", "text": "#5C3A48", "label": "#684654",
        "button_text": "#5B3042", "field_text": "#63404D",
        "muted": "#936D7D", "surface": "#FBE1E9",
        "surface_alt": "#FFF7FA", "button": "#F1B1C6",
        "button_hover": "#E89BB5", "border": "#D99AAF",
        "border_soft": "#F0C7D4", "canvas": "#E9CDD7",
        "canvas_outer": "#FFF0F4", "canvas_collapsed": "#E2C1CD",
        "canvas_header": "#F3D8E1", "grid": "#DDBBC7",
        "beat": "#D09DB0", "fence": "#BA8399",
        "canvas_text": "#805263", "canvas_label": "#684654",
        "canvas_border": "#BA889B", "toggle_border": "#D393A9",
        "toggle_fill": "#F5DEE6", "toggle_icon": "#805263",
        "accent": "#E985A5", "accent_soft": "#D86F91",
        "accent_text": "#4B2635", "selection": "#F2C5D3",
        "note_hover": "#EAA7BC", "note_selected_border": "#BF6B89",
        "accent_label": "#A75270", "hint_muted": "#936D7D",
        "hint_accent": "#A75270",
        "accordion": "#FCEAF0", "accordion_checked": "#F4CEDA",
        "accordion_border": "#E5B3C3", "accordion_hover": "#F8DAE4",
        "scroll_hover": "#CD8FA3",
        "slider_track": "#E5C0CC", "slider_handle": "#D86F91",
        "scroll_handle": "#D393A9",
    },
    "eye_green": {
        "window": "#222D28", "text": "#E6EEE7", "label": "#D5E1D7",
        "button_text": "#F1F6F1", "field_text": "#F1F6F1",
        "muted": "#B5C7B9", "surface": "#2D3A33",
        "surface_alt": "#27352D", "button": "#3F5A49",
        "button_hover": "#52735E", "border": "#587061",
        "border_soft": "#3C5143", "canvas": "#1A2620",
        "canvas_outer": "#222D28", "canvas_collapsed": "#17211C",
        "canvas_header": "#2D3D33", "grid": "#34483B",
        "beat": "#46624F", "fence": "#607C68",
        "canvas_text": "#B5C7B9", "canvas_label": "#D5E1D7",
        "canvas_border": "#78917D", "toggle_border": "#587061",
        "toggle_fill": "#354A3C", "toggle_icon": "#DCE8DE",
        "accent": "#A7C8A7", "accent_soft": "#93B89B",
        "accent_text": "#24352A", "selection": "#486450",
        "note_hover": "#49634F", "note_selected_border": "#D4E6D6",
        "accent_label": "#B8D5BC", "hint_muted": "#B5C7B9",
        "hint_accent": "#B6D4AE",
        "accordion": "#27352D", "accordion_checked": "#3F5A49",
        "accordion_border": "#587061", "accordion_hover": "#3D5947",
        "scroll_hover": "#77917D",
        "slider_track": "#435B49", "slider_handle": "#A2C3A5",
        "scroll_handle": "#587061",
    },
}


def normalize_color_scheme(name):
    key = str(name or "default")
    return key if key in THEME_PALETTES else "default"


def theme_colors(name):
    return dict(THEME_PALETTES[normalize_color_scheme(name)])


def app_style_for_theme(name):
    colors = theme_colors(name)
    return f"""
    QMainWindow, QWidget {{
        background: {colors['window']};
        color: {colors['text']};
    }}
    QLabel {{ color: {colors['label']}; }}
    QFrame#sidebarFrame {{
        background: {colors['surface']};
        border: 1px solid {colors['border_soft']};
        border-radius: 8px;
    }}
    QScrollArea#sidebarScroll {{ background: transparent; border: none; }}
    QWidget#sidebarScrollViewport, QWidget#sidebarScrollContent {{
        background: transparent;
    }}
    QFrame#topControlBar {{
        background: {colors['surface']};
        border: none;
        border-bottom: 1px solid {colors['border_soft']};
    }}
    QLabel#timeLabel {{
        color: {colors['text']};
        font-family: Consolas;
        font-size: 15px;
        font-weight: bold;
        padding: 0 6px;
    }}
    QPushButton {{
        background: {colors['button']};
        color: {colors['button_text']};
        border: 1px solid {colors['border']};
        border-radius: 5px;
        padding: 7px;
    }}
    QPushButton:hover {{ background: {colors['button_hover']}; }}
    QPushButton#noteTypeButton {{
        background: {colors['surface_alt']};
        color: {colors['label']};
        border: 1px solid {colors['border']};
        border-radius: 13px;
        padding: 5px 10px;
    }}
    QPushButton#noteTypeButton:hover {{ background: {colors['note_hover']}; }}
    QPushButton#noteTypeButton:checked {{
        background: {colors['accent']};
        color: {colors['accent_text']};
        border: 1px solid {colors['note_selected_border']};
        font-weight: bold;
    }}
    QSpinBox, QDoubleSpinBox, QTimeEdit, QComboBox, QLineEdit {{
        background: {colors['surface_alt']};
        color: {colors['field_text']};
        border: 1px solid {colors['border']};
        border-radius: 4px;
        padding: 5px;
    }}
    QToolButton#accordionButton {{
        background: {colors['accordion']};
        color: {colors['text']};
        border: 1px solid {colors['accordion_border']};
        border-radius: 5px;
        padding: 9px;
        text-align: left;
        font-weight: bold;
    }}
    QToolButton#accordionButton:hover {{
        background: {colors['accordion_hover']};
    }}
    QToolButton#accordionButton:checked {{
        background: {colors['accordion_checked']};
    }}
    QSlider::groove:horizontal {{
        height: 5px;
        background: {colors['slider_track']};
        border-radius: 2px;
    }}
    QSlider::handle:horizontal {{
        background: {colors['slider_handle']};
        width: 13px;
        margin: -5px 0;
        border-radius: 6px;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 10px;
        margin: 0;
    }}
    QScrollBar::handle:vertical {{
        background: {colors['scroll_handle']};
        min-height: 28px;
        border-radius: 4px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {colors['scroll_hover']};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0;
    }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
    }}
    """


APP_STYLE = app_style_for_theme("default")


def sky_height_alpha(height):
    """天键高度对应的不透明度：0 → 25%，8 → 100%，中间线性变化。"""
    height = max(SKY_MIN_HEIGHT, min(SKY_MAX_HEIGHT, float(height)))
    return SKY_MIN_OPACITY + (1.0 - SKY_MIN_OPACITY) * height / SKY_MAX_HEIGHT


def format_sky_height(height):
    """天键高度的紧凑显示：去掉小数末尾无意义的 0。"""
    text = f"{max(SKY_MIN_HEIGHT, min(SKY_MAX_HEIGHT, float(height))):.{SKY_HEIGHT_DECIMALS}f}"
    text = text.rstrip("0").rstrip(".")
    return text or "0"


def normal_track_pan_dx(angle_degrees, frame_width):
    """旋转角驱动的常规轨道内容水平位移（屏幕像素，负数向左）。

    角度按 360° 为周期循环，等价角取 (-180°, 180°]；正角（顺时针）
    向左，负角（逆时针）向右。平移距离 = 弧度 ÷ (π/2) × 框宽。
    """
    angle = math.fmod(float(angle_degrees), 360.0)
    if angle > 180.0:
        angle -= 360.0
    elif angle < -180.0:
        angle += 360.0
    distance = (
        math.radians(angle) / ROTATION_RADIANS_PER_FRAME
        * float(frame_width)
    )
    return -distance


class SkyHeightSpinBox(QDoubleSpinBox):
    """天键高度输入框：方向键每次 0.1，也允许直接填写更多小数。"""

    def textFromValue(self, value):
        return format_sky_height(value)


# ============================================================
# 音符数据
# x_norm：音符中心相对于谱面宽度的归一化坐标（0.0～1.0）
# start：音符开始时间（秒）
# duration：音符持续时间（秒）
# kind：short（绿）/ long（蓝）/ yellow（黄）
# 天键单独保存在 sky_notes 中：kind 为 sky_blue / sky_white，
# 另有 height（0～8）、uid（稳定的项目内编号）。
# ============================================================

def is_delete_key(event):
    return (event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace)
            and event.modifiers() in (Qt.KeyboardModifier.NoModifier,
                                      Qt.KeyboardModifier.KeypadModifier))


class ChartCanvas(QWidget):
    templateHint = Signal(str)
    # 参数：缩放倍率
    zoomRequested = Signal(float)
    # 拖动三角形时发出新的绿线时间
    playPositionDragged = Signal(float)
    # 当前时间或缩放改变，需要同步滚动条
    viewChanged = Signal()
    # 点击不同轨道时自动切换键型，通知侧栏同步下拉框
    noteModeChanged = Signal(str)
    # 撤回/重做栈发生变化时通知主窗口更新按钮可用状态
    historyChanged = Signal()
    # 一次编辑提交后发出：本次实际新增/删除/修改了多少个音符（常规键+天键）
    editCommitted = Signal(int)
    # 批量高度顺序模式的提示文字；空字符串表示退出模式。
    skyHeightOrderChanged = Signal(str)

    def __init__(self):
        super().__init__()

        self.bpm = 120
        self.subdivision = 4
        self.duration = 30.0
        self.pixels_per_second = 100
        self.fence_count = 8
        # 节拍线/吸附网格相对音乐的后移量（毫秒）；负数表示提早。
        self.music_offset_ms = 0

        self.notes = []
        self.selected_notes = set()
        self.note_mode = "short"
        self.last_normal_mode = "short"
        self.last_sky_mode = "sky_blue"

        # 天键与常规音符完全分开；sky_links 保存手动连线（两端 uid），
        # sky_blocked_links 保存编辑者删除过的线对，避免被自动补线重新加回。
        self.sky_notes = []
        self.pending_template = None
        self.selected_sky_notes = set()
        self.sky_links = set()
        self.sky_blocked_links = set()
        # 自动连线一经建立就固定保存，只会在端点被删除或手动删线时移除。
        self.sky_auto_edges = set()
        self._sky_draw_pairs = None
        self._next_sky_uid = 1
        self.sky_link_drag = None
        self.sky_wheel_target_uid = None
        self.sky_fresh_uid = None
        self.sky_height_wheel_remainder = 0
        self._sky_hover_index = None
        self.note_paint_stroke = None
        self.sky_height_order = None

        self.play_position = 0.0
        # 绿线在屏幕上的位置固定，谱面相对它移动。
        self.line_offset = DEFAULT_LINE_OFFSET
        # 轨道是编辑区内的自由面板：各自存 (x, y, 宽, 高)。
        # 初始默认排布与宽度；实际位置在 _apply_default_geometry 中计算。
        self.default_track_w = 400
        self.default_sky_w = 400
        self.default_event_w = 160
        self.track_rects = {}
        self._geometry_ready = False
        self._layout_customized = False
        # 叠放顺序（后面的画在上面）；默认从左到右：常规、天键、事件。
        self.track_order = ["notes", "sky", "events"]
        self.collapsed = {"notes": False, "sky": False, "events": False}
        self.event_lane_ratio = 0.5  # 第一栏（速度）占事件轨道宽度的比例
        self.min_notes_w = MIN_NOTES_WIDTH
        self.min_sky_w = MIN_SKY_WIDTH
        self.min_event_w = MIN_EVENT_WIDTH
        self.min_track_h = MIN_TRACK_HEIGHT
        self.events = []
        self.selected_events = set()
        self.resize_state = None  # (事件序号, "start" 或 "end")
        self.is_dragging_playhead = False
        self.is_creating_long = False
        self.long_start_time = 0.0
        self.long_x_norm = 0.5
        self.preview_end_time = 0.0

        self.selection_start = None
        self.selection_rect = None

        self.ruler_height = 44
        self.note_width_ratio = 1.0 / 10.0
        self.event_color = QColor("#808080")
        self.background_color = QColor("#171D2A")
        self.grid_color = QColor("#344156")
        self.fence_color = QColor("#64748B")
        self.short_color = QColor("#52C99B")
        self.long_color = QColor("#579BEB")
        self.yellow_color = QColor("#FFD43B")
        # 选中色使用粉色，避免与黄键混淆。
        self.selected_color = QColor("#FF6FAE")
        self.judgment_color = QColor("#146B3A")
        self.judgment_line_width = 5.0
        self.set_color_scheme("default")

        self.wheel_zoom_remainder = 0

        # 音符拖动状态
        self.drag_anchor = None  # ("note" / "sky" / "event", 序号)
        self.drag_press_pos = None
        self.drag_originals = {}
        self.drag_sky_originals = {}
        self.drag_event_originals = {}
        self.drag_last_shift = 0.0
        self.is_dragging_notes = False
        self.drag_keep_selection_on_click = False
        self.note_resize_state = None
        # 轨道布局手势状态
        self.header_press = None        # {"key", "start", "active", "start_rect"}
        self.header_drag_pos = None
        self.corner_resize = None       # {"key", "start", "start_rect"}
        self.lane_resize = None         # {"start_x", "start_lane_w"}
        self.drag_key = "notes"         # 当前拖动中的项属于哪条轨道的时间轴
        self.selection_key = None       # 右键框选起点所属的轨道

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumWidth(320)
        self.setMinimumHeight(240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)
        self.add_default_events()
        self._build_subdivision_control()
        self._apply_default_geometry()
        self.undo_stack = []
        self.redo_stack = []
        self._history_state = self.history_snapshot()

    def set_color_scheme(self, name):
        self.theme_name = normalize_color_scheme(name)
        colors = theme_colors(self.theme_name)
        self.background_color = QColor(colors["canvas"])
        self.canvas_outer_color = QColor(colors["canvas_outer"])
        self.canvas_collapsed_color = QColor(colors["canvas_collapsed"])
        self.canvas_header_color = QColor(colors["canvas_header"])
        self.grid_color = QColor(colors["grid"])
        self.beat_color = QColor(colors["beat"])
        self.fence_color = QColor(colors["fence"])
        self.canvas_text_color = QColor(colors["canvas_text"])
        self.canvas_label_color = QColor(colors["canvas_label"])
        self.canvas_border_color = QColor(colors["canvas_border"])
        self.toggle_border_color = QColor(colors["toggle_border"])
        self.toggle_fill_color = QColor(colors["toggle_fill"])
        self.toggle_icon_color = QColor(colors["toggle_icon"])
        self.update()

    # ----------------------------
    # 尺寸、时间与坐标转换
    # ----------------------------

    def _display_rect(self, key):
        rect = self.track_rects[key]
        if self.collapsed[key]:
            return QRectF(rect.left(), rect.top(),
                          min(COLLAPSED_TRACK_WIDTH, rect.width()),
                          rect.height())
        return QRectF(rect)

    def layout_panels(self):
        """当前所有轨道的显示面板，按叠放顺序从底到顶。"""
        panels = []
        for key in self.track_order:
            rect = self._display_rect(key)
            panels.append({
                "key": key, "rect": rect,
                "left": rect.left(), "top": rect.top(),
                "width": rect.width(), "height": rect.height(),
                "collapsed": bool(self.collapsed[key]),
            })
        return panels

    def panel(self, key):
        for item in self.layout_panels():
            if item["key"] == key:
                return item
        raise KeyError(key)

    def panel_rect(self, key):
        return self._display_rect(key)

    def panel_at(self, point):
        """返回指针处最上层的轨道面板。"""
        point = QPointF(point)
        for item in reversed(self.layout_panels()):
            if item["rect"].contains(point):
                return item
        return None

    def notes_rect(self):
        return self.panel_rect("notes")

    def normal_track_offset(self):
        """绿线时刻的旋转值对应的常规轨道内容水平位移（像素）。"""
        angle = self.value_at("rotate", self.play_position)
        return normal_track_pan_dx(angle, self.notes_rect().width())

    def sky_rect(self):
        return self.panel_rect("sky")

    def events_rect(self):
        return self.panel_rect("events")

    def _default_rects(self):
        """默认布局：常规、天键、事件三条轨道并排居中、占满高度。"""
        width = float(max(1, self.width()))
        height = float(max(1, self.height()))
        natural = {
            "notes": float(self.default_track_w),
            "sky": float(self.default_sky_w),
            "events": float(self.default_event_w),
        }
        minimum = {
            "notes": float(self.min_notes_w),
            "sky": float(self.min_sky_w),
            "events": float(self.min_event_w),
        }
        available = max(
            0.0, width - TRACK_GAP * 2 - NORMAL_RULER_LEFT_GAP)
        flexible_total = sum(
            max(0.0, natural[key] - minimum[key]) for key in natural
        )
        if available >= sum(minimum.values()):
            # 空间足够时保持自然宽度，不足时只压缩最小宽度以上的部分。
            spare = available - sum(minimum.values())
            factor = (min(1.0, spare / flexible_total)
                      if flexible_total > 0 else 1.0)
            widths = {
                key: minimum[key]
                + max(0.0, natural[key] - minimum[key]) * factor
                for key in natural
            }
        else:
            # 极窄的工作区优先保证三条轨道都看得见。
            scale = available / max(1.0, sum(natural.values()))
            widths = {key: max(1.0, natural[key] * scale) for key in natural}

        total = sum(widths.values()) + TRACK_GAP * 2
        remaining = width - NORMAL_RULER_LEFT_GAP - total
        x = NORMAL_RULER_LEFT_GAP + max(0.0, remaining) / 2.0
        rects = {}
        for key in ("notes", "sky", "events"):
            rects[key] = QRectF(x, 0.0, widths[key], height)
            x += widths[key] + TRACK_GAP
        return rects

    def _build_subdivision_control(self):
        # 只占表头高度，下面的空隙仍用于拍数量表和绿线拖柄。
        self.subdivision_control = QWidget(self)
        self.subdivision_control.setFixedSize(TRACK_GAP - 4, self.ruler_height)
        layout = QVBoxLayout(self.subdivision_control)
        layout.setContentsMargins(0, 1, 0, 1)
        layout.setSpacing(1)
        label = QLabel("每拍细分")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet("font-size: 11px;")
        layout.addWidget(label)
        self.subdivision_combo = QComboBox()
        self.subdivision_combo.setAccessibleName(label.text())
        self.subdivision_combo.setToolTip("选择每拍细分份数，调整网格和音符吸附间距")
        self.subdivision_combo.setStyleSheet(
            "QComboBox { padding: 1px 2px; font-size: 13px; }")
        self.subdivision_combo.setFixedHeight(24)
        self.subdivision_combo.addItems([
            "1", "2", "3", "4", "5", "6", "7", "8", "11", "12",
            "16", "24", "32", "48", "64",
        ])
        self.subdivision_combo.setCurrentText(str(self.subdivision))
        self.subdivision_combo.currentTextChanged.connect(self.set_subdivision)
        layout.addWidget(self.subdivision_combo)

    def _position_subdivision_control(self):
        # 默认紧贴常规轨道右侧。自定义布局挤掉空隙时，优先找另一处空白。
        control = self.subdivision_control
        notes, sky = self.notes_rect(), self.sky_rect()
        panels = (notes, sky, self.events_rect())
        for x, y in ((notes.right() + 2, notes.top()),
                     (sky.left() - control.width() - 2, sky.top()),
                     (2, 0)):
            area = QRectF(round(x), round(y), control.width(), control.height())
            if (QRectF(self.rect()).contains(area)
                    and not any(area.intersects(rect) for rect in panels)):
                control.move(round(x), round(y))
                return
        # 没有空白时借用展开轨道的表头，避开折叠按钮。
        rect = sky if self.collapsed["notes"] else notes
        control.move(max(0, round(rect.right()) - control.width() - 32),
                     round(rect.top()))

    def _apply_default_geometry(self):
        self.track_rects = self._default_rects()
        self._geometry_ready = True
        self._position_subdivision_control()

    def _clamp_rects_to_workspace(self):
        """窗口变小后把面板收回编辑区，尺寸不低于各自的最小值（空间够时）。"""
        width = float(max(1, self.width()))
        height = float(max(1, self.height()))
        for key in ("notes", "sky", "events"):
            rect = self.track_rects[key]
            min_width = {
                "notes": self.min_notes_w,
                "sky": self.min_sky_w,
                "events": self.min_event_w,
            }[key]
            min_w = min(float(min_width), width)
            min_h = min(float(self.min_track_h), height)
            w = max(min_w, min(rect.width(), width))
            h = max(min_h, min(rect.height(), height))
            x = min(max(rect.left(), 0.0), max(0.0, width - w))
            y = min(max(rect.top(), 0.0), max(0.0, height - h))
            self.track_rects[key] = QRectF(x, y, w, h)

    def _raise_track(self, key):
        """把轨道提到最上层（叠放顺序末尾）。"""
        if key in self.track_order and self.track_order[-1] != key:
            self.track_order = [k for k in self.track_order if k != key] + [key]
            self.update()

    def set_track_widths(self, track_width, event_width, sky_width=None):
        """设置三条轨道的默认宽度（也作为“恢复默认布局”的目标）。"""
        self.default_track_w = int(track_width)
        self.default_event_w = int(event_width)
        self.default_sky_w = int(track_width if sky_width is None else sky_width)
        if not self._layout_customized or not self._geometry_ready:
            self._apply_default_geometry()
        self.update()

    def track_width(self):
        return int(round(self.panel("notes")["width"]))

    def sky_width(self):
        return int(round(self.panel("sky")["width"]))

    def event_width(self):
        return int(round(self.panel("events")["width"]))

    def reset_layout(self):
        """恢复默认位置、大小、叠放顺序与展开状态（不改缩放和谱面内容）。"""
        self.cancel_pointer_gesture()
        self.clear_note_drag_state()
        self.sky_link_drag = None
        self.sky_wheel_target_uid = None
        self.sky_fresh_uid = None
        self.track_order = ["notes", "sky", "events"]
        self.collapsed = {"notes": False, "sky": False, "events": False}
        self.event_lane_ratio = 0.5
        self._layout_customized = False
        self._apply_default_geometry()
        self.update()
        self.viewChanged.emit()

    def set_zoom(self, value):
        # 以绿线为基准缩放：绿线位置和它所在的时间都不变。
        self.pixels_per_second = max(
            MIN_ZOOM, min(MAX_ZOOM, int(round(value)))
        )
        self.update()
        self.viewChanged.emit()

    def set_duration(self, duration):
        self.duration = float(duration)
        self.play_position = min(self.play_position, self.duration)
        self.update()
        self.viewChanged.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "track_rects"):
            if not self._geometry_ready or not self._layout_customized:
                self._apply_default_geometry()
            else:
                self._clamp_rects_to_workspace()
                self._position_subdivision_control()
        self.viewChanged.emit()

    def set_bpm(self, bpm):
        self.bpm = max(1, int(bpm))
        self.update()

    def set_subdivision(self, subdivision):
        self.subdivision = max(1, min(64, int(subdivision)))
        self.update()

    def set_fence_count(self, count):
        self.fence_count = max(4, min(60, int(count)))
        # 注意：这里只改变辅助线数量，不修改任何已有音符数据。
        self.update()

    def set_note_mode(self, mode):
        if mode not in NORMAL_NOTE_MODES + SKY_NOTE_MODES:
            return
        self.note_mode = mode
        if mode in NORMAL_NOTE_MODES:
            self.last_normal_mode = mode
        else:
            self.last_sky_mode = mode

    def ensure_note_mode_for_track(self, key):
        """点击常规 / 天键轨道时自动切到该轨道记得的键型。"""
        if key == "notes" and self.note_mode not in NORMAL_NOTE_MODES:
            self.note_mode = self.last_normal_mode
            self.noteModeChanged.emit(self.note_mode)
        elif key == "sky" and self.note_mode not in SKY_NOTE_MODES:
            self.note_mode = self.last_sky_mode
            self.noteModeChanged.emit(self.note_mode)
        return self.note_mode

    def get_time_interval(self):
        return 60.0 / self.bpm / self.subdivision

    def get_music_offset_seconds(self):
        return self.music_offset_ms / 1000.0

    def set_music_offset_ms(self, offset_ms):
        """设置节拍线偏移；只移动网格和吸附位置，不改已有音符时间。"""
        self.music_offset_ms = max(
            -MUSIC_OFFSET_LIMIT_MS, min(MUSIC_OFFSET_LIMIT_MS, int(offset_ms)))
        self.update()

    def grid_time(self, index):
        """第 index 条细分节拍线的绝对时间（秒）。"""
        return index * self.get_time_interval() + self.get_music_offset_seconds()

    def first_grid_index(self):
        """不早于谱面开头（0 秒）的第一条节拍线的序号。"""
        interval = self.get_time_interval()
        offset = self.get_music_offset_seconds()
        return max(0, int(math.ceil(-offset / interval - 1e-9)))

    def grid_times_in_range(self, start_time, end_time, step=1):
        """返回 [start_time, end_time] 内可见的 (序号, 时间) 节拍网格列表。"""
        interval = self.get_time_interval()
        offset = self.get_music_offset_seconds()
        low = max(float(start_time), 0.0)
        high = min(float(end_time), self.duration)
        first = max(
            self.first_grid_index(),
            int(math.ceil((low - offset) / interval - 1e-9)))
        first += (-first) % step
        last = int(math.floor((high - offset) / interval + 1e-9))
        if last < first:
            return []
        return [(index, index * interval + offset)
                for index in range(first, last + 1, step)]

    def next_grid_time(self, value):
        """value 时刻或其上方最近的一条节拍线时间（用于粘贴定位）。"""
        interval = self.get_time_interval()
        offset = self.get_music_offset_seconds()
        index = max(
            self.first_grid_index(),
            int(math.ceil((float(value) - offset) / interval - 1e-9)))
        return self.grid_time(index)

    def snap_time(self, value, latest=None):
        """纵向时间吸附到音乐偏移后的节拍网格；latest 可限制最晚位置。"""
        interval = self.get_time_interval()
        offset = self.get_music_offset_seconds()
        first_index = self.first_grid_index()
        index = int(round((float(value) - offset) / interval))
        index = max(index, first_index)
        if latest is not None:
            max_index = int(math.floor(
                (float(latest) - offset) / interval + 1e-9))
            if max_index < first_index:
                return None
            index = min(index, max_index)
            index = max(index, first_index)
        return self.grid_time(index)

    def raw_time(self, y, key="notes"):
        """该轨道面板上屏幕 y 对应的时刻（可能超出谱面范围）。"""
        return self.play_position + (
            self.judgment_line_y(key) - float(y)) / self.pixels_per_second

    def y_to_time(self, y, key="notes"):
        return max(0.0, min(self.duration, self.raw_time(y, key)))

    def time_to_y(self, time_value, key="notes"):
        return self.judgment_line_y(key) - (
            float(time_value) - self.play_position) * self.pixels_per_second

    def in_chart(self, y, key="notes"):
        """该 y 是否落在对应轨道的可编辑区域（标题栏以下、时间范围内）。"""
        half = self.get_time_interval() / 2.0
        panel = self.track_rects[key]
        top = panel.top() + self.ruler_height
        bottom = panel.bottom()
        return (top <= y <= bottom
                and -half <= self.raw_time(y, key) <= self.duration)

    def note_width(self, key="notes"):
        return self.panel_rect(key).width() * self.note_width_ratio

    def x_to_normalized(self, x, key="notes"):
        rect = self.panel_rect(key)
        value = (float(x) - rect.left()) / max(1.0, rect.width())
        if key == "notes":
            # 常规轨道没有实际左右边界，内部坐标可以落在 [0,1] 之外。
            return value
        return min(1.0, max(0.0, value))

    def normalized_to_x(self, x_norm, key="notes"):
        rect = self.panel_rect(key)
        return rect.left() + float(x_norm) * rect.width()

    def fence_x_positions(self, key="notes"):
        """N 条内部竖线：x = width * i/(N+1)，i=1...N。"""
        rect = self.panel_rect(key)
        width = rect.width()
        return [rect.left() + width * i / (self.fence_count + 1)
                for i in range(1, self.fence_count + 1)]

    def snap_x_to_fence(self, x, key="notes"):
        """横向吸附：音符中心吸附到最近的内部竖直栅栏线。"""
        rect = self.panel_rect(key)
        if key == "notes":
            # 常规轨道的栅栏以框宽为一个周期向左右无限重复。
            width = max(1.0, rect.width())
            step = width / float(self.fence_count + 1)
            tile = int(math.floor((float(x) - rect.left()) / width))
            candidates = [
                rect.left() + m * width + step * i
                for m in (tile - 1, tile, tile + 1)
                for i in range(1, self.fence_count + 1)
            ]
            return min(candidates, key=lambda px: (abs(px - x), px))
        positions = self.fence_x_positions(key)
        # min 在距离相同时选择靠左的栅栏，确保结果稳定。
        nearest = min(positions, key=lambda px: (abs(px - x), px))
        half_width = self.note_width(key) / 2.0
        # 靠近谱面边界时限制中心，确保音符完整留在谱面内。
        center = min(rect.right() - half_width,
                     max(rect.left() + half_width, nearest))
        return center

    def get_note_rect(self, note, key="notes"):
        panel = self.panel_rect(key)
        center_x = panel.left() + float(note["x_norm"]) * panel.width()
        width = panel.width() * self.note_width_ratio
        top = self.time_to_y(note["start"] + note["duration"], key)
        bottom = self.time_to_y(note["start"], key)
        return QRectF(
            center_x - width / 2.0,
            top,
            width,
            max(MIN_ITEM_HEIGHT, bottom - top)
        )

    def get_note_draw_rect(self, note, key="notes"):
        """实际显示的矩形：黄键更薄，底边仍对齐开始时间。"""
        rect = self.get_note_rect(note, key)
        if note["kind"] == "yellow":
            height = max(YELLOW_MIN_HEIGHT,
                         rect.height() * YELLOW_THICKNESS_RATIO)
            rect.setTop(rect.bottom() - height)
        return rect

    def get_note_visual_rect(self, note, key="notes"):
        """屏幕上的命中矩形；常规轨道需要加上旋转平移量。"""
        rect = self.get_note_rect(note, key)
        if key == "notes":
            rect.translate(self.normal_track_offset(), 0.0)
        return rect

    def _items_in_band(self, items, key, top, bottom, reverse=False):
        """先按时间筛选，再为可能相交的项计算屏幕矩形。保持原叠放顺序。

        时间沿屏幕向上增加。长条即使起点在屏幕外，也要检查终点。
        很短的键在缩小时会向下补足最小高度，筛选上界需为此留余量。
        """
        earliest = self.raw_time(bottom, key) - 1e-9
        latest = self.raw_time(top - MIN_ITEM_HEIGHT, key) + 1e-9
        indices = range(len(items))
        if reverse:
            indices = reversed(indices)
        for index in indices:
            item = items[index]
            start = item["start"]
            if start <= latest and start + item["duration"] >= earliest:
                yield index, item

    def note_at(self, point, key="notes"):
        notes = self.sky_notes if key == "sky" else self.notes
        visual_shift = self.normal_track_offset() if key == "notes" else 0.0
        for index, note in self._items_in_band(
                notes, key, point.y(), point.y(), reverse=True):
            rect = self.get_note_rect(note, key)
            if visual_shift:
                rect.translate(visual_shift, 0.0)
            if rect.contains(point):
                return index
        return None

    def sky_note_at(self, point):
        return self.note_at(point, "sky")

    def long_note_edge_at(self, point):
        """若 point 位于某条长键的头部（开始）或尾部（结束）边缘，返回 (序号, 端)。"""
        index = self.note_at(point, "notes")
        if index is None:
            return None
        note = self.notes[index]
        if note.get("kind") != "long":
            return None
        rect = self.get_note_rect(note, "notes").translated(
            self.normal_track_offset(), 0.0)
        margin = min(LONG_NOTE_RESIZE_GRAB, max(3.0, rect.height() / 3.0))
        distance_top = abs(float(point.y()) - rect.top())
        distance_bottom = abs(float(point.y()) - rect.bottom())
        if min(distance_top, distance_bottom) > margin:
            return None
        return index, ("end" if distance_top <= distance_bottom else "start")

    def resize_long_note(self, y):
        """拖动长键尾部改结束时刻，拖动头部改开始时刻；至少保留一格细分。"""
        if self.note_resize_state is None:
            return
        index, edge, original_start, original_duration = self.note_resize_state
        if not 0 <= index < len(self.notes):
            return
        note = self.notes[index]
        interval = self.get_time_interval()
        original_end = original_start + original_duration
        if edge == "end":
            new_end = self.snap_time(
                self.y_to_time(y), latest=self.duration)
            if new_end is None:
                return
            new_end = max(original_start + interval, min(self.duration, new_end))
            note["duration"] = new_end - original_start
        else:
            limit = original_end - interval
            new_start = self.snap_time(self.y_to_time(y), latest=limit)
            if new_start is None:
                return
            new_start = max(0.0, min(limit, new_start))
            note["start"] = new_start
            note["duration"] = original_end - new_start
        self.update()
        self.viewChanged.emit()

    # ----------------------------
    # 音符拖动
    # ----------------------------

    def clear_note_drag_state(self):
        self.drag_anchor = None
        self.drag_press_pos = None
        self.drag_originals = {}
        self.drag_sky_originals = {}
        self.drag_event_originals = {}
        self.drag_last_shift = 0.0
        self.is_dragging_notes = False
        self.drag_keep_selection_on_click = False

    def begin_drag(self, kind, index, point, keep_selection_on_click=False):
        """记录选中项的原始位置，移动超过阈值后才真正开始拖动。"""
        self.clear_note_drag_state()
        self.drag_anchor = (kind, index)
        self.drag_press_pos = QPointF(point)
        self.drag_key = {
            "note": "notes", "sky": "sky", "event": "events"
        }[kind]
        self.drag_press_time = self.raw_time(point.y(), self.drag_key)
        self.drag_keep_selection_on_click = keep_selection_on_click

        # 从任一轨道抓住选区时，所有选中项都以按下时的位置为准。
        for key, notes, selected, originals in (
                ("notes", self.notes, self.selected_notes, self.drag_originals),
                ("sky", self.sky_notes, self.selected_sky_notes, self.drag_sky_originals)):
            for note_index in selected:
                if 0 <= note_index < len(notes):
                    note = notes[note_index]
                    originals[note_index] = {
                        "x_norm": note["x_norm"],
                        "x_center": self.normalized_to_x(note["x_norm"], key),
                        "start": note["start"],
                        "duration": note["duration"],
                    }
        for event_index in self.selected_events:
            if not 0 <= event_index < len(self.events):
                continue
            item = self.events[event_index]
            self.drag_event_originals[event_index] = {
                "start": item["start"], "duration": item["duration"]
            }

    def events_fit(self, shift):
        """移动后的选中事件是否与同栏其他事件不重叠。"""
        for index, original in self.drag_event_originals.items():
            lane = self.events[index]["lane"]
            start = original["start"] + shift
            end = start + original["duration"]
            for other_index, other in enumerate(self.events):
                if (other_index not in self.drag_event_originals
                        and other["lane"] == lane
                        and start < other["start"] + other["duration"] - 1e-9
                        and end > other["start"] + 1e-9):
                    return False
        return True

    def update_drag(self, point):
        if self.drag_anchor is None:
            return False
        kind, index = self.drag_anchor
        originals = {
            "note": self.drag_originals,
            "sky": self.drag_sky_originals,
            "event": self.drag_event_originals,
        }[kind]
        if index not in originals:
            return False

        if not self.is_dragging_notes:
            moved_distance = (QPointF(point) - self.drag_press_pos).manhattanLength()
            if moved_distance < QApplication.startDragDistance():
                return False
            self.is_dragging_notes = True

        anchor = originals[index]
        everything = (list(self.drag_originals.values())
                      + list(self.drag_sky_originals.values())
                      + list(self.drag_event_originals.values()))

        # 纵向：被按住项的开始时间吸附到节拍细分，整组保持时长和相对时间。
        delta_time = self.raw_time(point.y(), self.drag_key) - self.drag_press_time
        shift_time = self.snap_time(anchor["start"] + delta_time) - anchor["start"]
        min_shift_time = -min(item["start"] for item in everything)
        max_shift_time = self.duration - max(
            item["start"] + item["duration"] for item in everything
        )
        shift_time = max(min_shift_time, min(max_shift_time, shift_time))
        # 目标位置被其他事件占用时，停在上一个可用位置。
        if not self.events_fit(shift_time):
            shift_time = self.drag_last_shift
        self.drag_last_shift = shift_time

        # 横向：只有按住常规键 / 天键时才移动它们；事件留在自己的栏内。
        shift_x = 0.0
        if kind in ("note", "sky"):
            geometry_key = "notes" if kind == "note" else "sky"
            track_rect = self.panel_rect(geometry_key)
            track_originals = (self.drag_originals if kind == "note"
                               else self.drag_sky_originals)
            delta_x = float(point.x()) - self.drag_press_pos.x()
            shift_x = (self.snap_x_to_fence(
                           anchor["x_center"] + delta_x, geometry_key)
                       - anchor["x_center"])
            if kind == "sky":
                centers = [item["x_center"] for item in track_originals.values()]
                half_width = self.note_width(geometry_key) / 2.0
                shift_x = max(
                    track_rect.left() + half_width - min(centers),
                    min(track_rect.right() - half_width - max(centers),
                        shift_x))

        # 纵向整组同步，横向只调整鼠标按住的轨道。
        note_dx = shift_x / self.notes_rect().width() if kind == "note" else 0.0
        sky_dx = shift_x / self.sky_rect().width() if kind == "sky" else 0.0
        for note_index, original in self.drag_originals.items():
            note = self.notes[note_index]
            # 常规轨道无横向边界：拖动可越过原来的 0～1 范围进入拓展区域。
            note["x_norm"] = original["x_norm"] + note_dx
            note["start"] = original["start"] + shift_time
        for note_index, original in self.drag_sky_originals.items():
            note = self.sky_notes[note_index]
            note["x_norm"] = max(0.0, min(1.0, original["x_norm"] + sky_dx))
            note["start"] = original["start"] + shift_time
        for event_index, original in self.drag_event_originals.items():
            self.events[event_index]["start"] = original["start"] + shift_time

        self.update()
        self.viewChanged.emit()
        return True

    def finish_drag(self, point):
        if self.drag_anchor is None:
            return
        self.update_drag(point)

        # 未发生拖动的普通单击仍然只选中被点击的那一项。
        if not self.is_dragging_notes and not self.drag_keep_selection_on_click:
            kind, index = self.drag_anchor
            self.selected_notes = {index} if kind == "note" else set()
            self.selected_sky_notes = {index} if kind == "sky" else set()
            self.selected_events = {index} if kind == "event" else set()
            self.update()

        self.clear_note_drag_state()
        self._commit_history()

    # ----------------------------
    # 绿线（判定线）与拖动三角形
    # ----------------------------

    def judgment_line_y(self, key="notes"):
        """轨道面板内绿线（判定线）的 y：距该面板底部 line_offset。"""
        # 折叠只影响宽度，纵坐标直接取该轨道，避免重复构建所有面板。
        panel = self.track_rects[key]
        top = panel.top()
        height = panel.height()
        highest = height - self.ruler_height - HANDLE_HALF_HEIGHT
        offset = max(HANDLE_HALF_HEIGHT + 1, min(highest, self.line_offset))
        return top + height - offset

    def handle_hit(self, point):
        """绿线三角形拖柄：贴在常规轨道的右边缘。"""
        rect = self.notes_rect()
        line_y = self.judgment_line_y("notes")
        return (rect.right() - 4 <= point.x() <= rect.right() + TRACK_GAP
                and abs(point.y() - line_y) <= HANDLE_HALF_HEIGHT + 3)

    def drag_playhead(self, y):
        """拖动绿线：以常规轨道的时间轴为准，所有轨道的播放位置同步。"""
        rect = self.notes_rect()
        position = self.snap_time(self.y_to_time(y, "notes"))
        position = min(self.duration, position)
        new_y = self.time_to_y(position, "notes")
        self.line_offset = rect.bottom() - new_y
        # 超出可拖范围时收回到边缘
        self.line_offset = rect.bottom() - self.judgment_line_y("notes")
        self.set_play_position(position)
        self.playPositionDragged.emit(position)

    # ----------------------------
    # 事件编辑
    # ----------------------------

    def lane_rect(self, lane_index):
        rect = self.events_rect()
        count = len(EVENT_LANES)
        if count == 2:
            split = rect.left() + rect.width() * self.event_lane_ratio
            bounds = [rect.left(), split, rect.right()]
        else:
            bounds = [rect.left() + rect.width() * i / count
                      for i in range(count + 1)]
        return QRectF(bounds[lane_index], rect.top(),
                      bounds[lane_index + 1] - bounds[lane_index],
                      rect.height())

    # ----------------------------
    # 轨道面板交互：表头自由移动、右下角缩放、折叠展开
    # ----------------------------

    def event_lane_divider_x(self):
        rect = self.events_rect()
        return rect.left() + rect.width() * self.event_lane_ratio

    def event_lane_edge_at(self, point):
        """指针是否在事件轨道“速度 / 旋转”两栏的分界处。"""
        item = self.panel_at(point)
        if item is None or item["key"] != "events" or item["collapsed"]:
            return False
        top = item["top"] + self.ruler_height
        if not top <= point.y() <= item["top"] + item["height"]:
            return False
        return abs(point.x() - self.event_lane_divider_x()) <= LANE_RESIZE_GRAB

    def begin_lane_resize(self, point):
        self.clear_note_drag_state()
        self.resize_state = None
        self.lane_resize = {"start_x": float(point.x()),
                            "start_lane_w": self.lane_rect(0).width(),
                            "start_ratio": self.event_lane_ratio,
                            "was_customized": self._layout_customized}
        self.setCursor(Qt.CursorShape.SizeHorCursor)

    def update_lane_resize(self, x):
        state = self.lane_resize
        if state is None:
            return
        width = self.events_rect().width()
        lane = state["start_lane_w"] + (float(x) - state["start_x"])
        lane = max(float(MIN_LANE_WIDTH), min(width - MIN_LANE_WIDTH, lane))
        self.event_lane_ratio = lane / width
        self._layout_customized = True
        self.update()

    def toggle_rect(self, key):
        """表头上的折叠 / 展开小按钮；折叠后居中显示。"""
        item = self.panel(key)
        size = 18.0
        if item["collapsed"]:
            x = item["left"] + (item["width"] - size) / 2.0
        else:
            x = item["left"] + item["width"] - size - 6.0
        return QRectF(x, item["top"] + 3.0, size, size)

    def corner_grip_rect(self, key):
        """右下角的缩放手柄（仅展开状态显示）。"""
        item = self.panel(key)
        size = CORNER_GRIP_SIZE
        return QRectF(item["left"] + item["width"] - size - 2.0,
                      item["top"] + item["height"] - size - 2.0,
                      size, size)

    def corner_at(self, point):
        """指针处最上层展开轨道的右下角手柄；没有则 None。"""
        point = QPointF(point)
        for item in reversed(self.layout_panels()):
            if item["collapsed"]:
                continue
            if self.corner_grip_rect(item["key"]).contains(point):
                return item["key"]
        return None

    def begin_corner_resize(self, key, point):
        self.clear_note_drag_state()
        self.resize_state = None
        self.corner_resize = {
            "key": key, "start": QPointF(point),
            "start_rect": QRectF(self.track_rects[key]),
            "was_customized": self._layout_customized,
        }
        self._layout_customized = True
        self.setCursor(Qt.CursorShape.SizeFDiagCursor)

    def update_corner_resize(self, point,
                             modifiers=Qt.KeyboardModifier.NoModifier):
        state = self.corner_resize
        if state is None:
            return
        point = QPointF(point)
        start = state["start_rect"]
        width_limit = max(1.0, float(self.width()) - start.left())
        height_limit = max(1.0, float(self.height()) - start.top())
        min_width = {
            "notes": self.min_notes_w,
            "sky": self.min_sky_w,
            "events": self.min_event_w,
        }[state["key"]]
        min_w = min(float(min_width), width_limit)
        min_h = min(float(self.min_track_h), height_limit)
        dx = point.x() - state["start"].x()
        dy = point.y() - state["start"].y()
        w = max(min_w, min(width_limit, start.width() + dx))
        h = max(min_h, min(height_limit, start.height() + dy))
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            # 等比缩放：固定原宽高比，受最小尺寸和工作区边界约束。
            aspect = start.width() / max(1.0, start.height())
            scale = ((start.width() + dx) * start.width()
                     + (start.height() + dy) * start.height()) / max(
                         1.0, start.width() ** 2 + start.height() ** 2)
            max_scale = min(width_limit / start.width(),
                            height_limit / start.height())
            min_scale = max(min_w / start.width(), min_h / start.height())
            scale = max(min_scale, min(max_scale, scale))
            w = start.width() * scale
            h = w / aspect
        self.track_rects[state["key"]] = QRectF(
            start.left(), start.top(), max(1.0, w), max(1.0, h))
        self._layout_customized = True
        self._position_subdivision_control()
        self.update()

    def finish_corner_resize(self):
        state = self.corner_resize
        if (state is not None
                and QRectF(self.track_rects[state["key"]]) == state["start_rect"]):
            self._layout_customized = state["was_customized"]
        self.corner_resize = None

    def begin_header_press(self, key, point):
        self.header_press = {
            "key": key, "start": QPointF(point), "active": False,
            "start_rect": QRectF(self.track_rects[key]),
            "was_customized": self._layout_customized,
        }
        self.header_drag_pos = None

    def update_header_press(self, point):
        state = self.header_press
        if state is None:
            return
        point = QPointF(point)
        if not state["active"]:
            moved = (point - state["start"]).manhattanLength()
            if moved < QApplication.startDragDistance():
                return
            state["active"] = True
            self._layout_customized = True
            self._raise_track(state["key"])
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self.header_drag_pos = point
        key = state["key"]
        start = state["start_rect"]
        dx = point.x() - state["start"].x()
        dy = point.y() - state["start"].y()
        display_w = (COLLAPSED_TRACK_WIDTH if self.collapsed[key]
                     else start.width())
        max_x = max(0.0, self.width() - display_w)
        x = max(0.0, min(max_x, start.left() + dx))
        # 表头始终留在编辑区内。向下拖到下沿时底边贴住工作区，
        # 高度随之收短；继续移动不会再被别的位置挡住。
        max_y = max(0.0, self.height() - self.min_track_h)
        y = max(0.0, min(max_y, start.top() + dy))
        h = min(start.height(), max(float(self.min_track_h),
                                    self.height() - y))
        self.track_rects[key] = QRectF(x, y, start.width(), h)
        self._position_subdivision_control()
        self.update()

    def finish_header_press(self, point=None):
        state = self.header_press
        if state is None:
            return
        if point is not None:
            self.update_header_press(point)
        moved = state["active"]
        if (moved
                and QRectF(self.track_rects[state["key"]]) == state["start_rect"]):
            # 拖回原位等于没改过，继续跟随窗口尺寸自动居中。
            self._layout_customized = state["was_customized"]
        self.header_press = None
        self.header_drag_pos = None
        self.unsetCursor()
        if moved:
            self.viewChanged.emit()
        self.update()

    def cancel_pointer_gesture(self):
        """取消进行中的表头移动 / 角落缩放 / 事件栏拉伸并还原几何。"""
        changed = False
        if self.header_press is not None:
            state = self.header_press
            self.track_rects[state["key"]] = QRectF(state["start_rect"])
            if state["active"]:
                self._layout_customized = state["was_customized"]
            self.header_press = None
            self.header_drag_pos = None
            changed = True
        if self.corner_resize is not None:
            state = self.corner_resize
            self.track_rects[state["key"]] = QRectF(state["start_rect"])
            self._layout_customized = state["was_customized"]
            self.corner_resize = None
            changed = True
        if self.lane_resize is not None:
            self.event_lane_ratio = self.lane_resize["start_ratio"]
            self._layout_customized = self.lane_resize["was_customized"]
            self.lane_resize = None
            changed = True
        if changed:
            self.unsetCursor()
            self._position_subdivision_control()
            self.update()

    def set_collapsed(self, key, collapsed):
        collapsed = bool(collapsed)
        if self.collapsed.get(key) == collapsed:
            return
        self.cancel_pointer_gesture()
        self.clear_note_drag_state()
        self.resize_state = None
        self.collapsed[key] = collapsed
        if collapsed:
            if key == "notes":
                self.selected_notes.clear()
            elif key == "sky":
                self.selected_sky_notes.clear()
                self.sky_wheel_target_uid = None
                self.sky_fresh_uid = None
                self.sky_link_drag = None
                self._sky_hover_index = None
            else:
                self.selected_events.clear()
        else:
            # 展开后保证整条轨道仍在工作区内
            rect = self.track_rects[key]
            w = min(rect.width(), float(self.width()))
            h = min(rect.height(), float(self.height()))
            x = min(max(rect.left(), 0.0), max(0.0, self.width() - w))
            y = min(max(rect.top(), 0.0), max(0.0, self.height() - h))
            self.track_rects[key] = QRectF(x, y, w, h)
        self._layout_customized = True
        self._position_subdivision_control()
        self.update()
        self.viewChanged.emit()

    def toggle_collapsed(self, key):
        self.set_collapsed(key, not self.collapsed[key])

    def cursor_for(self, point):
        """悬停时应显示的光标，同时提示哪些位置可拖拽。"""
        point = QPointF(point)
        if self.handle_hit(point):
            return Qt.CursorShape.SizeVerCursor
        if self.corner_at(point) is not None:
            return Qt.CursorShape.SizeFDiagCursor
        item = self.panel_at(point)
        if item is None:
            return Qt.CursorShape.ArrowCursor
        key = item["key"]
        if point.y() - item["top"] < self.ruler_height:
            if self.toggle_rect(key).contains(point):
                return Qt.CursorShape.PointingHandCursor
            return Qt.CursorShape.OpenHandCursor
        if item["collapsed"]:
            return Qt.CursorShape.PointingHandCursor
        if self.event_lane_edge_at(point):
            return Qt.CursorShape.SizeHorCursor
        if key == "events" and self.event_edge_at(point) is not None:
            return Qt.CursorShape.SizeVerCursor
        if key == "notes" and self.long_note_edge_at(point) is not None:
            return Qt.CursorShape.SizeVerCursor
        return Qt.CursorShape.ArrowCursor

    def apply_hover_cursor(self, point):
        self.setCursor(self.cursor_for(point))

    def tooltip_for(self, point):
        point = QPointF(point)
        if self.handle_hit(point):
            return "按住拖动绿线三角形可调整当前位置"
        if self.corner_at(point) is not None:
            return "按住拖动右下角可自由调整宽高（按住 Shift 等比缩放）"
        item = self.panel_at(point)
        if item is None:
            return None
        key = item["key"]
        name = TRACK_TITLES[key]
        if point.y() - item["top"] < self.ruler_height:
            if self.toggle_rect(key).contains(point):
                return ("展开" if item["collapsed"] else "折叠") + name
            return f"按住表头拖动「{name}」可把它放到编辑区的任意位置"
        if item["collapsed"]:
            return f"点击展开{name}"
        if self.event_lane_edge_at(point):
            return "按住左右拖动，调整速度 / 旋转两栏的宽度"
        if key == "events" and self.event_edge_at(point) is not None:
            return "拖动事件条边缘可调整它的时长"
        if key == "sky":
            index = self.sky_note_at(point)
            if index is not None:
                note = self.sky_notes[index]
                title = "深蓝键" if note["kind"] == "sky_blue" else "白键"
                lines = [
                    f"{title} · 高度 {format_sky_height(note['height'])}",
                    "按住左键并滚动滚轮：每次 ±0.2（范围 0～8）",
                    "按住 Shift 逐个单击可多选天键；多选后按住左键滚轮统一升降",
                    "刚布置且指针还停在键上：无需按住，直接滚轮调高度",
                    "双击：填写高度，可输入小数",
                ]
                lines.extend([
                    "自动连线：蓝键 → 白键、白键 → 白键（按时间顺序）",
                    "右键拖动：蓝白键可双向手连，划过已有连线的另一端可删线",
                    "Shift + 右键拖动：从天键上开始框选",
                ])
                return "\n".join(lines)
            return "点击放置天键；点击画布会自动切到天键的键型"
        if key == "notes" and self.long_note_edge_at(point) is not None:
            return "按住长条头部或尾部上下拖动，可拉长或缩短"
        return None

    def get_event_rect(self, item):
        keys = [key for key, _ in EVENT_LANES]
        lane = self.lane_rect(keys.index(item["lane"]))
        top = self.time_to_y(item["start"] + item["duration"], "events")
        bottom = self.time_to_y(item["start"], "events")
        return QRectF(lane.center().x() - lane.width() * 0.4, top,
                      lane.width() * 0.8, max(MIN_ITEM_HEIGHT, bottom - top))

    def event_at(self, point):
        for index, item in self._items_in_band(
                self.events, "events", point.y(), point.y()):
            if self.get_event_rect(item).contains(point):
                return index
        return None

    def add_default_events(self):
        """新谱面自带一个速度条（5 → 5）和一个旋转条（0 → 0）。"""
        for lane, _ in EVENT_LANES:
            self.events.append({
                "lane": lane, "start": 0.0,
                "duration": min(60.0 / self.bpm, self.duration),
                "start_value": EVENT_DEFAULTS[lane],
                "end_value": EVENT_DEFAULTS[lane],
            })

    def value_at(self, lane, time_value):
        """某一时刻的速度/旋转值：事件条内按选定的缓动插值，
        事件条之间保持前一条的结束值。渲染谱面时调用此函数。"""
        # 仅最近开始的事件生效。同一时刻沿用原顺序中最后一条。
        latest = None
        for item in self.events:
            if (item["lane"] == lane and item["start"] <= time_value + 1e-9
                    and (latest is None or item["start"] >= latest["start"])):
                latest = item
        if latest is None:
            return EVENT_DEFAULTS[lane]
        return easing.event_value(latest, (time_value - latest["start"]) / latest["duration"])

    def add_event(self, lane, start):
        """放置默认 1 拍长的事件；同一栏内不重叠。返回事件序号。"""
        for index, item in enumerate(self.events):
            if (item["lane"] == lane and item["start"] - 1e-9 <= start
                    < item["start"] + item["duration"] - 1e-9):
                return index

        limits = [start + 60.0 / self.bpm, self.duration]
        limits += [item["start"] for item in self.events
                   if item["lane"] == lane and item["start"] > start]
        length = min(limits) - start
        if length <= 1e-9:
            return None

        # 新事件接着该时刻的数值，避免数值突变。
        value = self.value_at(lane, start)
        self.events.append({
            "lane": lane, "start": start, "duration": length,
            "start_value": value, "end_value": value,
        })
        self._commit_history()
        self.viewChanged.emit()
        return len(self.events) - 1

    def event_edge_at(self, point):
        """鼠标是否位于某事件条的上下边缘（用于拉长/缩短）。"""
        for index, item in self._items_in_band(
                self.events, "events", point.y() - 2, point.y() + 2):
            rect = self.get_event_rect(item)
            if not rect.adjusted(0, -2, 0, 2).contains(point):
                continue
            margin = min(6.0, rect.height() / 3.0)
            if point.y() <= rect.top() + margin:
                return index, "end"
            if point.y() >= rect.bottom() - margin:
                return index, "start"
        return None

    def resize_event(self, y):
        index, edge = self.resize_state
        item = self.events[index]
        start, end = item["start"], item["start"] + item["duration"]
        interval = self.get_time_interval()
        others = [e for i, e in enumerate(self.events)
                  if i != index and e["lane"] == item["lane"]]
        target = self.snap_time(self.y_to_time(y, "events"))
        if edge == "end":
            high = min([self.duration] + [
                e["start"] for e in others if e["start"] >= end - 1e-9])
            end = max(min(start + interval, high), min(target, high))
        else:
            low = max([0.0] + [
                e["start"] + e["duration"] for e in others
                if e["start"] + e["duration"] <= start + 1e-9])
            start = min(max(end - interval, low), max(target, low))
        item["start"], item["duration"] = start, end - start
        self.update()
        self.viewChanged.emit()

    def press_event_track(self, point, control_held):
        edge = None if control_held else self.event_edge_at(point)
        if edge is not None:
            self.resize_state = edge
            self.selected_notes.clear()
            self.selected_sky_notes.clear()
            self.selected_events = {edge[0]}
            self.update()
            return

        index = self.event_at(point)
        if index is None:
            self.selected_notes.clear()
            self.selected_sky_notes.clear()
            self.selected_events.clear()
            if self.in_chart(point.y(), "events"):
                for lane_index, (key, _) in enumerate(EVENT_LANES):
                    if self.lane_rect(lane_index).contains(point):
                        added = self.add_event(
                            key, self.snap_time(
                                self.y_to_time(point.y(), "events")))
                        if added is not None:
                            self.selected_events = {added}
                        break
        else:
            if control_held:
                if index in self.selected_events:
                    self.selected_events.remove(index)
                    self.update()
                    return
                self.selected_events.add(index)
            elif index not in self.selected_events:
                self.selected_notes.clear()
                self.selected_sky_notes.clear()
                self.selected_events = {index}
            self.begin_drag("event", index, point, control_held)
        self.update()

    def set_event_values(self, index, start_value, end_value, curve=None, points=()):
        item = self.events[index]
        low, high = EVENT_RANGES[item["lane"]]
        item["start_value"] = max(low, min(high, float(start_value)))
        item["end_value"] = max(low, min(high, float(end_value)))
        if curve is not None:
            item.pop("easing", None)
            item.pop("control_points", None)
            item.update(easing.event_fields({"lane": item["lane"], "easing": curve,
                                             "control_points": points}))
        self.update()
        self._commit_history()
        self.viewChanged.emit()

    def edit_event_values(self, index):
        item = self.events[index]
        lane = item["lane"]
        dialog = EventDialog(item, dict(EVENT_LANES)[lane], EVENT_RANGES[lane],
                             theme_colors(self.theme_name), self.window())
        if dialog.exec():
            start, end = dialog.endpoint_values()
            self.set_event_values(index, start, end, dialog.key, dialog.preview.points)
        dialog.deleteLater()

    # ----------------------------
    # 天键：数据、高度与连线
    # ----------------------------

    def _new_sky_uid(self):
        uid = self._next_sky_uid
        self._next_sky_uid += 1
        return uid

    def _sky_index_for_uid(self, uid):
        for index, note in enumerate(self.sky_notes):
            if note.get("uid") == uid:
                return index
        return None

    def load_sky_data(self, notes=None, links=None, blocked_links=None,
                      auto_links=None):
        """读入并校正天键数据；auto_links 为 None 时按旧数据初始化自动线。"""
        self._sky_draw_pairs = None
        self.sky_notes = []
        self.sky_links = set()
        self.sky_blocked_links = set()
        self.sky_auto_edges = set()
        self.sky_wheel_target_uid = None
        self.sky_fresh_uid = None
        self.sky_link_drag = None
        self._next_sky_uid = 1
        interval = self.get_time_interval()
        if not isinstance(notes, (list, tuple)):
            notes = []
        if not isinstance(links, (list, tuple)):
            links = []
        if not isinstance(blocked_links, (list, tuple)):
            blocked_links = []
        cleaned = []
        used_uids = set()
        for source in notes or []:
            if not isinstance(source, dict):
                continue
            kind = source.get("kind")
            if kind not in SKY_NOTE_MODES:
                continue
            try:
                x_norm = float(source.get("x_norm", 0.5))
                start = float(source.get("start", 0.0))
                duration = float(source.get("duration", interval))
                height = float(source.get("height", SKY_DEFAULT_HEIGHT))
            except (TypeError, ValueError):
                continue
            if not all(math.isfinite(value)
                       for value in (x_norm, start, duration, height)):
                continue
            if duration <= 1e-9:
                duration = interval
            raw_uid = source.get("uid")
            uid = None
            if (isinstance(raw_uid, int) and not isinstance(raw_uid, bool)
                    and raw_uid > 0 and raw_uid not in used_uids):
                uid = raw_uid
            cleaned.append((uid, kind, x_norm, start, duration, height,
                            source.get("template_path") is True))
            if uid is not None:
                used_uids.add(uid)

        self._next_sky_uid = max(used_uids, default=0) + 1
        for uid, kind, x_norm, start, duration, height, template_path in cleaned:
            if uid is None:
                uid = self._new_sky_uid()
            duration = max(1e-6, min(duration, max(1e-6, self.duration)))
            self.sky_notes.append({
                "uid": uid,
                **({"template_path": True} if template_path else {}),
                "kind": kind,
                "x_norm": max(0.0, min(1.0, x_norm)),
                "start": max(0.0, min(self.duration - 1e-9, start)),
                "duration": duration,
                "height": round(
                    max(SKY_MIN_HEIGHT, min(SKY_MAX_HEIGHT, height)),
                    SKY_HEIGHT_DECIMALS),
            })

        by_uid = {note["uid"]: note for note in self.sky_notes}
        auto_is_stored = isinstance(auto_links, (list, tuple))
        for raw_pairs, destination in (
                (links, self.sky_links),
                (blocked_links, self.sky_blocked_links)):
            for pair in raw_pairs:
                if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                    continue
                first, second = pair
                if (not isinstance(first, int) or not isinstance(second, int)
                        or first == second
                        or first not in by_uid or second not in by_uid):
                    continue
                if (by_uid[first]["kind"] != "sky_white"
                        and by_uid[second]["kind"] != "sky_white"):
                    continue
                destination.add(self._canonical_sky_edge(first, second))
        if auto_is_stored:
            # 自动线保存建立时的方向：前一个键 -> 后一个键，用来固定两侧槽位。
            seen_auto = set()
            for pair in auto_links:
                if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                    continue
                first, second = pair
                if (not isinstance(first, int) or not isinstance(second, int)
                        or first == second
                        or first not in by_uid or second not in by_uid):
                    continue
                if (by_uid[first]["kind"] != "sky_white"
                        and by_uid[second]["kind"] != "sky_white"):
                    continue
                canonical = self._canonical_sky_edge(first, second)
                if canonical in seen_auto:
                    continue
                seen_auto.add(canonical)
                self.sky_auto_edges.add((first, second))
        # 同一对键同时存在手动连接与删除屏蔽时，手动连接优先。
        self.sky_blocked_links -= self.sky_links
        self.sky_auto_edges = {
            edge for edge in self.sky_auto_edges
            if self._canonical_sky_edge(*edge) not in self.sky_blocked_links
        }
        if not auto_is_stored:
            # 旧项目没有保存“已经建立”的自动线，首次读取时按时间轴
            # 从早到晚补建；此后自动线固化到项目中，不会随编辑自动改接。
            self._auto_connect_sky_uids([
                note["uid"]
                for note in sorted(self.sky_notes, key=self._sky_timeline_key)
            ])

    @staticmethod
    def _canonical_sky_edge(first, second):
        return (first, second) if first < second else (second, first)

    def set_sky_height(self, index, value):
        """设置高度（0～8，可带小数）；返回是否成功。"""
        if not 0 <= index < len(self.sky_notes):
            return False
        try:
            height = float(value)
        except (TypeError, ValueError):
            return False
        if not math.isfinite(height):
            return False
        height = max(SKY_MIN_HEIGHT, min(SKY_MAX_HEIGHT, height))
        self.sky_notes[index]["height"] = round(
            height, SKY_HEIGHT_DECIMALS)
        self.update()
        self._commit_history()
        return True

    def adjust_sky_height_with_wheel(self, uid, steps):
        """滚轮调高度：每格 ±0.2；按住左键多选天键时统一调整全部选中天键。"""
        index = self._sky_index_for_uid(uid)
        if index is None or not steps:
            return False
        targets = [index]
        # sky_wheel_target_uid 只在左键按住已选天键时存在；此时若选中了多个
        # 天键，滚轮对整组做同样的 ±0.2×格数 调整（每个键各自限制在 0～8）。
        if (self.sky_wheel_target_uid == uid
                and index in self.selected_sky_notes
                and len(self.selected_sky_notes) > 1):
            targets = sorted(
                target for target in self.selected_sky_notes
                if 0 <= target < len(self.sky_notes))
        delta = steps * SKY_WHEEL_STEP
        changed = False
        for target in targets:
            current = self.sky_notes[target]["height"]
            height = round(max(
                SKY_MIN_HEIGHT,
                min(SKY_MAX_HEIGHT, current + delta)), SKY_HEIGHT_DECIMALS)
            if height != current:
                self.sky_notes[target]["height"] = height
                changed = True
        if changed:
            self.update()
            self._commit_history()
        return True

    def edit_sky_height(self, index):
        """双击天键：可填写 0～8 的任意小数（最多 6 位）。"""
        if not 0 <= index < len(self.sky_notes):
            return
        note = self.sky_notes[index]
        dialog = QDialog(self.window())
        dialog.setWindowTitle(
            ("深蓝键" if note["kind"] == "sky_blue" else "白键") + "高度")
        form = QFormLayout(dialog)
        spin = SkyHeightSpinBox()
        spin.setRange(SKY_MIN_HEIGHT, SKY_MAX_HEIGHT)
        spin.setDecimals(SKY_HEIGHT_DECIMALS)
        spin.setSingleStep(SKY_DIALOG_STEP)
        spin.setValue(note["height"])
        spin.setMinimumWidth(150)
        form.addRow("高度（0～8）", spin)
        hint = QLabel("可直接填写小数，最多 6 位；方向键每次调整 0.1。")
        hint.setWordWrap(True)
        form.addRow(hint)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec():
            current = self._sky_index_for_uid(note["uid"])
            if current is not None:
                self.set_sky_height(current, spin.value())

    def inherited_sky_height(self, start_time):
        """新键继承前一个天键的当前高度。

        前一个按“时间更早优先、同一时刻取最后布置（uid 最大）”寻找；
        已有键只要时间不晚于新键就属于可选范围。没有前键时用默认高度。
        """
        previous = None
        for note in self.sky_notes:
            if note["start"] > start_time + 1e-9:
                continue
            if (previous is None
                    or (note["start"], note["uid"])
                    > (previous["start"], previous["uid"])):
                previous = note
        return (previous["height"] if previous is not None
                else SKY_DEFAULT_HEIGHT)

    def cancel_template(self):
        self.pending_template = None
        self.unsetCursor()
        self.templateHint.emit("")

    def place_template(self, notes, links, time, center=None):
        start = self.snap_time(time)
        if start + max(n["start"] + n["duration"] for n in notes) > self.duration + 1e-9:
            QMessageBox.information(self, "剩余时间不足", "请提前布置或缩短模板首尾间隔。")
            return False
        # 只吸附整组的起始时间，各点的横坐标和时序不能逐个吸附到栅栏与节拍线上。
        xs = [n["x_norm"] for n in notes]
        dx = 0 if center is None else center - (min(xs) + max(xs)) / 2
        dx = max(-min(xs), min(1 - max(xs), dx))
        first = len(self.sky_notes)
        additions = [dict(n, uid=self._new_sky_uid(), template_path=True, start=start + n["start"],
                          x_norm=n["x_norm"] + dx) for n in notes]
        self.sky_notes.extend(additions)
        self.sky_links.update(self._canonical_sky_edge(additions[a]["uid"], additions[b]["uid"])
                              for a, b in links)
        self.selected_notes.clear()
        self.selected_events.clear()
        self.selected_sky_notes = set(range(first, len(self.sky_notes)))
        self.cancel_template()
        self.set_collapsed("sky", False)
        self._raise_track("sky")
        self._commit_history()
        self.update()
        self.viewChanged.emit()
        return True

    def add_sky_note(self, x, y, kind="sky_blue", height=None,
                     commit=True, connect=True):
        """布置天键并继承前键高度；返回新键序号。"""
        if kind not in SKY_NOTE_MODES:
            return None
        center_x = self.snap_x_to_fence(x, "sky")
        interval = self.get_time_interval()
        start_time = self.snap_time(
            self.y_to_time(y, "sky"), latest=self.duration - interval)
        if start_time is None:
            return None
        if height is None:
            height = self.inherited_sky_height(start_time)
        return self._append_sky_note(self.x_to_normalized(center_x, "sky"),
                                     start_time, kind, height, commit, connect)

    def _append_sky_note(self, x_norm, start_time, kind, height, commit, connect):
        new_note = {
            "uid": self._new_sky_uid(),
            "x_norm": x_norm,
            "start": start_time,
            "duration": self.get_time_interval(),
            "kind": kind,
            "height": round(
                max(SKY_MIN_HEIGHT, min(SKY_MAX_HEIGHT, float(height))),
                SKY_HEIGHT_DECIMALS),
        }
        self.sky_notes.append(new_note)
        if connect:
            self._auto_connect_sky_uids([new_note["uid"]])
        self.selected_notes.clear()
        self.selected_events.clear()
        self.selected_sky_notes = {len(self.sky_notes) - 1}
        self.update()
        if commit:
            self._commit_history()
        return len(self.sky_notes) - 1

    @staticmethod
    def _sky_timeline_key(note):
        """时间轴顺序；同一时刻再按 X、uid 排序，保证前后关系唯一。"""
        return (note["start"], note["x_norm"], note["uid"])

    def _sky_auto_slots(self):
        """返回自动线已经占用的（前一个槽位，后一个槽位）键 uid 集合。"""
        previous_used = set()
        next_used = set()
        known = {note["uid"] for note in self.sky_notes}
        for earlier_uid, later_uid in self.sky_auto_edges:
            if earlier_uid in known and later_uid in known:
                # 保存的方向是建立连线时的方向，不随之后的拖动交换。
                next_used.add(earlier_uid)
                previous_used.add(later_uid)
        return previous_used, next_used

    def _auto_connect_sky_uids(self, uids):
        """只为指定键补建自动线，已有自动线不改接。

        每个键的“前一个槽位”和“后一个槽位”各最多用一次；只尝试时间轴上
        紧邻的前一个 / 后一个键，对方相应槽位已占用时停止，不越过它找更远键。
        """
        targets = set(uids)
        if not targets:
            return
        self._sky_draw_pairs = None
        ordered = sorted(self.sky_notes, key=self._sky_timeline_key)
        position = {note["uid"]: index for index, note in enumerate(ordered)}
        previous_used, next_used = self._sky_auto_slots()
        auto_canonical = {
            self._canonical_sky_edge(*edge) for edge in self.sky_auto_edges
        }

        def try_add(earlier, later):
            earlier_uid, later_uid = earlier["uid"], later["uid"]
            if earlier_uid in next_used or later_uid in previous_used:
                return
            # 只允许蓝→白、白→白，按时间轴顺序判断，与落键先后无关。
            if later["kind"] != "sky_white":
                return
            canonical = self._canonical_sky_edge(earlier_uid, later_uid)
            if (canonical in self.sky_blocked_links
                    or canonical in auto_canonical):
                return
            self.sky_auto_edges.add((earlier_uid, later_uid))
            auto_canonical.add(canonical)
            next_used.add(earlier_uid)
            previous_used.add(later_uid)

        for uid in sorted(
                (uid for uid in targets if uid in position),
                key=lambda value: position[value]):
            index = position[uid]
            note = ordered[index]
            if index > 0:
                try_add(ordered[index - 1], note)
            if index + 1 < len(ordered):
                try_add(note, ordered[index + 1])

    def sky_auto_links(self):
        """返回当前已固定的自动连线（规范化 uid 对集合）。"""
        return {
            self._canonical_sky_edge(*edge) for edge in self.sky_auto_edges
        }

    def sky_connection_ids(self):
        """当前可见连线：自动连线去掉已删除项，再并入手动连线。"""
        automatic = self.sky_auto_links() - self.sky_blocked_links
        return automatic | self.sky_links

    def sky_connection_pairs(self):
        """把连接转换成当前 sky_notes 的下标对，供绘制和检查使用。"""
        by_uid = {note["uid"]: index
                  for index, note in enumerate(self.sky_notes)}
        pairs = []
        for first, second in sorted(self.sky_connection_ids()):
            if first in by_uid and second in by_uid:
                pairs.append((by_uid[first], by_uid[second]))
        return pairs

    def add_manual_sky_link(self, source_uid, target_uid,
                            allow_any_source=False):
        """新增手动线：起手至少一端为白键；接力后的发送体可为任意天键。

        每个键可接收、发送多条手动线；同一对键只保留一条（去重）。
        """
        source_index = self._sky_index_for_uid(source_uid)
        target_index = self._sky_index_for_uid(target_uid)
        if (source_index is None or target_index is None
                or source_uid == target_uid
                or (self.sky_notes[source_index]["kind"] != "sky_white"
                    and self.sky_notes[target_index]["kind"] != "sky_white"
                    and not allow_any_source)):
            return False
        edge = self._canonical_sky_edge(source_uid, target_uid)
        if edge in self.sky_links:
            return False
        # 手动重新连接被删除过的同一对键时，撤销那次自动连线屏蔽。
        self.sky_blocked_links.discard(edge)
        self.sky_links.add(edge)
        self.update()
        self._commit_history()
        return True

    def remove_sky_connection(self, source_uid, target_uid):
        """删除两个天键之间当前可见的白线（自动、手动均可）。"""
        if (self._sky_index_for_uid(source_uid) is None
                or self._sky_index_for_uid(target_uid) is None
                or source_uid == target_uid):
            return False
        edge = self._canonical_sky_edge(source_uid, target_uid)
        if edge not in self.sky_connection_ids():
            return False
        self.sky_links.discard(edge)
        for auto_edge in list(self.sky_auto_edges):
            if (self._canonical_sky_edge(*auto_edge) == edge):
                self.sky_auto_edges.discard(auto_edge)
        self.sky_blocked_links.add(edge)
        self.update()
        self._commit_history()
        return True

    def add_short_note(self, x, y, kind="short", commit=True):
        """放置单点音符（绿色短键或黄键）。"""
        center_x = self.snap_x_to_fence(x)
        interval = self.get_time_interval()
        start_time = self.snap_time(
            self.y_to_time(y), latest=self.duration - interval)
        if start_time is None:
            return None
        return self._append_short_note(self.x_to_normalized(center_x),
                                       start_time, kind, commit)

    def _append_short_note(self, x_norm, start_time, kind, commit):
        self.notes.append({
            "x_norm": x_norm,
            "start": start_time,
            "duration": self.get_time_interval(),
            "kind": kind
        })
        self.selected_sky_notes.clear()
        self.selected_events.clear()
        self.selected_notes = {len(self.notes) - 1}
        self.update()
        if commit:
            self._commit_history()
        return len(self.notes) - 1

    def begin_note_paint_stroke(self, point, track, kind):
        if (track == "notes" and kind != "yellow") or (
                track == "sky" and kind != "sky_white"):
            return False
        self.note_paint_stroke = {
            "track": track,
            "kind": kind,
            "last": QPointF(point),
            "visited_rows": set(),
            "indices": [],
            "uids": [],
        }
        # 只记录已有键的“格子”（时间行 + 横向位置），避免在同一格叠键；
        # 同一行的其他格子仍可布置。
        existing = self.notes if track == "notes" else self.sky_notes
        self.note_paint_stroke["occupied_cells"] = {
            (round(note["start"], 9), round(note["x_norm"], 9))
            for note in existing
        }
        if track == "sky":
            # 一笔只排序一次，后续每行用二分查找继承高度，支持反向划动。
            self.note_paint_stroke["timeline"] = sorted(
                (note["start"], note["uid"], note["height"]) for note in existing)
        self._paint_stroke_point(QPointF(point))
        return True

    def _paint_stroke_point(self, point):
        state = self.note_paint_stroke
        if state is None:
            return
        track = state["track"]
        start = self.snap_time(
            self.y_to_time(point.y(), track),
            latest=self.duration - self.get_time_interval())
        if start is None:
            return
        row = round(start, 9)
        if row in state["visited_rows"] or not self.in_chart(point.y(), track):
            return
        item = self.panel_at(point)
        if item is None or item["key"] != track or item["collapsed"]:
            return
        # 同一次按住拖动中，每个时间行只处理一次。
        state["visited_rows"].add(row)
        x = point.x() - self.normal_track_offset() if track == "notes" else point.x()
        x_norm = self.x_to_normalized(self.snap_x_to_fence(x, track), track)
        if (row, round(x_norm, 9)) in state["occupied_cells"]:
            return
        if track == "notes":
            index = self._append_short_note(x_norm, start, state["kind"], commit=False)
        else:
            timeline = state["timeline"]
            pos = bisect_right(timeline, (start + 1e-9, math.inf))
            height = timeline[pos - 1][2] if pos else SKY_DEFAULT_HEIGHT
            index = self._append_sky_note(
                x_norm, start, state["kind"], height, commit=False, connect=False)
            note = self.sky_notes[index]
            insort_right(timeline, (start, note["uid"], note["height"]))
            state["uids"].append(note["uid"])
        state["indices"].append(index)

    def update_note_paint_stroke(self, point):
        state = self.note_paint_stroke
        if state is None:
            return
        point = QPointF(point)
        last = state["last"]
        distance = math.hypot(point.x() - last.x(), point.y() - last.y())
        track = state["track"]
        grid_pixels = (self.get_time_interval() * self.pixels_per_second)
        spacing = max(0.5, min(3.0, self.note_width(track) * 0.4,
                               grid_pixels * 0.4))
        steps = min(10000, max(1, int(math.ceil(distance / spacing))))
        for step in range(1, steps + 1):
            ratio = step / steps
            sample = QPointF(
                last.x() + (point.x() - last.x()) * ratio,
                last.y() + (point.y() - last.y()) * ratio)
            self._paint_stroke_point(sample)
        state["last"] = point

    def finish_note_paint_stroke(self, point=None):
        state = self.note_paint_stroke
        if state is None:
            return
        if point is not None:
            self.update_note_paint_stroke(point)
        self.note_paint_stroke = None
        if state["track"] == "notes":
            self.selected_sky_notes.clear()
            self.selected_events.clear()
            self.selected_notes = set(state["indices"])
        else:
            self._auto_connect_sky_uids(state["uids"])
            self.selected_notes.clear()
            self.selected_events.clear()
            self.selected_sky_notes = set(state["indices"])
        if state["indices"]:
            self.update()
            self._commit_history()

    def apply_selected_sky_heights_by_grid(self, start_height, end_height):
        indices = sorted(
            (index for index in self.selected_sky_notes
             if 0 <= index < len(self.sky_notes)),
            key=lambda index: (
                self.sky_notes[index]["start"],
                self.sky_notes[index]["x_norm"],
                self.sky_notes[index]["uid"]))
        if not indices:
            return 0
        interval = self.get_time_interval()
        offset = self.get_music_offset_seconds()
        grid_indices = {
            index: int(round((self.sky_notes[index]["start"] - offset)
                             / interval))
            for index in indices
        }
        first = min(grid_indices.values())
        last = max(grid_indices.values())
        changed = 0
        for index in indices:
            ratio = ((grid_indices[index] - first) / (last - first)
                     if last > first else 0.0)
            height = max(
                SKY_MIN_HEIGHT,
                min(SKY_MAX_HEIGHT,
                    float(start_height) +
                    (float(end_height) - float(start_height)) * ratio))
            height = round(height, SKY_HEIGHT_DECIMALS)
            if self.sky_notes[index]["height"] != height:
                self.sky_notes[index]["height"] = height
                changed += 1
        if changed:
            self.update()
            self._commit_history()
        return changed

    def start_sky_height_order(self, start_height, end_height):
        indices = sorted(
            index for index in self.selected_sky_notes
            if 0 <= index < len(self.sky_notes))
        if len(indices) < 2:
            return False
        uids = {self.sky_notes[index]["uid"] for index in indices}
        self.sky_height_order = {
            "uids": uids,
            "ordered": [],
            "start": float(start_height),
            "end": float(end_height),
            "gesture": False,
            "last": None,
        }
        self.skyHeightOrderChanged.emit(
            "按住右键，从第一个选中天键依次划过其他选中键，最后松开右键。按 Esc 取消。")
        self.update()
        return True

    def cancel_sky_height_order(self):
        if self.sky_height_order is None:
            return False
        self.sky_height_order = None
        self.skyHeightOrderChanged.emit("")
        self.update()
        return True

    def _collect_sky_height_order_at(self, point):
        state = self.sky_height_order
        if state is None or not state["gesture"]:
            return
        index = self.sky_note_at(point)
        if index is None:
            return
        uid = self.sky_notes[index]["uid"]
        if uid in state["uids"] and uid not in state["ordered"]:
            state["ordered"].append(uid)
            self.update()

    def update_sky_height_order(self, point):
        state = self.sky_height_order
        if state is None or not state["gesture"]:
            return
        point = QPointF(point)
        last = state["last"]
        distance = math.hypot(point.x() - last.x(), point.y() - last.y())
        spacing = max(1.0, min(4.0, self.note_width("sky") * 0.25))
        steps = min(5000, max(1, int(math.ceil(distance / spacing))))
        for step in range(1, steps + 1):
            ratio = step / steps
            sample = QPointF(
                last.x() + (point.x() - last.x()) * ratio,
                last.y() + (point.y() - last.y()) * ratio)
            self._collect_sky_height_order_at(sample)
        state["last"] = point

    def finish_sky_height_order_gesture(self, point):
        state = self.sky_height_order
        if state is None or not state["gesture"]:
            return
        self.update_sky_height_order(point)
        state = self.sky_height_order
        if len(state["ordered"]) != len(state["uids"]):
            state["ordered"] = []
            state["gesture"] = False
            state["last"] = None
            self.skyHeightOrderChanged.emit(
                "顺序未完成。请重新按住右键，从第一个选中天键划到最后一个。按 Esc 取消。")
            self.update()
            return
        uid_to_index = {note["uid"]: index
                        for index, note in enumerate(self.sky_notes)}
        ordered_indices = [uid_to_index[uid] for uid in state["ordered"]
                           if uid in uid_to_index]
        count = len(ordered_indices)
        for position, index in enumerate(ordered_indices):
            ratio = position / (count - 1) if count > 1 else 0.0
            height = state["start"] + (state["end"] - state["start"]) * ratio
            self.sky_notes[index]["height"] = round(
                max(SKY_MIN_HEIGHT, min(SKY_MAX_HEIGHT, height)),
                SKY_HEIGHT_DECIMALS)
        self.sky_height_order = None
        self.skyHeightOrderChanged.emit("")
        self.update()
        self._commit_history()

    def begin_long_note(self, x, y):
        self.selected_sky_notes.clear()
        self.selected_events.clear()
        start_time = self.snap_time(
            self.y_to_time(y), latest=self.duration - self.get_time_interval())
        if start_time is None:
            return
        self.is_creating_long = True
        self.long_x_norm = self.x_to_normalized(self.snap_x_to_fence(x))
        self.long_start_time = start_time
        self.preview_end_time = self.long_start_time + self.get_time_interval()
        self.update()

    def update_long_note_preview(self, y):
        if not self.is_creating_long:
            return
        self.preview_end_time = self.snap_time(
            self.y_to_time(y), latest=self.duration)
        if self.preview_end_time is None:
            self.preview_end_time = self.long_start_time + self.get_time_interval()
        self.update()

    def finish_long_note(self, y):
        if not self.is_creating_long:
            return

        end_time = self.snap_time(self.y_to_time(y), latest=self.duration)
        if end_time is None:
            self.is_creating_long = False
            self.update()
            return
        start_time = min(self.long_start_time, end_time)
        finish_time = max(self.long_start_time, end_time)
        interval = self.get_time_interval()

        if finish_time - start_time < interval:
            finish_time = start_time + interval
        finish_time = min(finish_time, self.duration)
        start_time = min(start_time, finish_time)

        self.notes.append({
            "x_norm": self.long_x_norm,
            "start": start_time,
            "duration": finish_time - start_time,
            "kind": "long"
        })
        self.selected_sky_notes.clear()
        self.selected_events.clear()
        self.selected_notes = {len(self.notes) - 1}
        self.is_creating_long = False
        self.update()
        self._commit_history()

    def delete_selected(self):
        if self.sky_height_order is not None:
            self.cancel_sky_height_order()
        if (not self.selected_notes and not self.selected_events
                and not self.selected_sky_notes):
            return

        self.events = [
            item for index, item in enumerate(self.events)
            if index not in self.selected_events
        ]
        self.selected_events.clear()
        self.clear_note_drag_state()
        self.sky_link_drag = None
        self._sky_hover_index = None
        removed_sky_uids = {
            self.sky_notes[index]["uid"]
            for index in self.selected_sky_notes
            if 0 <= index < len(self.sky_notes)
        }
        if removed_sky_uids:
            self.sky_notes = [
                note for note in self.sky_notes
                if note["uid"] not in removed_sky_uids
            ]
            self.sky_links = {
                edge for edge in self.sky_links
                if edge[0] not in removed_sky_uids
                and edge[1] not in removed_sky_uids
            }
            self.sky_blocked_links = {
                edge for edge in self.sky_blocked_links
                if edge[0] not in removed_sky_uids
                and edge[1] not in removed_sky_uids
            }
            self.sky_auto_edges = {
                edge for edge in self.sky_auto_edges
                if edge[0] not in removed_sky_uids
                and edge[1] not in removed_sky_uids
            }
            if self.sky_wheel_target_uid in removed_sky_uids:
                self.sky_wheel_target_uid = None
            if self.sky_fresh_uid in removed_sky_uids:
                self.sky_fresh_uid = None
        self.selected_sky_notes.clear()
        self.notes = [
            note for index, note in enumerate(self.notes)
            if index not in self.selected_notes
        ]
        self.selected_notes.clear()
        self.update()
        self._commit_history()
        self.viewChanged.emit()

    def mirror_selected_notes(self, *, duplicate=False):
        """按判定时的轨道中线翻转。复制时只选中新键，连线在副本内部重建。"""
        count = 0
        uid_map = {}
        first_note, first_sky = len(self.notes), len(self.sky_notes)
        for notes, selected in ((self.notes, self.selected_notes),
                                (self.sky_notes, self.selected_sky_notes)):
            original_size = len(notes)
            for index in sorted(selected):
                if not 0 <= index < original_size:
                    continue
                note = notes[index]
                if duplicate:
                    note = copy.deepcopy(note)
                    if notes is self.sky_notes:
                        old_uid = note["uid"]
                        note["uid"] = self._new_sky_uid()
                        uid_map[old_uid] = note["uid"]
                    notes.append(note)
                offset = 0.0
                if notes is self.notes:
                    # 转动后的落点为 x + offset。镜像后再减去位移，写回拓展轨道坐标。
                    angle = self.value_at("rotate", note["start"])
                    offset = normal_track_pan_dx(angle, 1.0)
                note["x_norm"] = 1.0 - 2.0 * offset - note["x_norm"]
                count += 1
        if duplicate and count:
            # 不调用自动接线，防止同一时刻的原键和副本互相串线。
            if uid_map:
                for edges in (self.sky_links, self.sky_blocked_links, self.sky_auto_edges):
                    mapped = {(uid_map[a], uid_map[b]) for a, b in edges
                              if a in uid_map and b in uid_map}
                    if edges is not self.sky_auto_edges:
                        mapped = {self._canonical_sky_edge(a, b) for a, b in mapped}
                    edges.update(mapped)
            self.selected_notes = set(range(first_note, len(self.notes)))
            self.selected_sky_notes = set(range(first_sky, len(self.sky_notes)))
            self.selected_events.clear()
        if count:
            self._commit_history()
            self.update()
        return count

    def convert_selected_notes(self, kind):
        """Convert selected regular notes to short or yellow one-grid notes."""
        if kind not in ("short", "yellow"):
            return 0
        selected = [index for index in sorted(self.selected_notes)
                    if 0 <= index < len(self.notes)]
        if not selected:
            return 0

        interval = self.get_time_interval()
        changed = False
        converted = 0
        for index in selected:
            note = self.notes[index]
            duration = min(interval, self.duration - note["start"])
            if duration <= 0.0:
                continue
            converted += 1
            if note["kind"] != kind or note["duration"] != duration:
                note["kind"] = kind
                note["duration"] = duration
                changed = True
        if changed:
            self.update()
            self._commit_history()
        return converted

    def copy_selected(self):
        sky_copied = [copy.deepcopy(self.sky_notes[index])
                      for index in sorted(self.selected_sky_notes)]
        copied_uids = {note["uid"] for note in sky_copied}
        return {
            "notes": [copy.deepcopy(self.notes[index])
                      for index in sorted(self.selected_notes)],
            "events": [copy.deepcopy(self.events[index])
                       for index in sorted(self.selected_events)],
            "sky_notes": sky_copied,
            "sky_links": [
                list(edge) for edge in sorted(self.sky_links)
                if edge[0] in copied_uids and edge[1] in copied_uids
            ],
            "sky_blocked_links": [
                list(edge) for edge in sorted(self.sky_blocked_links)
                if edge[0] in copied_uids and edge[1] in copied_uids
            ],
            "sky_auto_links": [
                list(edge) for edge in sorted(self.sky_auto_edges)
                if edge[0] in copied_uids and edge[1] in copied_uids
            ],
        }

    def paste_notes(self, copied):
        """整组选区只对齐一次绿线，保持跨轨道的时间差和天键连线。"""
        tracks = (
            ("notes", self.notes, self.selected_notes),
            ("sky_notes", self.sky_notes, self.selected_sky_notes),
            ("events", self.events, self.selected_events),
        )
        earliest = min((item["start"] for kind, _, _ in tracks
                        for item in copied.get(kind, [])), default=None)
        if earliest is None:
            return 0
        offset = self.next_grid_time(self.play_position) - earliest
        skipped = 0
        uid_map = {}
        new_uids = []
        for kind, items, selected in tracks:
            selected.clear()
            for source in copied.get(kind, []):
                item = copy.deepcopy(source)
                item["start"] += offset
                end = item["start"] + item["duration"]
                overlaps = kind == "events" and any(
                    other["lane"] == item["lane"]
                    and item["start"] < other["start"] + other["duration"] - 1e-9
                    and end > other["start"] + 1e-9
                    for other in self.events)
                if end > self.duration + 1e-9 or overlaps:
                    skipped += 1
                    continue
                if kind == "sky_notes":
                    item["uid"] = self._new_sky_uid()
                    new_uids.append(item["uid"])
                    if "uid" in source:
                        uid_map[source["uid"]] = item["uid"]
                items.append(item)
                selected.add(len(items) - 1)

        if new_uids:
            for field, destination in (
                    ("sky_links", self.sky_links),
                    ("sky_blocked_links", self.sky_blocked_links),
                    ("sky_auto_links", self.sky_auto_edges)):
                for pair in copied.get(field, []):
                    if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                        continue
                    first, second = pair
                    if first not in uid_map or second not in uid_map or first == second:
                        continue
                    edge = (uid_map[first], uid_map[second])
                    # 自动线保留时间方向，手动线与屏蔽记录按 UID 排序。
                    if field != "sky_auto_links":
                        edge = self._canonical_sky_edge(*edge)
                    destination.add(edge)
            # 手动连线优先于同对的删除屏蔽。
            self.sky_blocked_links -= self.sky_links
            self.sky_auto_edges = {
                edge for edge in self.sky_auto_edges
                if self._canonical_sky_edge(*edge)
                not in self.sky_blocked_links
            }
            # 粘贴进来的键已带上复制的自动线，再为仍有空槽位的新键连接邻居。
            self._auto_connect_sky_uids(new_uids)

        self.update()
        self.viewChanged.emit()
        self._commit_history()
        return skipped

    # ----------------------------
    # 撤回 / 取消撤回（编辑历史）
    # ----------------------------

    def history_snapshot(self, previous=None):
        """只保存可编辑内容。历史记录之间共享未变的行，绝不与编辑中的字典共享。"""
        def snapshot_rows(key, rows):
            if previous is None:
                return copy.deepcopy(rows)
            old = previous[key]
            return [
                old[i] if i < len(old) and row == old[i] else copy.deepcopy(row)
                for i, row in enumerate(rows)
            ]

        return {
            "notes": snapshot_rows("notes", self.notes),
            "events": snapshot_rows("events", self.events),
            "sky_notes": snapshot_rows("sky_notes", self.sky_notes),
            "sky_links": sorted(self.sky_links),
            "sky_blocked_links": sorted(self.sky_blocked_links),
            "sky_auto_edges": sorted(self.sky_auto_edges),
            "next_sky_uid": self._next_sky_uid,
        }

    def reset_history(self):
        """打开/切换项目后清空历史，以当前谱面作为新的基准。"""
        self._sky_draw_pairs = None
        self.undo_stack.clear()
        self.redo_stack.clear()
        self._history_state = self.history_snapshot()
        self.historyChanged.emit()

    def can_undo(self):
        return bool(self.undo_stack)

    def can_redo(self):
        return bool(self.redo_stack)

    @staticmethod
    def changed_note_count(old_state, new_state):
        """按音符内容对比两次快照，统计本次实际改动的常规键+天键数量。"""
        def signature(note):
            # 常规字段都是数值和字符串。兼容旧谱面可能携带的嵌套字段。
            try:
                return frozenset(note.items())
            except TypeError:
                return json.dumps(note, sort_keys=True, ensure_ascii=False)

        # 跳过复用的行。其余按内容计数，删除导致的下标变化和重复键均不多计。
        before, after = Counter(), Counter()
        for key in ("notes", "sky_notes"):
            for old, new in zip_longest(old_state.get(key, ()), new_state.get(key, ())):
                if old is new:
                    continue
                if old is not None:
                    before[signature(old)] += 1
                if new is not None:
                    after[signature(new)] += 1
        removed = sum((before - after).values())
        added = sum((after - before).values())
        return max(removed, added)

    def _commit_history(self):
        """在一次完整编辑动作结束后调用；有实际变化才记一步。"""
        current = self.history_snapshot(self._history_state)
        if current == self._history_state:
            return False
        self._sky_draw_pairs = None
        previous = self._history_state
        changed_notes = self.changed_note_count(previous, current)
        self.undo_stack.append(previous)
        if len(self.undo_stack) > UNDO_LIMIT:
            del self.undo_stack[:len(self.undo_stack) - UNDO_LIMIT]
        self._history_state = current
        self.redo_stack.clear()
        self.historyChanged.emit()
        if changed_notes > 0:
            self.editCommitted.emit(changed_notes)
        return True

    def undo(self):
        """撤回刚刚的编辑动作；返回是否确实撤回了一步。"""
        if not self.undo_stack:
            return False
        current = self.history_snapshot(self._history_state)
        state = self.undo_stack.pop()
        self.redo_stack.append(current)
        self._restore_history_snapshot(state)
        self._history_state = state
        self.historyChanged.emit()
        return True

    def redo(self):
        """取消上一次撤回（重做）；返回是否确实恢复了一步。"""
        if not self.redo_stack:
            return False
        current = self.history_snapshot(self._history_state)
        state = self.redo_stack.pop()
        self.undo_stack.append(current)
        self._restore_history_snapshot(state)
        self._history_state = state
        self.historyChanged.emit()
        return True

    def _restore_history_snapshot(self, state):
        self._sky_draw_pairs = None
        if self.note_paint_stroke is not None:
            self.note_paint_stroke = None
        if self.sky_height_order is not None:
            self.cancel_sky_height_order()
        self.clear_note_drag_state()
        self.is_creating_long = False
        self.resize_state = None
        self.is_dragging_playhead = False
        self.sky_link_drag = None
        self.sky_wheel_target_uid = None
        self._sky_hover_index = None
        self.sky_fresh_uid = None
        self.sky_height_wheel_remainder = 0
        self.selection_start = None
        self.selection_rect = None
        self.selection_key = None
        self.notes = copy.deepcopy(state["notes"])
        self.events = copy.deepcopy(state["events"])
        self.sky_notes = copy.deepcopy(state["sky_notes"])
        self.sky_links = {tuple(edge) for edge in state["sky_links"]}
        self.sky_blocked_links = {
            tuple(edge) for edge in state["sky_blocked_links"]}
        self.sky_auto_edges = {
            tuple(edge) for edge in state["sky_auto_edges"]}
        self._next_sky_uid = int(state["next_sky_uid"])
        self.selected_notes.clear()
        self.selected_sky_notes.clear()
        self.selected_events.clear()
        self.update()
        self.viewChanged.emit()

    # ----------------------------
    # 绘制
    # ----------------------------

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), self.canvas_outer_color)
        panels = self.layout_panels()
        for item in panels:
            painter.save()
            painter.setClipRect(item["rect"])
            self._paint_panel(painter, item)
            painter.restore()
        # 秒数 / 节拍量表固定在常规轨道外框之外，不随旋转内容平移。
        self._paint_normal_rulers(painter)

        # ---- 所有面板之上：绿线三角拖柄、框选、拖拽反馈 ----
        painter.setFont(QFont("Arial", 9))
        notes = self.notes_rect()
        line_y = self.judgment_line_y("notes")
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawPolygon(QPolygonF([
            QPointF(notes.right(), line_y),
            QPointF(notes.right() + HANDLE_WIDTH, line_y - HANDLE_HALF_HEIGHT),
            QPointF(notes.right() + HANDLE_WIDTH, line_y + HANDLE_HALF_HEIGHT),
        ]))
        if self.selection_rect is not None:
            painter.setPen(QPen(QColor("#F4D35E"), 1, Qt.PenStyle.DashLine))
            painter.setBrush(QColor(244, 211, 94, 35))
            painter.drawRect(self.selection_rect)
        if self.corner_resize is not None:
            active = self.panel_rect(self.corner_resize["key"]).adjusted(
                1.5, 1.5, -1.5, -1.5)
            painter.setPen(QPen(QColor("#78A6E8"), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(active)
        if self.header_press is not None and self.header_press["active"]:
            self._paint_header_drag_feedback(painter)

    def _paint_panel(self, painter, item):
        rect = item["rect"]
        key = item["key"]
        if item["collapsed"]:
            painter.fillRect(rect, self.canvas_collapsed_color)
        else:
            painter.fillRect(rect, self.background_color)
        painter.setFont(QFont("Arial", 9))
        if not item["collapsed"]:
            if key == "notes":
                self._paint_notes_body(painter, item)
            elif key == "sky":
                self._paint_sky_body(painter, item)
            else:
                self._paint_events_body(painter, item)
        # 绿线（判定线）：每条轨道按自己的时间轴画在面板内
        line_y = self.judgment_line_y(key)
        pen = QPen(self.judgment_color, self.judgment_line_width)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        painter.setPen(pen)
        painter.drawLine(QPointF(rect.left(), line_y),
                         QPointF(rect.right(), line_y))
        self._paint_panel_header(painter, item)
        painter.setPen(QPen(self.canvas_border_color, 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))
        if not item["collapsed"]:
            self._paint_corner_grip(painter, item)

    def _paint_time_grid(self, painter, item, with_labels):
        key = item["key"]
        rect = item["rect"]
        # 缩小时只画能分辨的细分线。步长必须整除每拍份数，确保每条整拍线都在。
        # 仅影响画线，吸附、快速布键、天键高度计算继续使用完整细分。
        spacing = self.get_time_interval() * self.pixels_per_second
        group = {16: 4, 32: 4, 64: 4, 12: 3, 24: 3, 48: 3}.get(self.subdivision)
        step = 1
        # 三连分组不能隔两格画，否则第 3、9 等分组线会消失。缩小时先保留分组线。
        while step < self.subdivision and (
                step * spacing < 2.0 or self.subdivision % step
                or (group and group % step and step % group)):
            step += 1
        grid_lines = self.grid_times_in_range(
            self.raw_time(rect.bottom() + 20, key),
            self.raw_time(rect.top() - 20, key), step)
        grid_pen = QPen(self.grid_color, 0.55)
        group_color = QColor(self.beat_color)
        group_color.setAlpha(210)
        group_pen = QPen(group_color, 1.25)
        beat_pen = QPen(self.beat_color, 1.9 if group else 1.0)
        line_y = self.judgment_line_y(key)
        for i, time_value in grid_lines:
            y = line_y - (time_value - self.play_position) * self.pixels_per_second
            is_beat = (i % self.subdivision == 0)
            is_group = group and i % group == 0
            painter.setPen(beat_pen if is_beat else group_pen if is_group else grid_pen)
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            if is_beat and with_labels:
                painter.setPen(self.canvas_text_color)
                painter.drawText(
                    QRectF(rect.left() + 5, y - 14, 70, 12),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    f"{time_value:.2f}s"
                )
                painter.drawText(
                    QRectF(rect.right() - 76, y - 14, 70, 12),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{i // self.subdivision}拍"
                )

    def normal_fence_screen_positions(self):
        """当前旋转位移下，常规轨道外框内可见的延伸栅栏屏幕 x 坐标。"""
        rect = self.notes_rect()
        width = rect.width()
        step = width / float(self.fence_count + 1)
        if step <= 0 or self.collapsed["notes"]:
            return []
        offset = self.normal_track_offset()
        result = []
        for i in range(1, self.fence_count + 1):
            fence_offset = i * step
            first_tile = int(
                math.floor((-offset - fence_offset) / width)) + 1
            last_tile = int(math.ceil(
                (width - offset - fence_offset) / width)) - 1
            for tile in range(first_tile, last_tile + 1):
                x = rect.left() + offset + fence_offset + tile * width
                if rect.left() + 0.5 < x < rect.right() - 0.5:
                    result.append(x)
        return sorted(result)

    def _paint_normal_rulers(self, painter):
        """常规轨道外侧的秒数（左）与节拍数（右）固定量表。"""
        if self.collapsed["notes"]:
            return
        rect = self.notes_rect()
        grid_lines = self.grid_times_in_range(
            self.raw_time(rect.bottom() + 20, "notes"),
            self.raw_time(rect.top() - 20, "notes"), self.subdivision)
        painter.save()
        painter.setFont(QFont("Arial", 9))
        painter.setPen(self.canvas_text_color)
        control_rect = QRectF(self.subdivision_control.geometry())
        for i, time_value in grid_lines:
            y = self.time_to_y(time_value, "notes")
            label_top = y - 14.0
            if (label_top < rect.top() - 0.01
                    or label_top + 12.0 > rect.bottom() + 0.01):
                continue
            painter.drawText(
                QRectF(rect.left() - 54.0, label_top, 48.0, 12.0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{time_value:.2f}s")
            beat_rect = QRectF(rect.right() + 5.0, label_top, TRACK_GAP - 8.0, 12.0)
            if not beat_rect.intersects(control_rect):
                painter.drawText(
                    beat_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    f"{i // self.subdivision}拍")
        painter.restore()

    def _paint_notes_body(self, painter, item):
        """没有横向边界的常规轨道：网格/栅栏持续延伸，只有音符随旋转平移。"""
        rect = item["rect"]
        offset = self.normal_track_offset()
        # 水平时间网格无限延伸，始终铺满外框；量表已移到外框之外。
        self._paint_time_grid(painter, item, False)

        # 栅栏按“一个框宽”为周期向左右无限延伸；每个周期内部保持原有
        # N 条等距栅栏，边框位置不额外画栅栏。外框只裁切显示。
        painter.setPen(QPen(self.fence_color, 1, Qt.PenStyle.DashLine))
        for x in self.normal_fence_screen_positions():
            painter.drawLine(
                QPointF(x, rect.top()), QPointF(x, rect.bottom()))

        # 实际音符随旋转平移；拓展出来的背景网格/栅栏没有额外复制的音符。
        painter.save()
        painter.translate(offset, 0.0)
        for index, note in self._items_in_band(
                self.notes, "notes", rect.top() + self.ruler_height, rect.bottom()):
            note_rect = self.get_note_draw_rect(note)
            if (note_rect.bottom() < rect.top() + self.ruler_height
                    or note_rect.top() > rect.bottom()):
                continue
            color = {
                "short": self.short_color,
                "long": self.long_color,
                "yellow": self.yellow_color,
            }[note["kind"]]
            if index in self.selected_notes:
                color = self.selected_color
            painter.setPen(QPen(color.lighter(125), 1))
            painter.setBrush(QBrush(color))
            painter.drawRoundedRect(note_rect, 3, 3)
            painter.setPen(QPen(QColor("#FFFFFF"), 1))
            cx = note_rect.center().x()
            painter.drawLine(QPointF(cx, note_rect.top()),
                             QPointF(cx, note_rect.bottom()))
        if self.is_creating_long:
            interval = self.get_time_interval()
            start_time = min(self.long_start_time, self.preview_end_time)
            end_time = max(self.long_start_time, self.preview_end_time)
            preview_note = {
                "x_norm": self.long_x_norm,
                "start": start_time,
                "duration": max(interval, end_time - start_time),
                "kind": "long"
            }
            painter.setPen(QPen(QColor("#8CC7FF"), 1, Qt.PenStyle.DashLine))
            painter.setBrush(QColor(87, 155, 235, 100))
            painter.drawRoundedRect(self.get_note_rect(preview_note), 3, 3)
        painter.restore()

    def _sky_centre(self, note):
        return self.get_note_rect(note, "sky").center()

    def _sky_link_pen(self, note_a, point_a, note_b, point_b,
                      width=SKY_LINE_WIDTH):
        """细白线：颜色始终为白，透明度从时间较早一端渐变到较晚一端。"""
        order_a = (note_a["start"], note_a["x_norm"], note_a["uid"])
        order_b = (note_b["start"], note_b["x_norm"], note_b["uid"])
        if order_a > order_b:
            note_a, note_b = note_b, note_a
            point_a, point_b = point_b, point_a
        front_alpha = sky_height_alpha(note_a["height"])
        back_alpha = sky_height_alpha(note_b["height"])
        gradient = QLinearGradient(point_a, point_b)
        gradient.setColorAt(0.0, QColor(
            255, 255, 255, int(round(front_alpha * 255))))
        gradient.setColorAt(1.0, QColor(
            255, 255, 255, int(round(back_alpha * 255))))
        pen = QPen(QBrush(gradient), width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        return pen

    def _paint_sky_links(self, painter, rect):
        # 只缓存连接关系。拖动、滚动、缩放时仍用本帧的坐标和高度。
        if self._sky_draw_pairs is None:
            self._sky_draw_pairs = self.sky_connection_pairs()
        # 只跳过两端都在视口同一侧的连线，两端在上下屏外的跨屏线仍需画出。
        earliest = self.raw_time(rect.bottom() + SKY_LINE_WIDTH, "sky")
        latest = self.raw_time(rect.top() - SKY_LINE_WIDTH - MIN_ITEM_HEIGHT, "sky")
        centres = {}
        for first, second in self._sky_draw_pairs:
            note_a = self.sky_notes[first]
            note_b = self.sky_notes[second]
            if (note_a["start"] > latest and note_b["start"] > latest
                    or note_a["start"] + note_a["duration"] < earliest
                    and note_b["start"] + note_b["duration"] < earliest):
                continue
            if first not in centres:
                centres[first] = self._sky_centre(note_a)
            if second not in centres:
                centres[second] = self._sky_centre(note_b)
            point_a = centres[first]
            point_b = centres[second]
            if (point_a - point_b).manhattanLength() < 0.01:
                continue
            painter.setPen(self._sky_link_pen(
                note_a, point_a, note_b, point_b))
            painter.drawLine(point_a, point_b)

    def _paint_sky_body(self, painter, item):
        rect = item["rect"]
        self._paint_time_grid(painter, item, True)
        painter.setPen(QPen(self.fence_color, 1, Qt.PenStyle.DashLine))
        for x in self.fence_x_positions("sky"):
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_sky_links(painter, rect)
        painter.restore()

        visible_rects = {}
        for index, note in self._items_in_band(
                self.sky_notes, "sky", rect.top() + self.ruler_height, rect.bottom()):
            note_rect = self.get_note_rect(note, "sky")
            if (note_rect.bottom() < rect.top() + self.ruler_height
                    or note_rect.top() > rect.bottom()):
                continue
            visible_rects[index] = note_rect
            base = (SKY_BLUE_COLOR if note["kind"] == "sky_blue"
                    else SKY_WHITE_COLOR)
            alpha = sky_height_alpha(note["height"])
            fill = QColor(base)
            fill.setAlphaF(alpha)
            border = base.lighter(138)
            border.setAlphaF(alpha)
            painter.setPen(QPen(border, 1.2))
            painter.setBrush(QBrush(fill))
            # 整个键的填充（含内部标记和键本身的描边）都随高度变透明。
            painter.drawRoundedRect(note_rect, 4, 4)
            marker = QColor("#FFFFFF")
            marker.setAlphaF(alpha)
            painter.setPen(QPen(marker, 1.0))
            cx = note_rect.center().x()
            painter.drawLine(QPointF(cx, note_rect.top()),
                             QPointF(cx, note_rect.bottom()))
            if index in self.selected_sky_notes:
                # 选中不改写深蓝 / 白色，也不改变真实不透明度，只叠加亮边框。
                selected_pen = QPen(self.selected_color, 2.0)
                selected_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                painter.setPen(selected_pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(
                    note_rect.adjusted(-1.5, -1.5, 1.5, 1.5), 5.0, 5.0)

        self._paint_sky_height_badges(painter, item, visible_rects)
        if self.sky_link_drag is not None:
            self._paint_sky_link_preview(painter, item)

    def _paint_sky_height_badges(self, painter, item, visible_rects):
        if not (self.selected_sky_notes or self._sky_hover_index is not None
                or self.sky_height_order is not None):
            return
        order_numbers = {}
        if self.sky_height_order is not None:
            order_numbers = {
                uid: number for number, uid in enumerate(
                    self.sky_height_order["ordered"], start=1)}
        panel_rect = item["rect"]
        old_font = painter.font()
        badge_font = QFont("Microsoft YaHei", 8)
        metrics = QFontMetrics(badge_font)
        for index, note_rect in visible_rects.items():
            note = self.sky_notes[index]
            if (index not in self.selected_sky_notes
                    and index != self._sky_hover_index
                    and note["uid"] not in order_numbers):
                continue
            text = f"高度 {format_sky_height(note['height'])}"
            badge_w = metrics.horizontalAdvance(text) + 14.0
            badge_h = 20.0
            x = note_rect.right() + 6.0
            if x + badge_w > panel_rect.right() - 4.0:
                x = note_rect.left() - 6.0 - badge_w
            x = max(panel_rect.left() + 4.0,
                    min(panel_rect.right() - badge_w - 4.0, x))
            badge = QRectF(x, note_rect.center().y() - badge_h / 2.0,
                           badge_w, badge_h)
            painter.save()
            painter.setFont(badge_font)
            painter.setPen(QPen(QColor("#8FA6C5"), 1.0))
            painter.setBrush(QColor(34, 43, 59, 242))
            painter.drawRoundedRect(badge, 4, 4)
            painter.setPen(QColor("#EAF1FB"))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)
            painter.restore()
            number = order_numbers.get(note["uid"])
            if number is not None:
                number_text = str(number)
                number_font = QFont("Microsoft YaHei", 9, QFont.Weight.Bold)
                number_metrics = QFontMetrics(number_font)
                number_w = max(22.0, number_metrics.horizontalAdvance(
                    number_text) + 10.0)
                number_h = 20.0
                number_badge = QRectF(
                    note_rect.left() + 2.0,
                    max(panel_rect.top() + self.ruler_height + 2.0,
                        min(panel_rect.bottom() - number_h - 2.0,
                            note_rect.top() + 2.0)),
                    number_w, number_h)
                painter.save()
                painter.setFont(number_font)
                painter.setPen(QPen(QColor("#FDE68A"), 1.0))
                painter.setBrush(QColor(46, 36, 16, 238))
                painter.drawRoundedRect(number_badge, 5, 5)
                painter.setPen(QColor("#FFF7D6"))
                painter.drawText(
                    number_badge, Qt.AlignmentFlag.AlignCenter, number_text)
                painter.restore()
        painter.setFont(old_font)

    def _paint_sky_link_preview(self, painter, item):
        state = self.sky_link_drag
        if state is None:
            return
        source_index = self._sky_index_for_uid(state.get("source_uid"))
        if source_index is None:
            return
        source = self.sky_notes[source_index]
        start = self._sky_centre(source)
        target_index = self._sky_index_for_uid(state.get("target_uid"))
        action = state.get("action")
        ring_color = SKY_LINK_PREVIEW_COLOR
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if (target_index is not None and target_index != source_index
                and action == "remove"):
            target = self.sky_notes[target_index]
            end = self._sky_centre(target)
            remove_pen = QPen(SKY_LINK_REMOVE_COLOR, 2.4)
            remove_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(remove_pen)
            painter.drawLine(start, end)
            midpoint = (start + end) / 2.0
            for dx, dy in ((-1, -1), (-1, 1)):
                painter.drawLine(
                    midpoint + QPointF(dx * 5.0, dy * 5.0),
                    midpoint - QPointF(dx * 5.0, dy * 5.0))
            target_rect = self.get_note_rect(target, "sky").adjusted(
                -3.0, -3.0, 3.0, 3.0)
            painter.setPen(QPen(SKY_LINK_REMOVE_COLOR, 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(target_rect, 6, 6)
            ring_color = SKY_LINK_REMOVE_COLOR
        elif (target_index is not None and target_index != source_index
              and action == "add"):
            target = self.sky_notes[target_index]
            end = self._sky_centre(target)
            painter.setPen(self._sky_link_pen(
                source, start, target, end, width=2.0))
            painter.drawLine(start, end)
            target_rect = self.get_note_rect(target, "sky").adjusted(
                -3.0, -3.0, 3.0, 3.0)
            painter.setPen(QPen(SKY_LINK_PREVIEW_COLOR, 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(target_rect, 6, 6)
        else:
            end = QPointF(state.get("pos", start))
            preview = QColor("#FFFFFF")
            preview.setAlpha(200)
            pen = QPen(preview, 1.5, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawLine(start, end)
        # 起点环：金色表示可添加/选择，红色表示当前是对端删除手势。
        painter.setPen(QPen(ring_color, 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(start, 8.0, 8.0)
        painter.restore()

    def _paint_events_body(self, painter, item):
        rect = item["rect"]
        self._paint_time_grid(
            painter, item,
            self.collapsed["notes"] and self.collapsed["sky"])
        painter.setPen(QPen(self.fence_color, 1))
        for lane_index in range(1, len(EVENT_LANES)):
            divider = self.lane_rect(lane_index).left()
            painter.drawLine(QPointF(divider, rect.top()),
                             QPointF(divider, rect.bottom()))
        for index, data in self._items_in_band(
                self.events, "events", rect.top() - 2, rect.bottom() + 2):
            color = (self.selected_color if index in self.selected_events
                     else self.event_color)
            painter.setPen(QPen(color.lighter(130), 1))
            painter.setBrush(color)
            event_rect = self.get_event_rect(data)
            painter.drawRoundedRect(event_rect, 3, 3)
            # 隐藏坐标系：横向为数值，纵向为时间（下起上止）。
            low, high = EVENT_RANGES[data["lane"]]
            x_start, x_end = (
                event_rect.left() + (data[key] - low) / (high - low)
                * event_rect.width()
                for key in ("start_value", "end_value"))
            painter.setPen(QPen(QColor("#FFFFFF"), 1.5))
            if data.get("easing") == "custom":
                draw_custom_curve(painter, event_rect, (low, high), data["start_value"],
                                  data["end_value"], easing.control_points(data))
            else:
                draw_curve(painter, data.get("easing"), QPointF(x_start, event_rect.bottom()),
                           QPointF(x_end, event_rect.top()))
            if event_rect.height() >= 26:
                # 数值放到各自端点的另一侧，避免白线穿过数字。
                text_box = event_rect.adjusted(3, 1, -3, -1)
                for x, key, edge in ((x_end, "end_value", Qt.AlignmentFlag.AlignTop),
                                     (x_start, "start_value", Qt.AlignmentFlag.AlignBottom)):
                    side = (Qt.AlignmentFlag.AlignRight if x < text_box.center().x()
                            else Qt.AlignmentFlag.AlignLeft)
                    painter.drawText(text_box, side | edge, f"{data[key]:g}")

    def _paint_panel_header(self, painter, item):
        rect = item["rect"]
        key = item["key"]
        left = rect.left()
        top = rect.top()
        width = rect.width()
        painter.fillRect(QRectF(left, top, width, self.ruler_height),
                         self.canvas_header_color)
        self._paint_toggle(painter, self.toggle_rect(key),
                           collapsed=item["collapsed"])
        half_ruler = self.ruler_height / 2.0
        if item["collapsed"]:
            painter.setPen(self.canvas_text_color)
            start_y = top + self.ruler_height + 12
            for row, char in enumerate(TRACK_TITLES[key]):
                painter.drawText(
                    QRectF(left, start_y + row * 17.0, width, 17.0),
                    Qt.AlignmentFlag.AlignCenter, char)
            return
        painter.setPen(self.canvas_label_color)
        if key in ("notes", "sky"):
            text = (f"{TRACK_TITLES[key]} · 谱面时间："
                    f"0.00s — {self.duration:.2f}s")
            area = QRectF(left + 8, top, max(10.0, width - 44),
                          self.ruler_height)
            control = QRectF(self.subdivision_control.geometry())
            if area.intersects(control):
                area.setRight(max(area.left(), control.left() - 4))
            metrics = QFontMetrics(painter.font())
            painter.drawText(
                area,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                metrics.elidedText(text, Qt.TextElideMode.ElideRight,
                                   int(area.width())))
        elif key == "events":
            painter.drawText(QRectF(left, top, width, half_ruler),
                             Qt.AlignmentFlag.AlignCenter, "事件轨道")
            for lane_index, (_, title) in enumerate(EVENT_LANES):
                lane = self.lane_rect(lane_index)
                painter.drawText(
                    QRectF(lane.left(), top + half_ruler, lane.width(),
                           half_ruler),
                    Qt.AlignmentFlag.AlignCenter, title)

    def _paint_corner_grip(self, painter, item):
        grip = self.corner_grip_rect(item["key"])
        painter.save()
        painter.setPen(QPen(self.canvas_border_color, 1.4))
        x2 = grip.right() - 3.0
        y2 = grip.bottom() - 3.0
        for offset in (0.0, 4.0, 8.0):
            painter.drawLine(QPointF(x2 - offset, y2),
                             QPointF(x2, y2 - offset))
        painter.restore()

    def _paint_toggle(self, painter, rect, collapsed):
        """表头上的折叠 / 展开小按钮。"""
        painter.save()
        painter.setPen(QPen(self.toggle_border_color, 1))
        painter.setBrush(self.toggle_fill_color)
        painter.drawRoundedRect(rect, 4, 4)
        cx, cy = rect.center().x(), rect.center().y()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.toggle_icon_color)
        if collapsed:
            points = [QPointF(cx - 2.5, cy - 4.5), QPointF(cx + 3.0, cy),
                      QPointF(cx - 2.5, cy + 4.5)]
        else:
            points = [QPointF(cx + 2.5, cy - 4.5), QPointF(cx - 3.0, cy),
                      QPointF(cx + 2.5, cy + 4.5)]
        painter.drawPolygon(QPolygonF(points))
        painter.restore()

    def _paint_header_drag_feedback(self, painter):
        painter.save()
        state = self.header_press
        # 跟随指针的“拖动中”标签（轨道本身已经跟着指针在移动）
        pos = self.header_drag_pos or state["start"]
        text = f"拖动「{TRACK_TITLES[state['key']]}」· 松开放置"
        chip_width = max(
            112.0,
            QFontMetrics(painter.font()).horizontalAdvance(text) + 28.0)
        chip = QRectF(pos.x() + 16, pos.y() + 22, chip_width, 30)
        chip.moveLeft(max(4.0, min(self.width() - chip.width() - 4, chip.left())))
        chip.moveTop(max(4.0, min(self.height() - chip.height() - 4, chip.top())))
        painter.setPen(QPen(QColor("#9FC2F5"), 1))
        painter.setBrush(QColor(63, 92, 133, 240))
        painter.drawRoundedRect(chip, 6, 6)
        painter.setPen(QColor("#F3F6FA"))
        painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    # ----------------------------
    # 鼠标交互
    # ----------------------------

    def _update_sky_hover(self, point):
        index = None
        item = self.panel_at(point)
        if (item is not None and item["key"] == "sky"
                and not item["collapsed"]
                and point.y() - item["top"] >= self.ruler_height):
            index = self.sky_note_at(point)
        if index != self._sky_hover_index:
            self._sky_hover_index = index
            self.update()

    def _sky_fresh_hit(self, point):
        """刚布置的键命中检测（带少量边缘容差，避免点击底边时状态丢失）。"""
        index = self._sky_index_for_uid(self.sky_fresh_uid)
        if index is None:
            return None
        rect = self.get_note_rect(self.sky_notes[index], "sky").adjusted(
            -3.0, -3.0, 3.0, 3.0)
        return index if rect.contains(QPointF(point)) else None

    def _clear_sky_fresh(self):
        if self.sky_fresh_uid is not None:
            self.sky_fresh_uid = None
            self.sky_height_wheel_remainder = 0

    def _update_sky_link_drag(self, point):
        state = self.sky_link_drag
        if state is None:
            return
        state["pos"] = QPointF(point)
        target = self.sky_note_at(point)
        target_uid = (self.sky_notes[target]["uid"]
                      if target is not None else None)
        # 指针仍停留在刚处理过的键上：保留成功预览，不重复增删。
        if target_uid == state.get("contact_uid"):
            self.update()
            return

        # 换到另一个目标（或空白）：清掉上一个键的提示，再尝试立即操作。
        state["contact_uid"] = None
        state["target_uid"] = None
        state["action"] = None
        state["last_action"] = None
        if (target_uid is None
                or target_uid == state["source_uid"]):
            self.update()
            return
        state["contact_uid"] = target_uid
        if target_uid in state["done_uids"]:
            # 同一次右键划拉中，同一个目标键只处理一次，避免来回划过反复切换。
            self.update()
            return

        edge = self._canonical_sky_edge(state["source_uid"], target_uid)
        if edge in self.sky_connection_ids():
            action = "remove"
            changed = self.remove_sky_connection(state["source_uid"], target_uid)
        else:
            action = "add"
            changed = self.add_manual_sky_link(
                state["source_uid"], target_uid,
                allow_any_source=bool(state.get("relay")))
        if changed:
            state["last_action"] = action
            state["done_uids"].add(target_uid)
            # 新到达的键立即接替发送体；同一次按住期间可以继续向下一键划线。
            state["source_uid"] = target_uid
            state["relay"] = True
            state["target_uid"] = None
            state["action"] = None
        self.update()

    def _press_sky_track(self, point, control_held):
        """在天键轨道内点击：选中 / 拖动 / 放键；同时记录滚轮调高目标。"""
        existing_index = self.sky_note_at(point)
        if existing_index is not None:
            existing_uid = self.sky_notes[existing_index]["uid"]
            if control_held:
                if existing_index in self.selected_sky_notes:
                    self.selected_sky_notes.remove(existing_index)
                    self.sky_wheel_target_uid = None
                    self.update()
                    return
                self.selected_sky_notes.add(existing_index)
            elif existing_index not in self.selected_sky_notes:
                self.selected_notes.clear()
                self.selected_events.clear()
                self.selected_sky_notes = {existing_index}
            # 左键仍按住时，滚轮可以给刚选中的这个天键调高度。
            self.begin_drag(
                "sky", existing_index, point,
                keep_selection_on_click=control_held)
            self.sky_wheel_target_uid = existing_uid
            self.sky_height_wheel_remainder = 0
            self._sky_hover_index = existing_index
            self.update()
            return

        self.selected_notes.clear()
        self.selected_sky_notes.clear()
        self.selected_events.clear()
        if not self.in_chart(point.y(), "sky"):
            self.update()
            return
        kind = (self.note_mode if self.note_mode in SKY_NOTE_MODES
                else self.last_sky_mode)
        if kind == "sky_white":
            self.begin_note_paint_stroke(point, "sky", kind)
            return
        added = self.add_sky_note(point.x(), point.y(), kind)
        if added is not None:
            self.sky_wheel_target_uid = self.sky_notes[added]["uid"]
            self.sky_fresh_uid = self.sky_wheel_target_uid
            self.sky_height_wheel_remainder = 0
            self._sky_hover_index = added

    def mousePressEvent(self, event):
        self.setFocus()
        self.clear_note_drag_state()
        self.sky_link_drag = None
        self.sky_wheel_target_uid = None
        self.sky_fresh_uid = None
        self.sky_height_wheel_remainder = 0
        self.resize_state = None
        self.cancel_pointer_gesture()

        if self.pending_template is not None:
            point = event.position()
            panel = self.panel_at(point)
            if event.button() == Qt.MouseButton.RightButton:
                self.cancel_template()
            elif (event.button() == Qt.MouseButton.LeftButton and panel
                  and panel["key"] == "sky" and self.in_chart(point.y(), "sky")):
                self.place_template(*self.pending_template, self.y_to_time(point.y(), "sky"),
                                    self.x_to_normalized(point.x(), "sky"))
            return

        if (self.sky_height_order is not None
                and event.button() != Qt.MouseButton.RightButton):
            return

        if event.button() == Qt.MouseButton.RightButton:
            point = event.position()
            if self.sky_height_order is not None:
                index = self.sky_note_at(point)
                if (index is not None
                        and self.sky_notes[index]["uid"]
                        in self.sky_height_order["uids"]):
                    self._raise_track("sky")
                    state = self.sky_height_order
                    state["ordered"] = [self.sky_notes[index]["uid"]]
                    state["gesture"] = True
                    state["last"] = QPointF(point)
                    self.update()
                return
            item = self.panel_at(point)
            self.selection_start = None
            self.selection_rect = None
            # 右键可从任意天键开始手连，按 Shift 时从键上开始框选。
            if (not event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                    and item is not None and item["key"] == "sky"
                    and not item["collapsed"]
                    and point.y() - item["top"] >= self.ruler_height):
                index = self.sky_note_at(point)
                if index is not None:
                    self._raise_track("sky")
                    self.sky_link_drag = {
                        "source_uid": self.sky_notes[index]["uid"],
                        "pos": QPointF(point),
                        "target_uid": None,
                        "action": None,
                        "last_action": None,
                        "contact_uid": None,
                        "relay": False,
                        "done_uids": {self.sky_notes[index]["uid"]},
                    }
                    self.selected_notes.clear()
                    self.selected_events.clear()
                    self.selected_sky_notes = {index}
                    self._sky_hover_index = index
                    self.update()
                    return

            self.selection_start = point.toPoint()
            # 起点轨道只用于跟随播放滚动。从轨道间隙起框时也保留鼠标实际高度。
            self.selection_key = item["key"] if item is not None else "notes"
            self.selection_time = self.raw_time(self.selection_start.y(), self.selection_key)
            self.selection_rect = QRectF(
                self.selection_start, self.selection_start
            )
            self.update()
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        point = event.position()
        # 三角形优先于音符，避免抓取时误放音符。
        if self.handle_hit(point):
            self._raise_track("notes")
            self.is_dragging_playhead = True
            self.playPositionDragged.emit(self.play_position)
            return

        # 轨道右下角：按住缩放
        corner_key = self.corner_at(point)
        if corner_key is not None:
            self._raise_track(corner_key)
            self.begin_corner_resize(corner_key, point)
            return

        panel = self.panel_at(point)
        if panel is None:
            return  # 空白工作区
        key = panel["key"]
        self._raise_track(key)

        # 顶部表头：右上角小按钮折叠 / 展开，其余位置按住可把面板拖到任意位置。
        if point.y() - panel["top"] < self.ruler_height:
            if self.toggle_rect(key).contains(point):
                self.toggle_collapsed(key)
                return
            self.begin_header_press(key, point)
            return

        # 折叠成窄条的轨道：点击任意处展开。
        if panel["collapsed"]:
            self.set_collapsed(key, False)
            return

        control_held = bool(
            event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        # Shift+单击 与 Ctrl+单击 一样逐个切换多选：滚轮统一调高度也依赖它。
        multi_select_held = control_held or bool(
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        # 事件轨道只放事件。
        if key == "events":
            if self.event_lane_edge_at(point):
                self.begin_lane_resize(point)
                return
            self.press_event_track(point, multi_select_held)
            return

        if key == "sky":
            self.ensure_note_mode_for_track("sky")
            self._press_sky_track(point, multi_select_held)
            return

        self.ensure_note_mode_for_track("notes")
        existing_index = self.note_at(point)

        if existing_index is not None:
            edge = None if multi_select_held else self.long_note_edge_at(point)
            if edge is not None:
                note = self.notes[existing_index]
                self.selected_sky_notes.clear()
                self.selected_events.clear()
                self.selected_notes = {existing_index}
                self.note_resize_state = (
                    existing_index, edge[1], note["start"], note["duration"])
                self.update()
                return
            if multi_select_held:
                if existing_index in self.selected_notes:
                    self.selected_notes.remove(existing_index)
                    self.update()
                    return
                else:
                    self.selected_notes.add(existing_index)
            elif existing_index not in self.selected_notes:
                self.selected_sky_notes.clear()
                self.selected_events.clear()
                self.selected_notes = {existing_index}

            # 按下即可拖动；整组选中音符以被按住的音符为基准吸附移动。
            self.begin_drag(
                "note", existing_index,
                point,
                keep_selection_on_click=multi_select_held
            )
            self.update()
            return

        self.selected_notes.clear()
        self.selected_sky_notes.clear()
        self.selected_events.clear()

        if not self.in_chart(point.y()):
            self.update()
            return

        # 常规轨道内容会随旋转水平平移；把指针换回未平移的内部坐标。
        # 轨道向左右无限延伸，因此不再把内部 x 限制在原始 0～1 范围。
        logical_x = float(point.x()) - self.normal_track_offset()
        if self.note_mode == "long":
            self.begin_long_note(logical_x, point.y())
        elif self.note_mode == "yellow":
            self.begin_note_paint_stroke(
                point, "notes", self.note_mode)
        else:
            self.add_short_note(logical_x, point.y(), self.note_mode)

    def mouseMoveEvent(self, event):
        if self.pending_template is not None:
            self.setCursor(Qt.CursorShape.CrossCursor)
            return
        if self.note_paint_stroke is not None:
            if event.buttons() & Qt.MouseButton.LeftButton:
                self.update_note_paint_stroke(event.position())
            return
        if self.sky_height_order is not None:
            if (self.sky_height_order["gesture"]
                    and event.buttons() & Qt.MouseButton.RightButton):
                self.update_sky_height_order(event.position())
            return
        if self.note_resize_state is not None:
            self.resize_long_note(event.position().y())
            return
        if self.is_dragging_playhead:
            self.drag_playhead(event.position().y())
            return

        if self.corner_resize is not None:
            self.update_corner_resize(event.position(), event.modifiers())
            return

        if self.header_press is not None:
            self.update_header_press(event.position())
            return

        if self.lane_resize is not None:
            self.update_lane_resize(event.position().x())
            return

        if self.resize_state is not None:
            self.resize_event(event.position().y())
            return

        if self.sky_link_drag is not None:
            self._update_sky_link_drag(event.position())
            return

        if not event.buttons():
            if (self.sky_fresh_uid is not None
                    and self._sky_fresh_hit(event.position()) is None):
                self._clear_sky_fresh()
            self._update_sky_hover(event.position())
            self.apply_hover_cursor(event.position())

        if self.selection_start is not None:
            self.selection_rect = self.selection_area(event.position())
            self.update()
            return

        if self.is_creating_long:
            self.update_long_note_preview(event.position().y())
            return

        if self.drag_anchor is not None:
            self.update_drag(event.position())

    def selection_area(self, end):
        key = self.selection_key or "notes"
        start = QPointF(self.selection_start.x(),
                        self.time_to_y(self.selection_time,
                                       key))
        return QRectF(start, QPointF(end)).normalized()

    def select_in_rect(self, rect):
        """按屏幕上的可见区域跨轨道框选，每条轨道单独换算时间和横向偏移。"""
        tracks = {
            "notes": (self.notes, self.selected_notes),
            "sky": (self.sky_notes, self.selected_sky_notes),
            "events": (self.events, self.selected_events),
        }
        # 自由布局允许面板重叠，先处理上层，排除被它挡住的下层内容。
        uncovered = QRegion(rect.intersected(QRectF(self.rect())).toAlignedRect())
        for key in reversed(self.track_order):
            items, selected = tracks[key]
            selected.clear()
            panel = self.panel_rect(key)
            body = panel.adjusted(0, self.ruler_height, 0, 0)
            area = rect.intersected(body)
            visible = uncovered.intersected(body.toAlignedRect())
            uncovered = uncovered.subtracted(QRegion(panel.toAlignedRect()))
            if self.collapsed[key] or area.isEmpty() or visible.isEmpty():
                continue
            offset = self.normal_track_offset() if key == "notes" else 0.0
            for index, item in self._items_in_band(items, key, area.top(), area.bottom()):
                bounds = (self.get_event_rect(item) if key == "events"
                          else self.get_note_rect(item, key).translated(offset, 0))
                if area.intersects(bounds) and visible.intersects(bounds.toAlignedRect()):
                    selected.add(index)

    def mouseReleaseEvent(self, event):
        if (event.button() == Qt.MouseButton.RightButton
                and self.sky_height_order is not None):
            self.finish_sky_height_order_gesture(event.position())
            return

        if (event.button() == Qt.MouseButton.RightButton
                and self.sky_link_drag is not None):
            # 正常拖动时连线/删线已在指针到达键时完成；这里仅处理
            # “按下后直接移动并松开、没有中间 move 事件”的兜底。
            self._update_sky_link_drag(event.position())
            self.sky_link_drag = None
            self.update()
            return

        if event.button() == Qt.MouseButton.LeftButton:
            if self.note_paint_stroke is not None:
                self.finish_note_paint_stroke(event.position())
                return
            # 松开左键立即结束“按住调高度”；新布置键的临时直滚状态另行判断。
            self.sky_wheel_target_uid = None
            self.sky_height_wheel_remainder = 0
            if (self.sky_fresh_uid is not None
                    and self._sky_fresh_hit(event.position()) is None):
                self._clear_sky_fresh()

        if (event.button() == Qt.MouseButton.LeftButton
                and self.note_resize_state is not None):
            self.resize_long_note(event.position().y())
            self.note_resize_state = None
            self._commit_history()
            self.apply_hover_cursor(event.position())
            return

        if (event.button() == Qt.MouseButton.LeftButton
                and self.corner_resize is not None):
            self.update_corner_resize(event.position(), event.modifiers())
            self.finish_corner_resize()
            self.viewChanged.emit()
            self.apply_hover_cursor(event.position())
            return

        if (event.button() == Qt.MouseButton.LeftButton
                and self.lane_resize is not None):
            state = self.lane_resize
            if self.event_lane_ratio == state["start_ratio"]:
                self._layout_customized = state["was_customized"]
            self.lane_resize = None
            self.apply_hover_cursor(event.position())
            return

        if (event.button() == Qt.MouseButton.LeftButton
                and self.header_press is not None):
            self.finish_header_press(event.position())
            self.apply_hover_cursor(event.position())
            return

        if (event.button() == Qt.MouseButton.LeftButton
                and self.is_dragging_playhead):
            self.is_dragging_playhead = False
            return

        if event.button() == Qt.MouseButton.RightButton and self.selection_start is not None:
            self.select_in_rect(self.selection_area(event.position()))
            self.selection_start = None
            self.selection_rect = None
            self.selection_key = None
            self.update()
            return

        if (event.button() == Qt.MouseButton.LeftButton
                and self.resize_state is not None):
            self.resize_state = None
            self._commit_history()
            return

        if (event.button() == Qt.MouseButton.LeftButton
                and self.drag_anchor is not None):
            self.finish_drag(event.position())
            return

        if event.button() == Qt.MouseButton.LeftButton and self.is_creating_long:
            self.finish_long_note(event.position().y())

    def mouseDoubleClickEvent(self, event):
        # 双击天键填写高度、双击事件条编辑数值；其他位置按普通单击处理。
        if event.button() == Qt.MouseButton.LeftButton:
            item = self.panel_at(event.position())
            if (item is not None and item["key"] == "sky"
                    and not item["collapsed"]
                    and event.position().y() - item["top"] >= self.ruler_height):
                self.clear_note_drag_state()
                self.resize_state = None
                self.sky_wheel_target_uid = None
                self.sky_fresh_uid = None
                self.sky_link_drag = None
                index = self.sky_note_at(event.position())
                if index is not None:
                    self.selected_notes.clear()
                    self.selected_events.clear()
                    self.selected_sky_notes = {index}
                    self.update()
                    self.edit_sky_height(index)
                return
            if (item is not None and item["key"] == "events"
                    and not item["collapsed"]
                    and event.position().y() - item["top"] >= self.ruler_height):
                index = self.event_at(event.position())
                if index is not None:
                    self.clear_note_drag_state()
                    self.resize_state = None
                    self.selected_notes.clear()
                    self.selected_sky_notes.clear()
                    self.selected_events = {index}
                    self.update()
                    self.edit_event_values(index)
                    return
        self.mousePressEvent(event)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta == 0:
            event.ignore()
            return

        # 高度优先：左键按住天键；或刚布置的键指针仍在上面（无需按住）。
        # 每格 ±0.2，直接在当前值上加减。
        wheel_target_uid = None
        if (self.sky_wheel_target_uid is not None
                and self._sky_index_for_uid(self.sky_wheel_target_uid)
                is not None):
            wheel_target_uid = self.sky_wheel_target_uid
        elif self.sky_fresh_uid is not None:
            if self._sky_fresh_hit(event.position()) is not None:
                wheel_target_uid = self.sky_fresh_uid
            else:
                self._clear_sky_fresh()
        if wheel_target_uid is not None:
            self.sky_height_wheel_remainder += delta
            steps = int(self.sky_height_wheel_remainder / 120)
            if steps == 0:
                event.accept()
                return
            self.sky_height_wheel_remainder -= steps * 120
            self.adjust_sky_height_with_wheel(
                wheel_target_uid, steps)
            event.accept()
            return

        # 累积高精度滚轮的小步进，每满一格才缩放一次。
        self.wheel_zoom_remainder += delta
        steps = int(self.wheel_zoom_remainder / 120)
        if steps == 0:
            event.accept()
            return
        self.wheel_zoom_remainder -= steps * 120

        factor = WHEEL_ZOOM_FACTOR ** steps
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            # Ctrl+滚轮：以鼠标所在时间为锚点缩放。
            item = self.panel_at(event.position())
            key = item["key"] if item is not None else "notes"
            self.zoom_at(event.position().y(), factor, key)
        else:
            self.zoomRequested.emit(factor)
        event.accept()

    def zoom_at(self, y, factor, key="notes"):
        """以 y 处对应的时刻为锚点缩放（该时刻缩放后仍留在同一屏幕位置）。"""
        old = self.pixels_per_second
        new = max(MIN_ZOOM, min(MAX_ZOOM, int(round(old * factor))))
        if new == old:
            return
        anchor_time = self.raw_time(y, key)
        self.pixels_per_second = new
        position = anchor_time - (self.judgment_line_y(key) - float(y)) / new
        position = max(0.0, min(self.duration, position))
        self.set_play_position(position)
        self.playPositionDragged.emit(position)
        self.update()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.pending_template is not None:
            self.cancel_template()
            return
        if is_delete_key(event):
            self.delete_selected()
            event.accept()
            return
        if (event.key() == Qt.Key.Key_Escape
                and self.sky_height_order is not None):
            self.cancel_sky_height_order()
            return
        if (event.key() == Qt.Key.Key_Escape
                and self.sky_fresh_uid is not None):
            self._clear_sky_fresh()
            self.update()
            return
        if (event.key() == Qt.Key.Key_Escape
                and self.sky_link_drag is not None):
            self.sky_link_drag = None
            self.update()
            return
        if (event.key() == Qt.Key.Key_Escape
                and (self.header_press is not None
                     or self.corner_resize is not None
                     or self.lane_resize is not None)):
            self.cancel_pointer_gesture()
            return
        super().keyPressEvent(event)

    def event(self, event):
        # 悬停提示，帮助发现表头、分界、折叠按钮等拖拽入口。
        if event.type() == QEvent.Type.ToolTip:
            text = self.tooltip_for(event.pos())
            if text:
                QToolTip.showText(event.globalPos(), text, self)
            else:
                QToolTip.hideText()
                event.ignore()
            return True
        return super().event(event)

    def leaveEvent(self, event):
        self._clear_sky_fresh()
        if self._sky_hover_index is not None:
            self._sky_hover_index = None
            self.update()
        super().leaveEvent(event)

    def focusOutEvent(self, event):
        self._clear_sky_fresh()
        if self.note_paint_stroke is not None:
            self.finish_note_paint_stroke()
        super().focusOutEvent(event)

    def set_play_position(self, position):
        self.play_position = max(0.0, min(float(position), self.duration))
        self.update()
        self.viewChanged.emit()


# ============================================================
# 手风琴分类控件
# ============================================================

class AccordionSection(QWidget):
    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.button = QToolButton()
        self.button.setObjectName("accordionButton")
        self.button.setText(title)
        self.button.setCheckable(True)
        self.button.setChecked(False)
        self.button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.button.setArrowType(Qt.ArrowType.RightArrow)
        self.button.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.content = QWidget()
        self.content.setVisible(False)
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(8, 8, 8, 8)
        self.content_layout.setSpacing(8)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        layout.addWidget(self.button)
        layout.addWidget(self.content)

        self.button.toggled.connect(self._on_toggled)

    def _on_toggled(self, checked):
        self.content.setVisible(checked)
        self.button.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow
        )

    def add_widget(self, widget):
        self.content_layout.addWidget(widget)

    def add_layout(self, layout):
        self.content_layout.addLayout(layout)

    def collapse(self):
        self.button.setChecked(False)


# ============================================================
# 主窗口
# ============================================================

class MainWindow(QMainWindow):
    # 窗口关闭后发出，桌面据此重新显示
    closed = Signal()

    def __init__(self, project=None, project_dir=None):
        super().__init__()
        project = project or library.new_project()
        self.project_dir = project_dir
        self.cover_path = project["cover"]
        self.music_path = project["music"]
        self.setWindowTitle("Rhythm Editor - Trackless")
        self.clipboard_notes = {}
        self.is_playing = False
        self.current_time = 0.0
        self.initial_scroll_done = False
        # 自动保存：累计实际改动的音符数，达到阈值就静默保存到谱面库。
        self.note_edit_counter = 0
        self.auto_save_count = 0
        self.last_autosave_error = ""
        # 音量是应用级设置（保存在用户配置中，不写进谱面）。
        self.settings = QSettings(
            SETTINGS_ORGANIZATION, SETTINGS_APPLICATION)
        self.color_scheme = normalize_color_scheme(
            self.settings.value(COLOR_SCHEME_SETTING, "default"))
        self.music_volume = self.read_volume_setting("audio/music_volume")
        self.hit_volume = self.read_volume_setting("audio/hit_volume")
        self.preview_process = QProcess(self)
        self.preview_process.finished.connect(self._preview_finished)
        self.preview_process.errorOccurred.connect(self._preview_error)
        self._preview_dir = None
        self._closing_preview = False

        screen = QApplication.primaryScreen()
        screen_geometry = screen.availableGeometry()
        screen_width = screen_geometry.width()
        screen_height = screen_geometry.height()

        # 常规与天键轨道等宽，三条轨道一起分配合适的默认宽度。
        chart_width = max(400, int(screen_width * 0.45))
        event_width = max(130, min(200, int(screen_width * 0.12)))
        sidebar_width = max(210, min(270, int(screen_width * 0.17)))
        window_height = min(screen_height, max(650, int(screen_height * 0.88)))
        self.resize(screen_width, window_height)

        self.canvas = ChartCanvas()
        self.subdivision_combo = self.canvas.subdivision_combo
        self.canvas.set_color_scheme(self.color_scheme)
        self.canvas.set_track_widths(
            chart_width, event_width, sky_width=chart_width)

        # 滚动条直接表示绿线处的时间（毫秒），底部为 0。
        self.time_scroll = QScrollBar(Qt.Orientation.Vertical)
        self.time_scroll.setInvertedAppearance(True)
        self.time_scroll.setInvertedControls(True)
        self.time_scroll.valueChanged.connect(self.on_time_scrolled)
        self.canvas.zoomRequested.connect(self.on_zoom_requested)
        self.canvas.playPositionDragged.connect(self.on_playhead_dragged)
        self.canvas.noteModeChanged.connect(self.sync_note_type_buttons)
        self.canvas.viewChanged.connect(self.sync_time_scroll)
        self.canvas.viewChanged.connect(self.sync_zoom_controls)
        self.canvas.editCommitted.connect(self.on_notes_edited)

        self.sidebar = self.build_sidebar()
        self.canvas.skyHeightOrderChanged.connect(
            self.sync_sky_height_order_hint)
        self.sidebar.setFixedWidth(sidebar_width)

        central = QWidget()
        window_layout = QVBoxLayout(central)
        window_layout.setContentsMargins(0, 8, 0, 12)
        window_layout.setSpacing(8)

        self.top_control_bar = self.build_top_controls()
        window_layout.addWidget(self.top_control_bar)

        body = QWidget()
        root = QHBoxLayout(body)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 画布占据侧栏外的全部空间，轨道面板可在其中自由摆放。
        root.addWidget(self.canvas, 1)
        root.addWidget(self.time_scroll)
        root.addSpacing(14)
        root.addWidget(self.sidebar)
        window_layout.addWidget(body, 1)

        self.setCentralWidget(central)
        self.apply_color_scheme(self.color_scheme)

        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self.update_playback)

        # 在同一个入口处理删除键，避免窗口快捷键与控件重复响应。
        QApplication.instance().installEventFilter(self)

        # 编辑快捷键在窗口内生效；焦点位于文本框或数值输入框时暂时停用，
        # 把按键交还给输入框自身的复制、粘贴和删除文字功能。
        self.edit_shortcuts = {}
        for name, sequence, slot in (
                ("copy", QKeySequence.StandardKey.Copy, self.copy_notes),
                ("cut", QKeySequence.StandardKey.Cut, self.cut_notes),
                ("paste", QKeySequence.StandardKey.Paste, self.paste_notes)):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.activated.connect(slot)
            self.edit_shortcuts[name] = shortcut

        # 数字键 1～5 按顶部按钮的顺序切换音符类型。
        self.note_mode_shortcuts = {}
        for index, (mode, _text) in enumerate(NOTE_TYPE_CHOICES, start=1):
            shortcut = QShortcut(QKeySequence(str(index)), self)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.activated.connect(
                lambda value=mode: self.on_note_type_button(value))
            self.note_mode_shortcuts[str(index)] = shortcut

        # 空格：未播放时开始/继续播放，播放中则暂停。
        self.playback_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        self.playback_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self.playback_shortcut.activated.connect(self.toggle_playback)

        # 方向键：← 撤回刚才的编辑，→ 取消撤回（重做）。
        self.history_shortcuts = []
        for key, slot in (
                (Qt.Key.Key_Left, self.canvas.undo),
                (Qt.Key.Key_Right, self.canvas.redo)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(slot)
            self.history_shortcuts.append(shortcut)

        # ↑ 让谱面内容向下移动（时间前进），↓ 让谱面内容向上移动（时间后退）。
        # 这两个快捷键只移动视图/播放位置，不会开始播放。
        self.navigation_shortcuts = []
        for key, slot in (
                (Qt.Key.Key_Up, self.scroll_chart_down),
                (Qt.Key.Key_Down, self.scroll_chart_up)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.setAutoRepeat(True)
            shortcut.activated.connect(slot)
            self.navigation_shortcuts.append(shortcut)

        self.shortcut_input_widgets = (
            QAbstractSpinBox, QLineEdit, QTextEdit, QPlainTextEdit)
        QApplication.instance().focusChanged.connect(
            self.update_shortcuts_for_focus)
        self.update_shortcuts_for_focus()

        # 纵向缩放快捷键：Ctrl+= 放大、Ctrl+- 缩小、Ctrl+0 回到 100%
        self.zoom_shortcuts = []
        for sequence, slot in (
                ("Ctrl+=", self.zoom_in),
                ("Ctrl+-", self.zoom_out),
                ("Ctrl+0", self.reset_zoom)):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.activated.connect(slot)
            self.zoom_shortcuts.append(shortcut)

        self.audio = EditorAudio(self, HIT_SOUND_FILE)
        if not self.audio.hit:
            QTimer.singleShot(0, lambda: QMessageBox.warning(
                self, "音效无法播放", f"无法读取打击音效：\n{HIT_SOUND_FILE}"))
        self.audio.failed.connect(self.on_music_error)
        self.canvas.historyChanged.connect(self.refresh_hit_times)
        self.apply_audio_volumes()

        self.apply_project(project)
        self.sync_time_scroll()
        self.sync_zoom_controls()
        # 记录打开时的内容，用于判断关闭前是否有未保存的修改；
        # 从未保存过的新项目总是提示，避免直接丢失。
        self.saved_snapshot = self.snapshot() if project_dir else None

    def update_shortcuts_for_focus(self, _old=None, new_focus=None):
        """输入框聚焦时停用单键/编辑快捷键，避免抢占文字输入。"""
        if new_focus is None:
            new_focus = QApplication.focusWidget()
        editing_text = isinstance(new_focus, self.shortcut_input_widgets)
        for shortcut in (
                list(self.edit_shortcuts.values())
                + list(self.note_mode_shortcuts.values())):
            shortcut.setEnabled(not editing_text)
        # 空格不参与数值/滑块输入，即使焦点在音乐偏移等控件上也应能播放。
        free_text_editing = isinstance(
            new_focus, (QLineEdit, QTextEdit, QPlainTextEdit))
        self.playback_shortcut.setEnabled(not free_text_editing)
        # 方向键在数值框/滑块里用于改数值和音量，此时不抢作撤回或滚谱面。
        arrow_editing = editing_text or isinstance(new_focus, QSlider)
        for shortcut in (list(self.history_shortcuts)
                         + list(self.navigation_shortcuts)):
            shortcut.setEnabled(not arrow_editing)

    def eventFilter(self, watched, event):
        """只处理当前编辑窗口的删除键，保留输入框和弹窗的文字编辑功能。"""
        if (event.type() == QEvent.Type.KeyPress
                and is_delete_key(event)
                and isinstance(watched, QWidget) and watched.window() is self
                and self.isActiveWindow()
                and (self.canvas.selected_notes
                     or self.canvas.selected_sky_notes
                     or self.canvas.selected_events)):
            focus = QApplication.focusWidget()
            if isinstance(focus, (QLineEdit, QTextEdit, QPlainTextEdit)):
                return False
            # 数值框内的退格用于修改数字，Delete 保持原先的选中项删除行为。
            if event.key() == Qt.Key.Key_Backspace and isinstance(focus, QAbstractSpinBox):
                return False
            self.canvas.delete_selected()
            return True
        return super().eventFilter(watched, event)

    # ----------------------------
    # 窗口尺寸与轨道布局
    # ----------------------------

    def reset_track_layout(self):
        """恢复默认轨道排布、宽度、展开状态与事件栏比例。"""
        self.canvas.reset_layout()

    # ----------------------------
    # 项目读写
    # ----------------------------

    # ----------------------------
    # 项目读写
    # ----------------------------

    @property
    def project_name(self):
        return self.song_fields["name"].text().strip() or "未命名"

    def update_song_title(self):
        self.setWindowTitle(
            f"Rhythm Editor - Trackless - {self.project_name}")

    def apply_project(self, project):
        self.preview_clip = library.preview_clip(project)
        self.song_fields["name"].setText(project["name"])
        for key, value in library.song_credits(project).items():
            self.song_fields[key].setText(value)
        self.update_song_title()
        self.bpm_spin.setValue(project["bpm"])
        self.subdivision_combo.setCurrentText(str(project["subdivision"]))
        self.duration_spin.setValue(project["duration"])
        self.fence_spin.setValue(project["fence_count"])
        self.music_offset_spin.setValue(int(project.get("music_offset_ms", 0)))
        canvas = self.canvas
        canvas.set_music_offset_ms(self.music_offset_spin.value())
        canvas.notes = copy.deepcopy(project["notes"])
        canvas.events.clear()
        if project["events"] is None:
            canvas.add_default_events()
        else:
            canvas.events.extend(copy.deepcopy(project["events"]))
        canvas.selected_notes.clear()
        canvas.selected_sky_notes.clear()
        canvas.selected_events.clear()
        canvas.clear_note_drag_state()
        canvas.sky_link_drag = None
        canvas.sky_wheel_target_uid = None
        canvas.sky_fresh_uid = None
        canvas._sky_hover_index = None
        canvas.load_sky_data(
            project.get("sky_notes", []),
            project.get("sky_links", []),
            project.get("sky_blocked_links", []),
            auto_links=project.get("sky_auto_links"))
        canvas.update()
        canvas.reset_history()
        self.refresh_media()

    def project_data(self):
        canvas = self.canvas
        return {
            "name": self.project_name, "bpm": self.bpm_spin.value(),
            **{key: self.song_fields[key].text().strip() for key in library.CREDIT_FIELDS},
            "subdivision": canvas.subdivision,
            "duration": self.duration_spin.value(),
            "fence_count": canvas.fence_count,
            "music_offset_ms": self.music_offset_spin.value(),
            "preview_clip": self.preview_clip,
            "cover": self.cover_path, "music": self.music_path,
            "notes": canvas.notes, "events": canvas.events,
            "sky_notes": canvas.sky_notes,
            "sky_links": [list(edge) for edge in sorted(canvas.sky_links)],
            "sky_blocked_links": [
                list(edge) for edge in sorted(canvas.sky_blocked_links)
            ],
            "sky_auto_links": [
                list(edge) for edge in sorted(canvas.sky_auto_edges)
            ],
        }

    def snapshot(self):
        return json.dumps(self.project_data(), sort_keys=True)

    def on_notes_edited(self, changed_count):
        """累计实际新增/删除/改动的音符；每满 50 个自动保存一次。"""
        if changed_count <= 0:
            return
        self.note_edit_counter += int(changed_count)
        if self.note_edit_counter >= AUTO_SAVE_NOTE_EDIT_COUNT:
            # 静默保存：不弹保存位置/确认框，不打断连续编辑。
            self.save_to_library(silent=True)

    def save_to_library(self, silent=False):
        """保存到谱面库；成功返回 True。silent=True 用于自动保存，不弹窗。"""
        try:
            self.project_dir = library.save_project(
                self.project_dir, self.project_data())
            stored = library.load_project(self.project_dir)
        except (OSError, ValueError) as error:
            if silent:
                self.last_autosave_error = str(error)
                print("自动保存失败：", error, file=sys.stderr)
            else:
                QMessageBox.warning(self, "保存失败", str(error))
            return False
        if Path(self.project_dir).parent != library.LIBRARY_DIR and not silent:
            QMessageBox.information(
                self, "已保存到其他位置",
                f"无法写入原定的文件夹，项目已保存到：\n{self.project_dir}")
        # 之后使用库内的副本
        self.cover_path = stored["cover"]
        self.music_path = stored["music"]
        self.saved_snapshot = self.snapshot()
        self.note_edit_counter = 0
        self.last_autosave_error = ""
        if silent:
            self.auto_save_count += 1
        return True

    def save_and_exit(self):
        if self.save_to_library():
            self.close()

    def _preview_project(self):
        key = "preview/project_dir"
        project = _godot_project_dir(self.settings.value(key, ""))
        if project is not None:
            return project
        selected, _ = QFileDialog.getOpenFileName(
            self, "找不到游戏工程，请选择游戏目录中的 project.godot",
            str(_app_dir().parent), "Godot 工程 (project.godot)")
        if not selected:
            return None
        project = Path(selected).resolve().parent
        if not _is_preview_project(project):
            QMessageBox.warning(self, "无法预览",
                                "请选择包含 game_app.tscn 和 main.tscn 的游戏工程。")
            return None
        self.settings.setValue(key, str(project))
        return project

    def _godot_executable(self):
        """优先使用已选的 Godot，其次查找本机打包脚本所用的版本和 PATH。"""
        key = "preview/godot_path"
        downloads = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DownloadLocation)
        exe = "Godot_v4.8-stable_win64.exe"
        for path in (self.settings.value(key, ""), _app_dir().parent / "工具" / "Godot" / exe,
                     Path.home() / "Downloads" / exe / exe,
                     Path(downloads) / exe / exe,
                     QStandardPaths.findExecutable("godot4"),
                     QStandardPaths.findExecutable("godot")):
            if path and Path(path).is_file():
                return str(path)
        selected, _ = QFileDialog.getOpenFileName(
            self, "预览需要 Godot 4，请选择 Godot 可执行文件", downloads,
            "Godot (*.exe)" if sys.platform == "win32" else "Godot (*)")
        if selected:
            self.settings.setValue(key, selected)
        return selected

    def preview_chart(self):
        """从当前编辑内容启动一次独立的自动演示，不写入谱面库。"""
        if self._preview_dir is not None:
            return
        start = self.canvas.play_position
        if start >= self.canvas.duration:
            QMessageBox.information(self, "已到谱面末尾", "请把判定线移到要预览的位置。")
            return
        if getattr(sys, "frozen", False):
            # 不查询用户的 Godot 路径、PATH 或工作区。发布模板会加载旁边的同名 PCK。
            working_dir = _resource_dir() / "preview"
            player = working_dir / "RhythmPreview.exe"
            if not player.is_file() or not player.with_suffix(".pck").is_file():
                QMessageBox.warning(self, "无法预览", "内置预览器文件不完整，请重新获取完整的编辑器 EXE。")
                return
            program, args = str(player), []
        else:
            working_dir = self._preview_project()
            if working_dir is None:
                return
            program = self._godot_executable()
            if not program:
                return
            args = ["--path", str(working_dir), "res://game_app.tscn"]
        folder = QTemporaryDir()
        if not folder.isValid():
            QMessageBox.warning(self, "无法预览", folder.errorString())
            return
        package = Path(folder.path()) / "preview.zip"
        try:
            chart_export.export_chart_zip(self.project_data(), package, preview=True,
                                          preview_audio=self.audio)
        except (chart_export.ExportError, OSError, ValueError, TypeError) as error:
            QMessageBox.warning(self, "无法预览", str(error))
            return
        self.pause_playback()
        self._preview_dir = folder
        self.preview_button.setText("正在预览…")
        self.preview_button.setEnabled(False)
        self.preview_process.setWorkingDirectory(str(working_dir))
        self.preview_process.start(program, [
            *args, "--",
            "--editor-preview=" + package.as_posix(),
            f"--preview-start={start:.9f}",
        ])

    def _preview_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            if not getattr(sys, "frozen", False):
                self.settings.remove("preview/godot_path")
            self._preview_finished(-1)

    def _preview_finished(self, exit_code, _status=None):
        if self._preview_dir is None:
            return
        self._preview_dir.remove()
        self._preview_dir = None
        self.preview_button.setText(PREVIEW_BUTTON_TEXT)
        self.preview_button.setEnabled(True)
        details = bytes(self.preview_process.readAllStandardError()).decode(
            "utf-8", errors="replace").strip()
        if exit_code and not self._closing_preview:
            QMessageBox.warning(self, "预览失败", "预览器未能正常完成预览。\n" +
                                (details[-600:] or self.preview_process.errorString()))

    def export_game_package(self):
        """把当前编辑内容连同原始音乐、封面导出为 ZIP 游戏包。"""
        data = self.project_data()
        try:
            chart_export.validate_assets(data)
        except chart_export.ExportError as error:
            QMessageBox.warning(self, "无法导出 ZIP", str(error))
            return

        download_dir = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DownloadLocation)
        directory = Path(download_dir) if download_dir else Path.home()
        suggested = directory / chart_export.suggested_zip_filename(
            self.project_name)
        selected, _selected_filter = QFileDialog.getSaveFileName(
            self, "导出为 ZIP 游戏包", str(suggested), "ZIP 压缩包 (*.zip)")
        if not selected:
            return
        destination = chart_export.ensure_zip_path(selected)
        try:
            chart_export.export_chart_zip(data, destination)
        except (chart_export.ExportError, OSError, ValueError, TypeError) as error:
            QMessageBox.critical(
                self, "导出失败", f"未能导出 ZIP 游戏包：\n{error}")
            return
        QMessageBox.information(
            self, "导出完成",
            f"已导出 ZIP 游戏包：\n{destination}\n\n"
            "包内有 chart.json、音频、封面和 README.md。\n"
            "Godot 4 可以用 ZIPReader 直接读取 chart.json 和这些资源；"
            "字段说明与读取示例见包内 README.md。")

    def closeEvent(self, event):
        if self.snapshot() != self.saved_snapshot:
            buttons = QMessageBox.StandardButton
            answer = QMessageBox.question(
                self, "尚未保存", "要把修改保存到我的谱面库吗？",
                buttons.Save | buttons.Discard | buttons.Cancel, buttons.Save)
            if (answer == buttons.Cancel
                    or (answer == buttons.Save and not self.save_to_library())):
                event.ignore()
                return
        self.pause_playback()
        if self.preview_process.state() != QProcess.ProcessState.NotRunning:
            self._closing_preview = True
            self.preview_process.terminate()
            if not self.preview_process.waitForFinished(1000):
                self.preview_process.kill()
                self.preview_process.waitForFinished(1000)
        self.audio.set_source(None)
        event.accept()
        self.closed.emit()

    # ----------------------------
    # 封面与音乐
    # ----------------------------

    def refresh_media(self):
        pixmap = QPixmap(self.cover_path) if self.cover_path else QPixmap()
        if pixmap.isNull():
            self.cover_preview.setText("无封面")
        else:
            self.cover_preview.setPixmap(pixmap.scaled(
                150, 90, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))
        name = Path(self.music_path).name if self.music_path else "无音乐"
        self.music_name.setText(name)
        self.audio.set_source(self.music_path)
        self.update_preview_clip_label()

    def update_preview_clip_label(self):
        self.clip_button.setEnabled(bool(self.music_path))
        if not self.music_path:
            text = "请先添加音乐"
        elif self.preview_clip:
            start = timestamp(round(self.preview_clip["start_seconds"] * 1000))
            end = timestamp(round(self.preview_clip["end_seconds"] * 1000))
            text = f"{start} — {end}"
        else:
            text = "自动选取（默认 15 秒）"
        self.clip_label.setText(text)

    def edit_preview_clip(self):
        self.pause_playback()
        dialog = PreviewDialog(self, self.audio, self.preview_clip, self.current_time)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.preview_clip = dialog.clip
            self.update_preview_clip_label()
        dialog.deleteLater()

    def change_cover(self):
        from menu import choose_cover  # 延迟导入，避免两个文件互相引用
        path = choose_cover(self)
        if path:
            self.cover_path = path
            self.refresh_media()

    def change_music(self):
        from menu import choose_music
        selected = choose_music(self)
        if selected:
            self.rewind_to_start()
            if selected[0] != self.music_path:
                self.preview_clip = None
            self.music_path, seconds = selected
            # 换成长曲时扩展时间轴，保留已有谱面末尾的音符和事件。
            self.duration_spin.setValue(max(self.duration_spin.value(), seconds))
            self.refresh_media()

    def on_music_error(self, message):
        self.pause_playback()
        QMessageBox.warning(self, "音乐无法播放", message)

    def sync_time_scroll(self):
        canvas = self.canvas
        self.value_label.setText(
            f"速度 {canvas.value_at('speed', canvas.play_position):.2f}    "
            f"旋转 {canvas.value_at('rotate', canvas.play_position):.2f}°")
        self.time_scroll.blockSignals(True)
        self.time_scroll.setRange(0, int(round(canvas.duration * 1000)))
        self.time_scroll.setPageStep(
            int(canvas.height() * 1000 / canvas.pixels_per_second))
        self.time_scroll.setSingleStep(
            int(canvas.get_time_interval() * 1000))
        self.time_scroll.setValue(int(round(canvas.play_position * 1000)))
        self.time_scroll.blockSignals(False)

    def on_time_scrolled(self, value):
        self.pause_playback()
        self.current_time = value / 1000.0
        self.canvas.set_play_position(self.current_time)
        self.update_time_label()

    def make_label(self, text):
        label = QLabel(text)
        return label

    def build_top_controls(self):
        bar = QFrame()
        bar.setObjectName("topControlBar")
        bar.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )

        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 7, 12, 7)
        layout.setSpacing(8)

        # 左上角：音符类型改为一排互斥单选按钮，顺序固定。
        type_label = QLabel("音符类型")
        self.note_type_label = type_label
        type_label.setStyleSheet(
            f"color: {theme_colors(self.color_scheme)['muted']}; "
            "font-weight: bold;")
        layout.addWidget(type_label)
        self.note_type_group = QButtonGroup(bar)
        self.note_type_group.setExclusive(True)
        self.note_type_buttons = {}
        for index, (mode, text) in enumerate(NOTE_TYPE_CHOICES, start=1):
            button = QPushButton(text)
            button.setObjectName("noteTypeButton")
            button.setCheckable(True)
            tooltip = (
                ("常规轨道键型" if mode in NORMAL_NOTE_MODES
                 else "天键轨道键型") + f"（数字键 {index}）")
            if mode in ("yellow", "sky_white"):
                tooltip += "。在轨道空白处按住左键拖动可快速布键，一次拖动中每个时间行最多布一个键；单击可在同一行布置多个"
            button.setToolTip(tooltip)
            button.clicked.connect(
                lambda checked, value=mode:
                self.on_note_type_button(value) if checked else None)
            self.note_type_group.addButton(button)
            self.note_type_buttons[mode] = button
            layout.addWidget(button)
        self.note_type_buttons[self.canvas.note_mode].setChecked(True)
        layout.addSpacing(8)
        layout.addStretch(1)

        self.play_button = QPushButton("播放")
        self.pause_button = QPushButton("暂停")
        self.rewind_button = QPushButton("回到开头")
        for button in (self.play_button, self.pause_button, self.rewind_button):
            button.setMinimumWidth(76)
            layout.addWidget(button)
        self.rewind_button.setMinimumWidth(96)
        self.preview_rate = 1.0
        self.slow_button = QPushButton("慢放 · 原速")
        self.slow_button.setToolTip("仅调整编辑器内的试听和谱面播放速度")
        rate_menu = QMenu(self.slow_button)
        for label, rate in (("原速", 1.0), ("0.75x", 0.75), ("0.5x", 0.5)):
            action = rate_menu.addAction(label)
            action.setData(rate)
        rate_menu.triggered.connect(self.change_preview_rate)
        self.slow_button.setMenu(rate_menu)
        layout.addWidget(self.slow_button)
        self.play_button.setToolTip("播放 / 继续（空格）")
        self.pause_button.setToolTip("暂停（空格）")
        self.rewind_button.setToolTip("停止播放并把播放位置移回开头（00:00.00）")

        self.time_label = QLabel("00:00.00")
        self.time_label.setObjectName("timeLabel")
        self.time_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.time_label.setMinimumWidth(96)
        layout.addSpacing(8)
        layout.addWidget(self.time_label)
        # 绿线所在时刻的事件数值
        self.value_label = QLabel()
        self.value_label.setMinimumWidth(220)
        layout.addSpacing(8)
        layout.addWidget(self.value_label)
        layout.addStretch(1)

        self.play_button.clicked.connect(self.start_playback)
        self.pause_button.clicked.connect(self.pause_playback)
        self.rewind_button.clicked.connect(self.rewind_to_start)
        return bar

    def build_sidebar(self):
        sidebar = QFrame()
        sidebar.setObjectName("sidebarFrame")

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(9)

        heading = QLabel("功能面板")
        heading.setStyleSheet("font-size: 16px; font-weight: bold;")
        layout.addWidget(heading)

        self.preview_button = QPushButton(PREVIEW_BUTTON_TEXT)
        self.preview_button.setToolTip("从判定线所在时间自动游玩，包含尚未保存的修改")
        self.preview_button.setMinimumHeight(38)
        self.preview_button.clicked.connect(self.preview_chart)
        layout.addWidget(self.preview_button)

        # 小窗口 / 高 DPI 下内容可能比侧栏高：放进滚动区，避免把窗口撑高或裁掉控件。
        self.sidebar_scroll = QScrollArea()
        self.sidebar_scroll.setObjectName("sidebarScroll")
        self.sidebar_scroll.setWidgetResizable(True)
        self.sidebar_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.sidebar_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.sidebar_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.sidebar_scroll.viewport().setObjectName("sidebarScrollViewport")
        scroll_content = QWidget()
        scroll_content.setObjectName("sidebarScrollContent")
        sections_layout = QVBoxLayout(scroll_content)
        sections_layout.setContentsMargins(0, 0, 0, 0)
        sections_layout.setSpacing(9)
        self.sidebar_scroll.setWidget(scroll_content)
        layout.addWidget(self.sidebar_scroll, 1)

        self.sections = []
        self.open_section = None

        # 音乐信息
        music = AccordionSection("音乐信息")
        self.sections.append(music)

        self.song_fields = {}
        for key, caption in {"name": "歌曲名称", **library.CREDIT_FIELDS}.items():
            row = QHBoxLayout()
            label = self.make_label(caption)
            label.setMinimumWidth(68)
            row.addWidget(label)
            field = QLineEdit()
            field.setPlaceholderText("未命名" if key == "name" else "选填")
            field.setAccessibleName(caption)
            row.addWidget(field, 1)
            music.add_layout(row)
            self.song_fields[key] = field
        self.song_fields["name"].textChanged.connect(self.update_song_title)

        music.add_widget(self.make_label("BPM"))
        self.bpm_spin = QSpinBox()
        self.bpm_spin.setRange(30, MAX_BPM)
        self.bpm_spin.setValue(120)
        music.add_widget(self.bpm_spin)

        music.add_widget(self.make_label("音乐偏移（毫秒）"))
        self.music_offset_spin = QSpinBox()
        self.music_offset_spin.setRange(
            -MUSIC_OFFSET_LIMIT_MS, MUSIC_OFFSET_LIMIT_MS)
        self.music_offset_spin.setSingleStep(1)
        self.music_offset_spin.setSuffix(" ms")
        self.music_offset_spin.setValue(0)
        self.music_offset_spin.setToolTip(
            "调整节拍线相对音乐的位置，用来把节拍线与音乐对齐。\n"
            "正数：节拍线后移（更晚）；负数：节拍线提早（更早）。\n"
            "放置、拖动、粘贴音符和事件时会吸附到偏移后的节拍线。")
        music.add_widget(self.music_offset_spin)
        self.music_offset_hint = QLabel("节拍线不偏移")
        self.music_offset_hint.setStyleSheet(
            f"color: {theme_colors(self.color_scheme)['hint_muted']}; "
            "font-size: 11px;")
        self.music_offset_hint.setWordWrap(True)
        music.add_widget(self.music_offset_hint)

        music.add_widget(self.make_label("谱面长度（秒）"))
        self.duration_spin = QSpinBox()
        self.duration_spin.setRange(5, 600)
        self.duration_spin.setValue(30)
        music.add_widget(self.duration_spin)

        self.cover_preview = QLabel()
        self.cover_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_preview.setFixedHeight(96)
        music.add_widget(self.cover_preview)
        cover_button = QPushButton("更换封面")
        cover_button.clicked.connect(self.change_cover)
        music.add_widget(cover_button)
        self.music_name = QLabel()
        self.music_name.setWordWrap(True)
        music.add_widget(self.music_name)
        music_button = QPushButton("更换音乐")
        music_button.clicked.connect(self.change_music)
        music.add_widget(music_button)
        self.clip_button = QPushButton("设置歌曲试听片段")
        self.clip_button.setToolTip("设置导出后在游戏选曲界面自动播放的音乐片段")
        self.clip_button.clicked.connect(self.edit_preview_clip)
        music.add_widget(self.clip_button)
        self.clip_label = QLabel()
        self.clip_label.setWordWrap(True)
        music.add_widget(self.clip_label)
        sections_layout.addWidget(music)

        # 谱面
        chart = AccordionSection("谱面")
        self.sections.append(chart)

        chart.add_widget(self.make_label("栅栏份数（4～60）"))
        self.fence_spin = QSpinBox()
        self.fence_spin.setRange(4, 60)
        self.fence_spin.setValue(8)
        chart.add_widget(self.fence_spin)

        self.undo_button = QPushButton("撤回刚刚的行动")
        self.undo_button.setToolTip("撤回上一步谱面编辑（方向键 ←）")
        self.redo_button = QPushButton("取消撤回")
        self.redo_button.setToolTip("恢复刚才撤回的编辑（方向键 →）")
        self.undo_button.clicked.connect(self.canvas.undo)
        self.redo_button.clicked.connect(self.canvas.redo)
        chart.add_widget(self.undo_button)
        chart.add_widget(self.redo_button)
        self.canvas.historyChanged.connect(self.sync_history_buttons)

        zoom_header = QHBoxLayout()
        zoom_header.addWidget(self.make_label("谱面缩放（纵向）"))
        zoom_header.addStretch(1)
        self.zoom_value_label = QLabel("100%")
        self.zoom_value_label.setStyleSheet(
            f"color: {theme_colors(self.color_scheme)['accent_label']}; "
            "font-weight: bold;")
        zoom_header.addWidget(self.zoom_value_label)
        chart.add_layout(zoom_header)

        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(MIN_ZOOM, MAX_ZOOM)
        self.zoom_slider.setSingleStep(5)
        self.zoom_slider.setPageStep(20)
        self.zoom_slider.setValue(DEFAULT_ZOOM)
        self.zoom_slider.setToolTip(
            f"纵向缩放时间密度（{MIN_ZOOM}%～{MAX_ZOOM}%）。"
            "未按住天键时在画布上滚轮缩放，"
            "Ctrl+滚轮以鼠标所在时刻为中心缩放。\n"
            "按住左键点住天键时，滚轮改为调该键的高度。")
        chart.add_widget(self.zoom_slider)

        zoom_buttons = QHBoxLayout()
        self.zoom_out_button = QPushButton("−")
        self.zoom_out_button.setFixedWidth(38)
        self.zoom_out_button.setToolTip("纵向缩小（Ctrl+-）")
        self.zoom_reset_button = QPushButton("重置 100%")
        self.zoom_reset_button.setToolTip("恢复 100% 缩放（Ctrl+0）")
        self.zoom_in_button = QPushButton("＋")
        self.zoom_in_button.setFixedWidth(38)
        self.zoom_in_button.setToolTip("纵向放大（Ctrl+=）")
        zoom_buttons.addWidget(self.zoom_out_button)
        zoom_buttons.addWidget(self.zoom_reset_button, 1)
        zoom_buttons.addWidget(self.zoom_in_button)
        chart.add_layout(zoom_buttons)

        delete_button = QPushButton("删除选中项")
        delete_button.setToolTip("删除选中的音符、天键和事件（Delete / 退格键）")
        chart.add_widget(delete_button)
        reset_layout_button = QPushButton("恢复默认轨道布局")
        reset_layout_button.setToolTip(
            "恢复默认位置、大小、叠放顺序与展开状态；不影响谱面内容和缩放")
        reset_layout_button.clicked.connect(self.reset_track_layout)
        chart.add_widget(reset_layout_button)
        sections_layout.addWidget(chart)

        # 批量：复制、剪切、粘贴单独归为一组
        batch = AccordionSection("批量")
        self.sections.append(batch)
        copy_button = QPushButton("复制选中项")
        cut_button = QPushButton("剪切选中项")
        paste_button = QPushButton("粘贴")
        to_short_button = QPushButton("选中常规键转为短键")
        to_yellow_button = QPushButton("选中常规键转为黄键")
        sky_height_button = QPushButton("批量修改天键高度")
        self.sky_height_order_hint = QLabel()
        self.sky_height_order_hint.setWordWrap(True)
        self.sky_height_order_hint.setStyleSheet(
            f"color: {theme_colors(self.color_scheme)['hint_accent']}; "
            "padding: 2px 4px;")
        self.sky_height_order_hint.hide()
        copy_button.setToolTip("右键拖动可跨轨道框选，Ctrl+C 复制整组。\n从天键上起框时按住 Shift。")
        cut_button.setToolTip("复制选中的内容并将它们从谱面删除（Ctrl+X）")
        paste_button.setToolTip("Ctrl+V 将整组粘贴到各自轨道，最早一项对齐绿线或上方最近的网格线。")
        to_short_button.setToolTip(
            "将选中的常规轨道音符转换为当前细分长度的短键。")
        to_yellow_button.setToolTip(
            "将选中的常规轨道音符转换为当前细分长度的黄键。")
        batch.add_widget(copy_button)
        batch.add_widget(cut_button)
        batch.add_widget(paste_button)
        mirror_button = QPushButton("将选中音符镜像翻转")
        mirror_button.setToolTip("按判定时的轨道中线左右翻转选中的常规键和天键，保留时长、高度与连线。")
        mirror_button.clicked.connect(self.mirror_selected_notes)
        batch.add_widget(mirror_button)
        mirror_copy_button = QPushButton("镜像复制")
        mirror_copy_button.setToolTip("保留原音符，在轨道另一侧复制选中的音符和选区内的天键连线。")
        mirror_copy_button.clicked.connect(self.mirror_copy_selected_notes)
        batch.add_widget(mirror_copy_button)
        batch.add_widget(to_short_button)
        batch.add_widget(to_yellow_button)
        self.template_button = QPushButton("天键模板")
        self.template_button.clicked.connect(self.open_sky_templates)
        batch.add_widget(self.template_button)
        self.canvas.templateHint.connect(self.sync_sky_height_order_hint)
        sky_height_button.setToolTip(
            "为多个已选天键设置起始高度和结束高度，并按格数或划过顺序等差分配。")
        batch.add_widget(sky_height_button)
        batch.add_widget(self.sky_height_order_hint)
        sections_layout.addWidget(batch)

        # 文件
        files = AccordionSection("文件")
        self.sections.append(files)
        self.export_button = QPushButton("导出为 ZIP 游戏包")
        self.export_button.setToolTip(
            "把当前谱面导出为 chart.json，并打包原始音乐、封面和读取说明；"
            "需要已经选择音乐和封面")
        self.export_button.clicked.connect(self.export_game_package)
        files.add_widget(self.export_button)
        save_button = QPushButton("保存至我的谱面库并退出")
        save_button.clicked.connect(self.save_and_exit)
        files.add_widget(save_button)
        sections_layout.addWidget(files)

        # 设置（应用级音量设置，独立于谱面内容）
        settings = AccordionSection("设置")
        self.sections.append(settings)
        self.music_volume_slider, self.music_volume_value_label = (
            self.add_volume_control(
                settings, "音乐音量", self.music_volume,
                self.on_music_volume_changed))
        self.hit_volume_slider, self.hit_volume_value_label = (
            self.add_volume_control(
                settings, "打击音效音量", self.hit_volume,
                self.on_hit_volume_changed))
        sections_layout.addWidget(settings)

        sections_layout.addStretch(1)

        # 手风琴：同一时间只允许展开一个分类。
        for section in self.sections:
            section.button.toggled.connect(
                lambda checked, current=section: self.on_section_toggled(
                    current, checked
                )
            )

        self.bpm_spin.valueChanged.connect(self.on_bpm_changed)
        self.music_offset_spin.valueChanged.connect(
            self.on_music_offset_changed)
        self.duration_spin.valueChanged.connect(self.on_duration_changed)
        self.fence_spin.valueChanged.connect(self.canvas.set_fence_count)
        self.zoom_slider.valueChanged.connect(self.on_zoom_slider_changed)
        self.zoom_in_button.clicked.connect(self.zoom_in)
        self.zoom_out_button.clicked.connect(self.zoom_out)
        self.zoom_reset_button.clicked.connect(self.reset_zoom)

        copy_button.clicked.connect(self.copy_notes)
        cut_button.clicked.connect(self.cut_notes)
        paste_button.clicked.connect(self.paste_notes)
        to_short_button.clicked.connect(
            lambda: self.convert_selected_notes("short"))
        to_yellow_button.clicked.connect(
            lambda: self.convert_selected_notes("yellow"))
        sky_height_button.clicked.connect(self.edit_selected_sky_heights)
        delete_button.clicked.connect(self.canvas.delete_selected)

        return sidebar

    def add_volume_control(self, section, caption, value, handler):
        """在设置分组里加入一行带百分比读数的 0～100 音量滑块。"""
        header = QHBoxLayout()
        header.addWidget(QLabel(caption))
        header.addStretch(1)
        percent_label = QLabel(f"{int(value)}%")
        percent_label.setStyleSheet(
            f"color: {theme_colors(self.color_scheme)['accent_label']}; "
            "font-weight: bold;")
        percent_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        percent_label.setMinimumWidth(42)
        header.addWidget(percent_label)
        section.add_layout(header)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(0, 100)
        slider.setSingleStep(1)
        slider.setPageStep(5)
        slider.setValue(int(value))
        slider.setToolTip(f"{caption}（0～100%）")
        slider.valueChanged.connect(handler)
        section.add_widget(slider)
        return slider, percent_label

    def sync_history_buttons(self):
        """撤回/取消撤回按钮只在对应历史栈有内容时可点。"""
        if hasattr(self, "undo_button"):
            self.undo_button.setEnabled(self.canvas.can_undo())
        if hasattr(self, "redo_button"):
            self.redo_button.setEnabled(self.canvas.can_redo())

    def apply_color_scheme(self, name):
        self.color_scheme = normalize_color_scheme(name)
        colors = theme_colors(self.color_scheme)
        self.canvas.set_color_scheme(self.color_scheme)
        self.setStyleSheet(app_style_for_theme(self.color_scheme))
        if hasattr(self, "note_type_label"):
            self.note_type_label.setStyleSheet(
                f"color: {colors['muted']}; font-weight: bold;")
        if hasattr(self, "music_offset_hint"):
            self.music_offset_hint.setStyleSheet(
                f"color: {colors['hint_muted']}; font-size: 11px;")
        if hasattr(self, "zoom_value_label"):
            self.zoom_value_label.setStyleSheet(
                f"color: {colors['accent_label']}; font-weight: bold;")
        if hasattr(self, "sky_height_order_hint"):
            self.sky_height_order_hint.setStyleSheet(
                f"color: {colors['hint_accent']}; padding: 2px 4px;")
        for label_name in ("music_volume_value_label",
                           "hit_volume_value_label"):
            label = getattr(self, label_name, None)
            if label is not None:
                label.setStyleSheet(
                    f"color: {colors['accent_label']}; font-weight: bold;")

    def on_section_toggled(self, section, checked):
        if checked:
            for other in self.sections:
                if other is not section:
                    other.collapse()
            self.open_section = section
        elif self.open_section is section:
            self.open_section = None

    # ----------------------------
    # 设置响应
    # ----------------------------

    def on_bpm_changed(self, value):
        self.canvas.set_bpm(value)

    def on_music_offset_changed(self, value):
        self.canvas.set_music_offset_ms(value)
        if value > 0:
            self.music_offset_hint.setText(f"节拍线后移 {value} ms")
        elif value < 0:
            self.music_offset_hint.setText(f"节拍线提早 {abs(value)} ms")
        else:
            self.music_offset_hint.setText("节拍线不偏移")

    def read_volume_setting(self, key, default=100):
        """读取 0～100 的音量设置；损坏或越界时回到默认值。"""
        try:
            value = int(self.settings.value(key, default))
        except (TypeError, ValueError):
            value = default
        return max(0, min(100, value))

    def apply_audio_volumes(self):
        self.audio.music_volume = self.music_volume
        self.audio.hit_volume = self.hit_volume

    def on_music_volume_changed(self, value):
        self.music_volume = int(value)
        self.music_volume_value_label.setText(f"{self.music_volume}%")
        self.settings.setValue("audio/music_volume", self.music_volume)
        self.apply_audio_volumes()

    def on_hit_volume_changed(self, value):
        self.hit_volume = int(value)
        self.hit_volume_value_label.setText(f"{self.hit_volume}%")
        self.settings.setValue("audio/hit_volume", self.hit_volume)
        self.apply_audio_volumes()

    def on_duration_changed(self, value):
        self.canvas.set_duration(value)
        self.current_time = min(self.current_time, float(value))
        self.canvas.set_play_position(self.current_time)

    def on_note_type_button(self, mode):
        """点击左上角互斥按钮，切换当前键型。"""
        if mode not in self.note_type_buttons:
            return
        self.canvas.set_note_mode(mode)
        self.sync_note_type_buttons(mode)

    def sync_note_type_buttons(self, mode):
        """画布点击另一条轨道后，同步高亮当前生效的键型按钮。"""
        button = self.note_type_buttons.get(mode)
        if button is not None and not button.isChecked():
            button.setChecked(True)

    def on_zoom_slider_changed(self, value):
        self.canvas.set_zoom(value)

    def on_zoom_requested(self, factor):
        """滚轮缩放：以绿线为基准。滑块变化时会更新画布。"""
        self.zoom_slider.setValue(
            int(round(self.canvas.pixels_per_second * factor)))

    def sync_zoom_controls(self):
        value = self.canvas.pixels_per_second
        self.zoom_slider.blockSignals(True)
        self.zoom_slider.setValue(value)
        self.zoom_slider.blockSignals(False)
        self.zoom_value_label.setText(f"{value}%")

    def zoom_in(self):
        self.zoom_slider.setValue(
            int(round(self.canvas.pixels_per_second * WHEEL_ZOOM_FACTOR)))

    def zoom_out(self):
        self.zoom_slider.setValue(
            int(round(self.canvas.pixels_per_second / WHEEL_ZOOM_FACTOR)))

    def reset_zoom(self):
        self.zoom_slider.setValue(DEFAULT_ZOOM)

    # ----------------------------
    # 播放控制
    # ----------------------------

    def scroll_chart_down(self):
        """↑ 方向键：谱面向下落——时间前进一格细分，不开始播放。"""
        self._scroll_chart(1)

    def scroll_chart_up(self):
        """↓ 方向键：谱面向上回移——时间后退一格细分，不开始播放。"""
        self._scroll_chart(-1)

    def _scroll_chart(self, direction):
        self.pause_playback()
        step = self.canvas.get_time_interval()
        new_time = self.current_time + direction * step
        new_time = max(0.0, min(float(self.canvas.duration), new_time))
        self.current_time = new_time
        self.canvas.set_play_position(new_time)
        self.update_time_label()

    def change_preview_rate(self, action):
        playing = self.is_playing
        if playing:
            self.pause_playback()
        self.preview_rate = action.data()
        self.slow_button.setText(f"慢放 · {action.text()}")
        if playing and self.current_time < self.canvas.duration:
            self.start_playback()

    def refresh_hit_times(self):
        if self.is_playing:
            self.audio.set_notes(self.canvas.notes, self.canvas.sky_notes)

    def start_playback(self):
        if self.is_playing:
            return
        if self.current_time >= self.canvas.duration:
            self.current_time = 0.0
            self.canvas.set_play_position(0.0)
            self.update_time_label()
        self.is_playing = True
        self.refresh_hit_times()
        self.timer.start()
        self.audio.start(self.current_time, self.preview_rate)

    def pause_playback(self):
        if self.is_playing:
            self.current_time = min(self.audio.position(), self.canvas.duration)
            self.is_playing = False
            self.audio.stop()
            self.canvas.set_play_position(self.current_time)
            self.update_time_label()
        self.timer.stop()

    def toggle_playback(self):
        """空格快捷键：播放中则暂停，否则从当前位置开始/继续播放。"""
        if self.is_playing:
            self.pause_playback()
        else:
            self.start_playback()

    def rewind_to_start(self):
        """按钮“回到开头”：停止播放并把当前位置重置到 0 秒。"""
        self.pause_playback()
        self.current_time = 0.0
        self.canvas.set_play_position(0.0)
        self.update_time_label()

    def update_playback(self):
        if not self.is_playing:
            return

        self.audio.pump()
        if not self.is_playing:
            return
        position = self.audio.position()
        if position <= self.current_time:
            return  # 等待解码或缓冲时无需反复重绘同一帧。
        self.current_time = position
        if self.current_time >= self.canvas.duration:
            self.pause_playback()
            return

        self.canvas.set_play_position(self.current_time)
        self.update_time_label()

    def on_playhead_dragged(self, position):
        # 手动拖动时暂停播放，并同步时间显示。
        self.pause_playback()
        self.current_time = position
        self.canvas.set_play_position(position)
        self.update_time_label()

    def update_time_label(self):
        minutes = int(self.current_time // 60)
        seconds = self.current_time % 60
        self.time_label.setText(f"{minutes:02d}:{seconds:05.2f}")

    # ----------------------------
    # 编辑操作
    # ----------------------------

    def copy_notes(self):
        copied = self.canvas.copy_selected()
        if any(copied.get(kind) for kind in ("notes", "events", "sky_notes")):
            self.clipboard_notes = copied

    def cut_notes(self):
        """剪切选中项：先保存到内部剪贴板，再仅删除选中的内容。"""
        copied = self.canvas.copy_selected()
        if not any(copied.get(kind)
                   for kind in ("notes", "events", "sky_notes")):
            return
        self.clipboard_notes = copied
        self.canvas.delete_selected()

    def paste_notes(self):
        skipped = self.canvas.paste_notes(self.clipboard_notes)
        if skipped:
            QMessageBox.information(
                self, "部分内容未粘贴",
                f"有 {skipped} 项超出谱面长度或与现有事件重叠，已跳过。")

    def mirror_selected_notes(self):
        if not self.canvas.mirror_selected_notes():
            QMessageBox.information(self, "没有选中音符", "请先选中要左右翻转的常规键或天键。")

    def mirror_copy_selected_notes(self):
        if not self.canvas.mirror_selected_notes(duplicate=True):
            QMessageBox.information(self, "没有选中音符", "请先选中要镜像复制的常规键或天键。")

    def convert_selected_notes(self, kind):
        converted = self.canvas.convert_selected_notes(kind)
        if not converted:
            QMessageBox.information(
                self, "没有选中键", "请先在常规轨道中选中要转换的音符。")

    def sync_sky_height_order_hint(self, message):
        self.sky_height_order_hint.setText(message)
        self.sky_height_order_hint.setVisible(bool(message))

    def open_sky_templates(self):
        self.pause_playback()
        self.canvas.cancel_sky_height_order()
        self.canvas.cancel_template()
        dialog = TemplateDialog(self)
        dialog.exec()
        dialog.deleteLater()
        self.canvas.setFocus()

    def edit_selected_sky_heights(self):
        self.canvas.cancel_template()
        if self.canvas.sky_height_order is not None:
            self.canvas.cancel_sky_height_order()
        selected = sorted(
            index for index in self.canvas.selected_sky_notes
            if 0 <= index < len(self.canvas.sky_notes))
        if not selected:
            QMessageBox.information(
                self, "没有选中天键", "请先选中要修改的天键。")
            return

        dialog = QDialog(self)
        dialog.setWindowTitle("批量修改天键高度")
        form = QFormLayout()
        start_spin = SkyHeightSpinBox()
        end_spin = SkyHeightSpinBox()
        for spin in (start_spin, end_spin):
            spin.setRange(SKY_MIN_HEIGHT, SKY_MAX_HEIGHT)
            spin.setDecimals(SKY_HEIGHT_DECIMALS)
            spin.setSingleStep(SKY_DIALOG_STEP)
        start_spin.setValue(self.canvas.sky_notes[selected[0]]["height"])
        end_spin.setValue(self.canvas.sky_notes[selected[-1]]["height"])
        form.addRow("起始高度", start_spin)
        form.addRow("结束高度", end_spin)

        by_grid = QRadioButton("通过格数")
        by_order = QRadioButton("通过顺序")
        by_grid.setChecked(True)
        method_group = QButtonGroup(dialog)
        method_group.addButton(by_grid)
        method_group.addButton(by_order)
        method_row = QHBoxLayout()
        method_row.addWidget(by_grid)
        method_row.addWidget(by_order)
        method_row.addStretch(1)
        explanation = QLabel("每格或相邻顺序位置间的高度差保持相等。")
        explanation.setWordWrap(True)

        layout = QVBoxLayout(dialog)
        layout.addLayout(form)
        layout.addLayout(method_row)
        layout.addWidget(explanation)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("应用")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        if by_grid.isChecked():
            self.canvas.apply_selected_sky_heights_by_grid(
                start_spin.value(), end_spin.value())
        elif not self.canvas.start_sky_height_order(
                start_spin.value(), end_spin.value()):
            QMessageBox.information(
                self, "选中的天键不足", "通过顺序需要至少选中两个天键。")

def main():
    # 从桌面启动；直接运行 main.py 或 menu.py 效果相同。
    import menu
    menu.main()


if __name__ == "__main__":
    main()
