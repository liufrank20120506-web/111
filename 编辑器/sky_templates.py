"""演示判定面上的天键轨迹。模板的时间和空间分开记录。"""

import json
import math

from PySide6.QtCore import Qt, QPointF, QSize, QSettings
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QInputDialog, QLabel, QListWidget,
    QLineEdit, QListWidgetItem, QMessageBox, QPushButton, QSpinBox, QStackedWidget,
    QVBoxLayout,
)

# 对应 tunnel_chart.gd 的 _sky_note_center，按 1280×720 判定面等比例换算。
MARGIN = 31.9 * 6 / 1.3 + 5
WIDTH = min(1280 * 6 / 7, 1280 - 2 * MARGIN)
STEP = min(53, (310 - MARGIN) / 4)
STORE = "templates/sky_v1"


def _pattern(name, coords, links=None, *, wide=False):
    # 输入坐标以屏幕中心为原点、向下为正。每个点的时间由书写顺序决定。
    xs, ys = zip(*coords)
    cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
    width = WIDTH * .95 if wide else STEP * 7.6
    scale = min(width / (max(xs) - min(xs)), STEP * 7.6 / (max(ys) - min(ys)))
    notes = [dict(x_norm=0.5 + (x - cx) * scale / WIDTH,
                  height=4 - (y - cy) * scale / STEP, kind="sky_white",
                  beat=i / (len(coords) - 1)) for i, (x, y) in enumerate(coords)]
    if links is None:
        links = [(i, (i + 1) % len(coords)) for i in range(len(coords))]
    return dict(name=name, notes=notes, links=links)


def builtins():
    angles = [math.tau * i / 16 for i in range(16)]
    circle = [(math.sin(t), -math.cos(t)) for t in angles]
    heart = [(0,-2),(1.5,-3.6),(3.5,-4),(5,-3),(5.6,-1.2),(5,0.7),
             (3.5,2.2),(1.8,3.8),(0,5.5),(-1.8,3.8),(-3.5,2.2),(-5,0.7),
             (-5.6,-1.2),(-5,-3),(-3.5,-4),(-1.5,-3.6)]
    star = [(r * math.sin(i * math.pi / 5), -r * math.cos(i * math.pi / 5))
            for i, r in enumerate([1, 0.46] * 5)]
    return [
        _pattern("顺时针圆", circle),
        _pattern("逆时针圆", [(-x, y) for x, y in circle]),
        _pattern("爱心", heart), _pattern("五角星", star),
        *(letter_pattern(ch) for ch in "ABCD"),
    ]


def _letter_strokes():
    # 每条折线是一笔。同一字母内相同的坐标共用一个天键，分笔处不补线。
    a = [(-3.6,4),(-2.7,2),(-1.8,0),(-.9,-2),(0,-4),
         (.9,-2),(1.8,0),(2.7,2),(3.6,4),(0,0)]
    b = [(0,4),(0,2),(0,0),(0,-2),(0,-4),(2,-4),(4,-4),(5.5,-3),
         (5.5,-1.5),(4,0),(2,0),(5.5,1),(5.8,2.5),(4.5,4),(2.3,4)]
    c = [(3.6 * math.cos(t), 4 * math.sin(t))
         for t in (math.radians(-43 - 274 * i / 12) for i in range(13))]
    d = [(0,4),(0,2),(0,0),(0,-2),(0,-4),(2,-4),(4,-3.7),(5.5,-2.4),
         (6,0),(5.5,2.4),(4,3.7),(2,4)]
    oval = [(3,0),(5,.5),(6,2),(6,4),(6,6),(5,7.5),(3,8),
            (1,7.5),(0,6),(0,4),(0,2),(1,.5),(3,0)]
    p = [(0,8),(0,6),(0,4),(0,2),(0,0),(2,0),(4,0),(5.5,.6),
         (6,2),(5.5,3.4),(4,4),(2,4),(0,4)]
    return {
        "A": [a[:9], [a[2], a[9], a[6]]],
        "B": [b[:11] + [b[2]], [b[9]] + b[11:] + [b[0]]],
        "C": [c],
        "D": [d + [d[0]]],
        "E": [[(6,0),(4,0),(2,0),(0,0),(0,2),(0,4),(0,6),(0,8),(2,8),(4,8),(6,8)],
              [(0,4),(2.5,4),(5,4)]],
        "F": [[(0,8),(0,6),(0,4),(0,2),(0,0),(2,0),(4,0),(6,0)], [(0,4),(2.5,4),(5,4)]],
        "G": [[(6,1.5),(5,.5),(3,0),(1,.5),(0,2),(0,4),(0,6),(1,7.5),(3,8),
               (5,7.5),(6,6),(6,4),(3.5,4)]],
        "H": [[(0,0),(0,2),(0,4),(0,6),(0,8)], [(0,4),(2,4),(4,4),(6,4)],
              [(6,0),(6,2),(6,4),(6,6),(6,8)]],
        "I": [[(0,0),(2,0),(4,0)], [(2,0),(2,2),(2,4),(2,6),(2,8)], [(0,8),(2,8),(4,8)]],
        "J": [[(1,0),(3,0),(5,0)], [(5,0),(5,2),(5,4),(5,6),(4,7.5),(2.5,8),(1,7.5),(0,6)]],
        "K": [[(0,0),(0,2),(0,4.5),(0,6.5),(0,8)], [(6,0),(4,1.5),(2,3),(0,4.5)],
              [(2,3),(3.4,4.7),(4.7,6.3),(6,8)]],
        "L": [[(0,0),(0,2),(0,4),(0,6),(0,8),(2,8),(4,8),(6,8)]],
        "M": [[(0,8),(0,6),(0,4),(0,2),(0,0),(2,2.5),(4,5),(6,2.5),(8,0),(8,2),(8,4),(8,6),(8,8)]],
        "N": [[(0,8),(0,6),(0,4),(0,2),(0,0),(1.5,2),(3,4),(4.5,6),(6,8),(6,6),(6,4),(6,2),(6,0)]],
        "O": [oval],
        "P": [p],
        "Q": [oval, [(3.5,5),(5,7.5),(6.5,9)]],
        "R": [p, [(2,4),(4,6),(6,8)]],
        "S": [[(6,1),(4.5,0),(2,0),(.5,.7),(0,2),(1,3.4),(3,4),
               (5,4.6),(6,6),(5.5,7.3),(4,8),(1.5,8),(0,7)]],
        "T": [[(0,0),(1.5,0),(3,0),(4.5,0),(6,0)], [(3,0),(3,2),(3,4),(3,6),(3,8)]],
        "U": [[(0,0),(0,2),(0,4),(0,6),(1,7.5),(3,8),(5,7.5),(6,6),(6,4),(6,2),(6,0)]],
        "V": [[(0,0),(.75,2),(1.5,4),(2.25,6),(3,8),(3.75,6),(4.5,4),(5.25,2),(6,0)]],
        "W": [[(0,0),(.5,2),(1,4),(1.5,6),(2,8),(3,5.5),(4,3),(5,5.5),(6,8),(6.5,6),(7,4),(7.5,2),(8,0)]],
        "X": [[(0,0),(1.5,2),(3,4),(4.5,6),(6,8)], [(6,0),(4.5,2),(3,4),(1.5,6),(0,8)]],
        "Y": [[(0,0),(1.5,2),(3,4),(4.5,2),(6,0)], [(3,4),(3,6),(3,8)]],
        "Z": [[(0,0),(2,0),(4,0),(6,0),(4.5,2),(3,4),(1.5,6),(0,8),(2,8),(4,8),(6,8)]],
    }


LETTERS = _letter_strokes()
MAX_LETTERS = 6


def letter_pattern(text):
    if not 1 <= len(text) <= MAX_LETTERS or not text.isascii() or not text.isalpha():
        raise ValueError(f"请输入 1–{MAX_LETTERS} 个英文字母（A–Z）")
    text = text.upper()
    coords, links = [], []
    left = 0
    for ch in text:
        strokes = LETTERS[ch]
        xs, ys = zip(*(pt for stroke in strokes for pt in stroke))
        x0, y0 = min(xs), min(ys)
        factor = 8 / (max(ys) - y0)
        ids = {}
        for stroke in strokes:
            previous = None
            for point in stroke:
                if point not in ids:
                    ids[point] = len(coords)
                    x, y = point
                    coords.append((left + (x - x0) * factor, (y - y0) * factor))
                if previous is not None:
                    links.append((previous, ids[point]))
                previous = ids[point]
        left += (max(xs) - x0) * factor + 2.5
    return _pattern("字母 " + text, coords, links, wide=len(text) > 1)


def capture(canvas, name):
    selected = sorted((canvas.sky_notes[i] for i in canvas.selected_sky_notes),
                      key=lambda n: (n["start"], n["uid"]))
    ids = {n["uid"]: i for i, n in enumerate(selected)}
    beat = 60 / canvas.bpm
    notes = [dict(kind=n["kind"], height=n["height"], x_norm=n["x_norm"],
                  beat=(n["start"] - selected[0]["start"]) / beat,
                  length=n["duration"] / beat) for n in selected]
    links = [(ids[a], ids[b]) for a, b in sorted(canvas.sky_connection_ids())
             if a in ids and b in ids]
    return dict(name=name, notes=notes, links=links)


def layout(pattern, center, scale, beats, bpm, interval):
    """整体平移到落点，靠近边缘时移动整组，避免逐点截断图形。"""
    notes = pattern["notes"]
    xs = [n["x_norm"] for n in notes]
    hs = [n["height"] for n in notes]
    mid = (min(xs) + max(xs)) / 2
    half = (max(xs) - min(xs)) * scale / 2
    if half > 0.5 + 1e-9 or (max(hs) - min(hs)) * scale > 8 + 1e-9:
        raise ValueError("图形超出天键范围，请调小尺寸。")
    x0 = mid if center is None else center
    x0 = min(1 - half, max(half, x0))
    hmid = (min(hs) + max(hs)) / 2
    h0 = min(8 - (max(hs) - hmid) * scale, max((hmid - min(hs)) * scale, hmid))
    seconds = 60 / bpm
    span = max(n["beat"] for n in notes)
    if beats is None:
        # 默认在 0.5 秒预览窗口内展示整幅图；自定义模板沿用保存时的相对拍数。
        unit = seconds if "length" in notes[0] else min(seconds, 0.45)
    else:
        unit = beats * seconds / span if span else 0
    length = min(interval, unit / max(1, len(notes) - 1)) if unit else interval
    return [dict(kind=n["kind"], x_norm=x0 + (n["x_norm"] - mid) * scale,
                 height=round(h0 + (n["height"] - hmid) * scale, 6),
                 start=n["beat"] * unit,
                 duration=n["length"] * seconds if "length" in n else length)
            for n in notes]


def _preview(pattern, width=120, height=88):
    image = QPixmap(width * 2, height * 2)
    image.setDevicePixelRatio(2)
    image.fill(QColor("#242F43"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    coords = [(n["x_norm"] * WIDTH, -n["height"] * STEP) for n in pattern["notes"]]
    xs, ys = zip(*coords)
    scale = min((width - 16) / max(1, max(xs)-min(xs)),
                (height - 18) / max(1, max(ys)-min(ys)))
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    pts = [QPointF(width/2 + (x - cx)*scale, height/2 + (y - cy)*scale) for x, y in coords]
    painter.setPen(QPen(QColor("#F4ACCB"), 1.5))
    for a, b in pattern["links"]:
        painter.drawLine(pts[a], pts[b])
    radius = min(5 if width > 120 else 3, max(1, scale * 10))
    for i, pt in enumerate(pts):
        color = QColor("#FFE08A" if i == 0 else "#FF94BF")
        painter.setPen(QPen(color, 1.5))
        painter.setBrush(color if pattern["notes"][i]["kind"] == "sky_blue" else QColor("#242F43"))
        painter.drawEllipse(pt, radius, radius)
    painter.end()
    return image


class TemplateDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("天键模板")
        self.canvas = window.canvas
        self.settings = window.settings
        self.items = builtins()
        self.fixed = len(self.items)
        try:
            saved = json.loads(self.settings.value(STORE, "[]"))
            if not isinstance(saved, list):
                raise ValueError
            self.items.extend(saved)
        except (ValueError, TypeError):
            QMessageBox.warning(self, "模板读取失败", "本机模板数据损坏，本次仅显示内置模板。")
            self.settings = None
        body = QVBoxLayout(self)
        body.addWidget(QLabel("演示判定面 · 金色为起点，内置模板使用白键"))
        letters = QHBoxLayout()
        body.addLayout(letters)
        letters.addWidget(QLabel("字母模板"))
        self.letters = QLineEdit()
        self.letters.setPlaceholderText(f"输入 1–{MAX_LETTERS} 个英文字母自动生成，例如 A 或 SKY")
        self.letters.setClearButtonEnabled(True)
        letters.addWidget(self.letters, 1)
        self.back = QPushButton("返回模板库")
        self.back.setAutoDefault(False)
        self.back.clicked.connect(self.letters.clear)
        letters.addWidget(self.back)
        self.generated = None
        self.pages = QStackedWidget()
        body.addWidget(self.pages)
        self.list = QListWidget()
        self.list.setViewMode(QListWidget.ViewMode.IconMode)
        self.list.setMovement(QListWidget.Movement.Static)
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setIconSize(QSize(120, 88))
        self.list.setGridSize(QSize(144, 122))
        self.list.setMinimumSize(606, 257)
        self.pages.addWidget(self.list)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setStyleSheet("background: #242F43; color: #FFE08A;")
        self.pages.addWidget(self.preview)
        row = QHBoxLayout()
        body.addLayout(row)
        self.timing = QComboBox()
        for label, beats in [("默认时序", None), ("同时出现", 0),
                             ("四分之一拍", .25), ("半拍", .5),
                             ("1 拍", 1), ("2 拍", 2), ("4 拍", 4)]:
            self.timing.addItem(label, beats)
        row.addWidget(QLabel("首尾间隔"))
        row.addWidget(self.timing)
        row.addWidget(QLabel("尺寸"))
        self.scale = QSpinBox()
        self.scale.setRange(10, 200)
        self.scale.setValue(100)
        self.scale.setSuffix("%")
        row.addWidget(self.scale)
        self.info = QLabel()
        row.addWidget(self.info, 1)
        actions = QHBoxLayout()
        body.addLayout(actions)
        def button(text, callback):
            btn = QPushButton(text)
            btn.setAutoDefault(False)
            btn.clicked.connect(callback)
            actions.addWidget(btn)
            return btn
        self.save = button("＋ 添加并保存模板", self.save_selection)
        self.remove = button("删除模板", self.delete_template)
        actions.addStretch()
        self.at_line = button("布置到判定线", lambda: self.place(False))
        self.on_track = button("在轨道上布置", lambda: self.place(True))
        self.letters.textChanged.connect(self.generate)
        self.list.currentRowChanged.connect(self.refresh)
        self.list.itemDoubleClicked.connect(lambda _: self.place(True))
        self.timing.currentIndexChanged.connect(self.refresh)
        for item in self.items:
            self.add_card(item)
        self.list.setCurrentRow(0)

    def add_card(self, item):
        card = QListWidgetItem(QIcon(_preview(item)), item["name"])
        card.setToolTip(item["name"])
        self.list.addItem(card)

    def generate(self, text):
        if text.isascii() and text != text.upper():
            cursor = self.letters.cursorPosition()
            self.letters.setText(text.upper())
            self.letters.setCursorPosition(cursor)
            return
        self.generated = None
        if text:
            try:
                self.generated = letter_pattern(text)
                self.preview.setPixmap(_preview(self.generated, 580, 230))
            except ValueError as error:
                self.preview.setText(str(error))
        self.pages.setCurrentWidget(self.preview if text else self.list)
        self.refresh()

    def current_pattern(self):
        if self.letters.text():
            return self.generated
        i = self.list.currentRow()
        return self.items[i] if 0 <= i < len(self.items) else None

    def refresh(self):
        typing = bool(self.letters.text())
        pattern = self.current_pattern()
        self.back.setEnabled(typing)
        self.remove.setEnabled(not typing and self.list.currentRow() >= self.fixed)
        self.save.setText("＋ 保存字母模板" if typing else "＋ 添加并保存模板")
        self.save.setEnabled(self.settings is not None and (not typing or pattern is not None))
        self.at_line.setEnabled(pattern is not None)
        self.on_track.setEnabled(pattern is not None)
        self.info.clear()
        if pattern:
            notes = pattern["notes"]
            span = max(n["beat"] for n in notes)
            beats = self.timing.currentData()
            if beats is None:
                beats = span if "length" in notes[0] else min(1, .45 * self.canvas.bpm / 60)
            self.info.setText(f"  {len(notes)} 个天键 · {beats if span else 0:g} 拍")

    def persist(self, items):
        self.settings.setValue(STORE, json.dumps(items[self.fixed:], ensure_ascii=False))
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            QMessageBox.warning(self, "保存失败", "无法写入编辑器设置。")
            return False
        self.items = items
        return True

    def save_selection(self):
        if self.generated is None and not self.canvas.selected_sky_notes:
            QMessageBox.information(self, "添加模板", "请先在天键轨道选中要保存的天键。")
            return
        default = self.generated["name"] if self.generated else ""
        if default and any(p["name"] == default for p in self.items):
            default += " 副本"
        name, ok = QInputDialog.getText(self, "添加模板", "模板名称", text=default)
        name = name.strip()
        if not ok:
            return
        if not name or any(p["name"] == name for p in self.items):
            QMessageBox.information(self, "模板名称", "请填写未使用的模板名称。")
            return
        item = dict(self.generated, name=name) if self.generated else capture(self.canvas, name)
        if self.persist(self.items + [item]):
            self.add_card(item)
            self.letters.clear()
            self.list.setCurrentRow(len(self.items) - 1)
            self.timing.setCurrentIndex(0)
            self.scale.setValue(100)

    def delete_template(self):
        i = self.list.currentRow()
        if i >= self.fixed and QMessageBox.question(self, "删除模板",
                f"删除「{self.items[i]['name']}」？已布置的天键会保留。") == QMessageBox.StandardButton.Yes:
            if self.persist(self.items[:i] + self.items[i+1:]):
                self.list.takeItem(i)
                self.refresh()

    def place(self, click):
        pattern = self.current_pattern()
        if pattern is None:
            return
        c = self.canvas
        try:
            notes = layout(pattern, None, self.scale.value()/100, self.timing.currentData(),
                           c.bpm, c.get_time_interval())
        except ValueError as error:
            QMessageBox.information(self, "无法布置", str(error))
            return
        if click:
            c.set_collapsed("sky", False)
            c._raise_track("sky")
            c.pending_template = (notes, pattern["links"])
            c.setCursor(Qt.CursorShape.CrossCursor)
            c.templateHint.emit(f"{pattern['name']} · 左键点击天键轨道布置，右键或 Esc 取消")
        elif not c.place_template(notes, pattern["links"], c.play_position):
            return
        self.accept()
