"""从原曲时间轴选取游戏曲库的试听片段。"""
from PySide6.QtCore import QTime, QTimer, Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QPushButton,
    QRadioButton, QTimeEdit, QVBoxLayout,
)


def timestamp(ms):
    return QTime.fromMSecsSinceStartOfDay(ms).toString("mm:ss.zzz")


class PreviewDialog(QDialog):
    def __init__(self, parent, audio, clip, position):
        super().__init__(parent)
        self.setWindowTitle("歌曲试听片段")
        self.setMinimumWidth(396)
        self.audio = audio
        self.clip = clip
        self.position = round(position * 1000)
        self.length = None
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        self.header = QLabel("正在读取音乐时长…")
        layout.addWidget(self.header)
        self.auto = QRadioButton("自动选取（默认 15 秒）")
        self.custom = QRadioButton("自定义试听片段")
        layout.addWidget(self.auto)
        layout.addWidget(self.custom)
        form = QFormLayout()
        layout.addLayout(form)
        self.time_controls = []
        self.start = self._time_row(form, "起始时间")
        self.end = self._time_row(form, "结束时间")
        self.status = QLabel()
        layout.addWidget(self.status)
        self.listen = QPushButton("试听片段")
        self.listen.clicked.connect(self.toggle_play)
        layout.addWidget(self.listen)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        self.apply = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.apply.setText("应用")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.finished.connect(self.stop)
        self.audio.failed.connect(self.stop)
        self.custom.toggled.connect(self.refresh)
        self.auto.setChecked(clip is None)
        self.custom.setChecked(clip is not None)
        self.refresh()
        self.load_duration()

    def _time_row(self, form, title):
        row = QHBoxLayout()
        field = QTimeEdit()
        field.setAccessibleName(title)
        field.setDisplayFormat("mm:ss.zzz")
        field.setKeyboardTracking(False)
        field.timeChanged.connect(self.refresh)
        row.addWidget(field, 1)
        take = QPushButton("取当前位置")
        take.setToolTip("使用打开窗口前判定线所在的歌曲时间")
        take.clicked.connect(lambda: field.setTime(
            QTime.fromMSecsSinceStartOfDay(min(self.position, self.length))))
        row.addWidget(take)
        self.time_controls.extend([field, take])
        form.addRow(title, row)
        return field

    def interval(self):
        if self.auto.isChecked():
            duration = min(self.length, 15000)
            start = min(round(self.length * 0.3), self.length - duration)
            return start, start + duration
        return (self.start.time().msecsSinceStartOfDay(),
                self.end.time().msecsSinceStartOfDay())

    def refresh(self):
        self.stop()
        available = bool(self.length)
        for field in self.time_controls:
            field.setEnabled(available and self.custom.isChecked())
        self.apply.setEnabled(available)
        self.listen.setEnabled(available)
        if not available:
            return
        start, end = self.interval()
        if start >= end:
            self.status.setText("结束时间需要晚于起始时间。")
            self.apply.setEnabled(False)
            self.listen.setEnabled(False)
        else:
            self.status.setText(f"{timestamp(start)} — {timestamp(end)}　共 {(end-start)/1000:.3f} 秒")

    def load_duration(self):
        self.length = self.audio.music_duration_ms()
        if self.length is None:
            QTimer.singleShot(80, self, self.load_duration)
            return
        if not self.length:
            self.header.setText("没有可试听的音乐，请先更换音乐。")
            return
        self.header.setText(f"歌曲时长 {timestamp(self.length)}　时间格式为 分:秒.毫秒")
        maximum = QTime.fromMSecsSinceStartOfDay(self.length)
        self.start.setMaximumTime(maximum)
        self.end.setMaximumTime(maximum)
        start = min(self.position, max(0, self.length - 15000))
        end = min(self.length, start + 15000)
        if self.clip:
            start = round(self.clip["start_seconds"] * 1000)
            end = round(self.clip["end_seconds"] * 1000)
        self.start.setTime(QTime.fromMSecsSinceStartOfDay(min(start, self.length)))
        self.end.setTime(QTime.fromMSecsSinceStartOfDay(min(end, self.length)))
        self.refresh()

    def tick(self):
        self.audio.pump()
        if self.audio.position() >= self.interval()[1] / 1000:
            self.stop()

    def toggle_play(self):
        if self.timer.isActive():
            self.stop()
            return
        start, end = self.interval()
        self.listen.setText("停止试听")
        self.timer.start(16)
        self.audio.start(start / 1000, 1.0, clip_end=end / 1000)

    def stop(self):
        self.timer.stop()
        self.audio.stop()
        self.listen.setText("试听片段")

    def accept(self):
        if not self.apply.isEnabled():
            return
        start, end = self.interval()
        self.clip = ({"start_seconds": start / 1000, "end_seconds": end / 1000}
                     if self.custom.isChecked() else None)
        super().accept()
