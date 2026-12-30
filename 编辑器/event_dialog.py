"""速度条与旋转条共用的数值、缓动编辑窗口。"""

from functools import lru_cache

from PySide6.QtCore import Qt, QPointF, QRectF, QSize, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QTransform
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QToolButton,
    QVBoxLayout, QWidget,
)

import easing


@lru_cache(maxsize=len(easing.PRESETS) + 1)
def _curve_points(key):
    # 一次采样，事件条、缩略图和大图共享。圆弧的陡峭处及弹跳拐点额外取样。
    times = {i / 128 for i in range(129)}
    if key.startswith("circ_"):
        for step in (1 / 512, 1 / 2048, 1 / 8192):
            times.update((step, 0.5 - step, 0.5 + step, 1 - step))
    if key.startswith("bounce_"):
        times.update(i / 44 for i in range(45))
    return QPolygonF([QPointF(easing.progress(key, t), t) for t in sorted(times)])


def draw_curve(painter, key, start, end):
    """时间由下到上，横向表示数值。下降事件的横向缩放为负数。"""
    key = easing.normalize(key)
    if key == "linear" or start.x() == end.x():
        painter.drawLine(start, end)
        return
    transform = QTransform.fromTranslate(start.x(), start.y())
    transform.scale(end.x() - start.x(), end.y() - start.y())
    painter.drawPolyline(transform.map(_curve_points(key)))


def _position(area, bounds, t, value):
    low, high = bounds
    return QPointF(area.left() + area.width() * (value - low) / (high - low),
                   area.bottom() - area.height() * t)


def draw_custom_curve(painter, area, bounds, start, end, points):
    # Hermite 切线转成等价的三次贝塞尔手柄，放大事件条也不会出现折线。
    path = QPainterPath(_position(area, bounds, 0, start))
    for t0, t1, v0, v1, m0, m1 in easing.segments(start, end, points):
        third = (t1 - t0) / 3
        path.cubicTo(_position(area, bounds, t0 + third, v0 + m0 / 3),
                     _position(area, bounds, t1 - third, v1 - m1 / 3),
                     _position(area, bounds, t1, v1))
    painter.strokePath(path, painter.pen())


class CurvePreview(QWidget):
    pointInfo = Signal(str)

    def __init__(self, limits):
        super().__init__()
        self.setMinimumSize(220, 136)
        self.setMouseTracking(True)
        self.start = self.end = 0.0
        self.key = "linear"
        self.limits = self.bounds = limits
        self.points = ()
        self.drag = None

    def area(self):
        return QRectF(self.rect()).adjusted(17, 29, -17, -29)

    def fit_range(self, full):
        # 拖动过程中不重新缩放，避免控制点在鼠标下跳动。
        values = [self.start, self.end, *(v for _, v in self.points)]
        low, high = min(values), max(values)
        pad = max((high - low) * 0.12, (self.limits[1] - self.limits[0]) * 0.025)
        self.bounds = self.limits if full else (
            max(self.limits[0], low - pad), min(self.limits[1], high + pad))
        self.update()

    def _hit(self, pos):
        if self.key != "custom":
            return None
        area = self.area()
        distances = [(_position(area, self.bounds, *p) - pos).manhattanLength()
                     for p in self.points]
        closest = min(distances, default=13)
        return distances.index(closest) if closest <= 12 else None

    def _coordinates(self, pos):
        area = self.area()
        low, high = self.bounds
        ratio = (area.bottom() - pos.y()) / area.height()
        value = low + (pos.x() - area.left()) * (high - low) / area.width()
        return round(ratio, 6), round(min(high, max(low, value)), 2)

    def mousePressEvent(self, event):
        i = self._hit(event.position())
        if i is None:
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.points = self.points[:i] + self.points[i + 1:]
            self.pointInfo.emit("")
            self.update()
        elif event.button() == Qt.MouseButton.LeftButton:
            self.drag = i
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseDoubleClickEvent(self, event):
        if (self.key != "custom" or event.button() != Qt.MouseButton.LeftButton
                or not self.area().contains(event.position()) or self._hit(event.position()) is not None):
            return
        if len(self.points) >= easing.MAX_POINTS:
            self.pointInfo.emit(f"最多设置 {easing.MAX_POINTS} 个控制点")
            return
        t, value = self._coordinates(event.position())
        if 0.001 <= t <= 0.999 and all(abs(t - p[0]) >= 0.001 for p in self.points):
            self.points = tuple(sorted((*self.points, (t, value))))
            self.update()

    def mouseMoveEvent(self, event):
        if self.key != "custom":
            return
        i = self.drag
        if i is None:
            i = self._hit(event.position())
            self.setCursor(Qt.CursorShape.OpenHandCursor if i is not None else Qt.CursorShape.CrossCursor)
            if i is None:
                self.pointInfo.emit("")
                return
            t, value = self.points[i]
        else:
            t, value = self._coordinates(event.position())
            # 保持时间严格递增，控制点不能穿过相邻点或覆盖首尾。
            left = self.points[i - 1][0] if i else 0.0
            right = self.points[i + 1][0] if i + 1 < len(self.points) else 1.0
            gap = min(0.001, (right - left) / 3)
            t = min(right - gap, max(left + gap, t))
            self.points = self.points[:i] + ((t, value),) + self.points[i + 1:]
            self.update()
        self.pointInfo.emit(f"控制点 {i + 1}    时间 {t:.1%}    数值 {value:g}")

    def mouseReleaseEvent(self, event):
        if self.drag is not None:
            self.drag = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.update()

    def leaveEvent(self, event):
        if self.drag is None:
            self.pointInfo.emit("")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#222D40"))
        painter.drawRoundedRect(QRectF(self.rect()), 8, 8)
        area = self.area()
        painter.setPen(QPen(QColor("#3B4960"), 1))
        for i in range(5):
            x = area.left() + area.width() * i / 4
            y = area.top() + area.height() * i / 4
            painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))

        # 模板显示起止值之间的范围。自定义曲线允许中间值超出两端的范围。
        start, end = area.bottomLeft(), area.topRight()
        if self.key == "custom":
            start = _position(area, self.bounds, 0, self.start)
            end = _position(area, self.bounds, 1, self.end)
        elif self.start > self.end:
            start, end = area.bottomRight(), area.topLeft()
        elif self.start == self.end:
            start.setX(area.center().x())
            end.setX(area.center().x())
        painter.setPen(QPen(QColor("#7C8CA5"), 1, Qt.PenStyle.DashLine))
        painter.drawLine(start, end)
        painter.setPen(QPen(QColor("white"), 2))
        if self.key == "custom":
            draw_custom_curve(painter, area, self.bounds, self.start, self.end, self.points)
            painter.setPen(QPen(QColor("#182235"), 1.5))
            for i, point in enumerate(self.points):
                painter.setBrush(QColor("#FFFFFF" if i == self.drag else "#FFD479"))
                painter.drawEllipse(_position(area, self.bounds, *point), 6, 6)
        else:
            draw_curve(painter, self.key, start, end)
        for point, label, y, color in (
                (start, f"起点  {self.start:g}", area.bottom() + 5, "#87DCDA"),
                (end, f"终点  {self.end:g}", 3, "#FFB4CF")):
            painter.setBrush(QColor(color))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(point, 4, 4)
            painter.setPen(QColor(color))
            align = Qt.AlignmentFlag.AlignHCenter
            if point.x() != area.center().x():
                align = (Qt.AlignmentFlag.AlignLeft if point.x() < area.center().x()
                         else Qt.AlignmentFlag.AlignRight)
            painter.drawText(QRectF(12, y, self.width() - 24, 21),
                             align | Qt.AlignmentFlag.AlignVCenter, label)


def _thumbnail(key, descending, color):
    pixmap = QPixmap(116, 72)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    start = QPointF(55 if descending else 3, 33)
    end = QPointF(3 if descending else 55, 3)
    guide = QColor(color)
    guide.setAlpha(78)
    painter.setPen(QPen(guide, 1, Qt.PenStyle.DashLine))
    painter.drawLine(start, end)
    painter.setPen(QPen(QColor(color), 1.8))
    draw_curve(painter, key, start, end)
    painter.end()
    return QIcon(pixmap)


class EventDialog(QDialog):
    """只在点击确定后由画布一次性提交数值与缓动，取消不会改动原事件。"""

    def __init__(self, item, title, limits, colors, parent):
        super().__init__(parent)
        self.title = title
        self.colors = colors
        self.key = easing.normalize(item.get("easing"))
        self.setStyleSheet(f"""
            QPushButton:disabled {{
                background: {colors['surface_alt']}; color: {colors['muted']};
                border-color: {colors['border_soft']};
            }}
        """)
        self.tiles = {}
        self.descending = None
        self.body = QHBoxLayout(self)
        self.body.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(10)
        self.body.addLayout(left)
        form = QFormLayout()
        left.addLayout(form)
        self.spins = []
        self.original_values = []
        for label, field in (("起始值", "start_value"), ("结束值", "end_value")):
            spin = QDoubleSpinBox()
            spin.setRange(*limits)
            # 仅修改缓动时保留导入谱面已有的高精度端点。
            spin.setDecimals(2 if round(item[field], 2) == item[field] else 8)
            spin.setValue(item[field])
            self.original_values.append((item[field], spin.value()))
            spin.setMinimumWidth(170)
            form.addRow(label, spin)
            self.spins.append(spin)
        self.preview = CurvePreview(limits)
        self.preview.points = easing.control_points(item)
        self.has_draft = self.key == "custom"
        left.addWidget(self.preview, 1)
        self.caption = QLabel()
        self.caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left.addWidget(self.caption)
        self.preview.pointInfo.connect(self._show_point_info)
        self.custom_tools = QWidget()
        tools = QHBoxLayout(self.custom_tools)
        tools.setContentsMargins(0, 0, 0, 0)
        self.zoom_out = QPushButton("显示完整范围")
        self.zoom_out.setCheckable(True)
        self.zoom_out.setAutoDefault(False)
        self.zoom_out.toggled.connect(self._refresh)
        tools.addWidget(self.zoom_out)
        reset_points = QPushButton("重置控制点")
        reset_points.setAutoDefault(False)
        reset_points.clicked.connect(lambda: self._seed_points("linear"))
        tools.addWidget(reset_points)
        left.addWidget(self.custom_tools)
        actions = QHBoxLayout()
        left.addLayout(actions)
        self.choose = QPushButton("选择缓动")
        self.choose.setAutoDefault(False)
        self.choose.clicked.connect(self._toggle_presets)
        actions.addWidget(self.choose, 2)
        self.reset = QPushButton("恢复直线")
        self.reset.setAutoDefault(False)
        self.reset.clicked.connect(lambda: self._select("linear"))
        actions.addWidget(self.reset)
        buttons = QDialogButtonBox()
        buttons.addButton("取消", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.addButton("确定", QDialogButtonBox.ButtonRole.AcceptRole).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        left.addWidget(buttons)
        for spin in self.spins:
            spin.valueChanged.connect(self._refresh)
        self._refresh()

    def endpoint_values(self):
        # 只拖控制点时不要把数值框的显示精度写回原数据。
        return tuple(original if spin.value() == displayed else spin.value()
                     for spin, (original, displayed) in zip(self.spins, self.original_values))

    def _toggle_presets(self):
        center = self.frameGeometry().center()
        screen = self.screen().availableGeometry()
        if not self.tiles:
            self._build_presets(screen)
        else:
            self.scroll.setVisible(self.scroll.isHidden())
        self._refresh()
        self._resize_centered(center)

    def _resize_centered(self, center):
        screen = self.screen().availableGeometry()
        self.adjustSize()
        frame = self.frameGeometry()
        frame.moveCenter(center)
        self.move(max(screen.left(), min(frame.left(), screen.right() - frame.width())),
                  max(screen.top(), min(frame.top(), screen.bottom() - frame.height())))

    def _build_presets(self, screen):
        panel = QWidget(self)
        grid = QGridLayout(panel)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        c = self.colors
        panel.setStyleSheet(f"""
            QToolButton {{
                background: {c['surface_alt']}; color: {c['label']};
                border: 1px solid {c['border_soft']}; border-radius: 7px;
                padding: 4px;
            }}
            QToolButton:hover, QToolButton:focus {{ border-color: {c['accent']}; }}
            QToolButton:checked {{
                background: {c['selection']}; color: {c['accent_label']};
                border: 2px solid {c['accent_label']}; padding: 3px;
            }}
        """)
        self.group = QButtonGroup(self)
        for key, name in easing.PRESETS.items():
            tile = QToolButton(panel)
            tile.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            tile.setIconSize(QSize(58, 36))
            tile.setText(name)
            tile.setCheckable(True)
            tile.setChecked(key == self.key)
            tile.clicked.connect(lambda checked, k=key: self._select(k))
            self.group.addButton(tile)
            self.tiles[key] = tile
        self._update_tiles()
        # 小屏或高 DPI 下减少列数并允许上下滚动，保留左边的实时预览。
        size = max(tile.sizeHint().width() for tile in self.tiles.values())
        columns = max(1, min(5, (screen.width() - self.width() - 65) // (size + 6)))
        self.custom = QPushButton("自定义缓动")
        self.custom.setAutoDefault(False)
        self.custom.clicked.connect(self._edit_custom)
        grid.addWidget(self.custom, 0, 0, 1, columns)
        for i, tile in enumerate(self.tiles.values()):
            tile.setFixedWidth(size)
            grid.addWidget(tile, 1 + i // columns, i % columns)
        self.scroll = QScrollArea(self)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setWidget(panel)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFixedWidth(grid.sizeHint().width() + self.scroll.verticalScrollBar().sizeHint().width())
        self.scroll.setMinimumHeight(min(grid.sizeHint().height(), screen.height() - 105))
        self.body.addWidget(self.scroll)
        self.scroll.show()

    def _seed_points(self, key):
        p = self.preview
        p.points = tuple((t, round(p.start + (p.end - p.start) * easing.progress(key, t), 2))
                         for t in (0.25, 0.5, 0.75))
        self.has_draft = True
        self._refresh()

    def _edit_custom(self):
        if not self.has_draft:
            self._seed_points(self.key)
        self.scroll.hide()
        self._select("custom")

    def _select(self, key):
        center = self.frameGeometry().center()
        resize = self.key == "custom" or key == "custom"
        self.key = key
        if self.tiles and key in ("linear", "custom"):
            self.group.setExclusive(False)
            if self.group.checkedButton():
                self.group.checkedButton().setChecked(False)
            self.group.setExclusive(True)
        self._refresh()
        if resize:
            self._resize_centered(center)

    def _show_point_info(self, text=""):
        if self.key == "custom":
            self.caption.setText(text or "拖动黄点调整曲线 · 双击加点 · 右键删点")

    def _refresh(self):
        start, end = self.endpoint_values()
        self.preview.start, self.preview.end = start, end
        self.preview.key = self.key
        expanded = bool(self.tiles) and not self.scroll.isHidden()
        custom = self.key == "custom"
        self.setWindowTitle(self.title + ("事件 · 自定义缓动" if custom else "事件数值"))
        self.custom_tools.setVisible(custom and not expanded)
        if custom:
            self.preview.fit_range(self.zoom_out.isChecked())
            self.zoom_out.setText("适应曲线范围" if self.zoom_out.isChecked() else "显示完整范围")
            self._show_point_info()
        else:
            self.preview.unsetCursor()
            self.caption.setText("起止值相同时可用自定义缓动" if start == end
                                 else "当前曲线 · " + easing.PRESETS.get(self.key, "直线"))
        if custom and not expanded:
            screen = self.screen().availableGeometry()
            self.preview.setMinimumSize(min(440, screen.width() - 60),
                                        max(136, min(285, screen.height() - 360)))
        else:
            self.preview.setMinimumSize(220, 136)
        self.preview.update()
        self.choose.setText("收起缓动" if expanded else "选择缓动")
        self.reset.setEnabled(self.key != "linear")
        if self.tiles:
            self._update_tiles()

    def _update_tiles(self):
        start, end = self.preview.start, self.preview.end
        for key, tile in self.tiles.items():
            tile.setEnabled(start != end)
            if self.descending != (start > end):
                tile.setIcon(_thumbnail(key, start > end, self.colors["accent_label"]))
        self.descending = start > end
