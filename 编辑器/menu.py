"""节奏编辑器的桌面：新建项目、我的谱面库。"""

import sys
from pathlib import Path

from PySide6.QtCore import Qt, QSize, QUrl, QSettings, QStandardPaths, QFile, QTimer
from PySide6.QtGui import QIcon, QPixmap, QColor, QImageReader
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QDialog, QFormLayout, QLineEdit, QSpinBox, QFileDialog,
    QMessageBox, QListWidget, QListWidgetItem, QStackedWidget, QComboBox,
    QPlainTextEdit
)

import chart_import
import library
from main import (
    MainWindow, MAX_BPM, app_style_for_theme, theme_colors,
    normalize_color_scheme, COLOR_SCHEME_OPTIONS, COLOR_SCHEME_SETTING,
    SETTINGS_ORGANIZATION, SETTINGS_APPLICATION, _resource_dir,
)

def menu_style_for_theme(name):
    colors = theme_colors(name)
    return app_style_for_theme(name) + f"""
        QLabel#menuTitle {{ font-size: 30px; font-weight: bold; }}
        QPushButton#bigButton {{
            font-size: 18px; font-weight: bold; padding: 18px;
        }}
        QListWidget {{
            background: {colors['canvas']};
            border: 1px solid {colors['border_soft']};
            border-radius: 8px;
        }}
        QListWidget::item {{ padding: 8px; border-radius: 5px; }}
        QListWidget::item:selected {{ background: {colors['selection']}; }}
    """


MENU_STYLE = menu_style_for_theme("default")


def choose_cover(parent):
    """选择封面（仅 JPG / PNG）；取消或文件无效返回 None。"""
    path, _ = QFileDialog.getOpenFileName(
        parent, "选择封面", "", "图片 (*.jpg *.jpeg *.png)")
    if not path:
        return None
    if (Path(path).suffix.lower() not in library.COVER_TYPES
            or not QImageReader(path).canRead()):
        QMessageBox.warning(parent, "无法读取", "封面只支持 JPG 或 PNG 图片。")
        return None
    return path


def choose_music(parent):
    """用独立播放器检查音轨，读取成功后才替换当前歌曲。"""
    path, _ = QFileDialog.getOpenFileName(
        parent, "选择音乐", "", "音乐 (*.mp3 *.ogg)")
    if not path:
        return None
    if Path(path).suffix.lower() not in library.MUSIC_TYPES:
        QMessageBox.warning(parent, "无法读取", "音乐只支持 MP3 或 OGG 文件。")
        return None
    dialog = QDialog(parent)
    dialog.setWindowTitle("读取音乐")
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel("正在检查音频和时长…"))
    cancel = QPushButton("取消")
    cancel.clicked.connect(dialog.reject)
    layout.addWidget(cancel)
    player = QMediaPlayer(dialog)
    timer = QTimer(dialog)
    timer.setSingleShot(True)
    timer.timeout.connect(dialog.reject)

    def status_changed(status):
        if status == QMediaPlayer.MediaStatus.LoadedMedia:
            dialog.accept()
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            dialog.reject()

    player.mediaStatusChanged.connect(status_changed)
    player.errorOccurred.connect(dialog.reject)
    timer.start(15000)
    QTimer.singleShot(0, dialog, lambda: player.setSource(QUrl.fromLocalFile(path)))
    accepted = dialog.exec()
    timed_out = not timer.isActive()
    timer.stop()
    message = player.errorString()
    duration = player.duration()
    has_audio = player.hasAudio()
    dialog.deleteLater()
    if accepted and has_audio and duration > 0:
        return path, (duration + 999) // 1000
    if timed_out:
        message = "读取超时，请确认音乐已保存到本机。"
    if message or accepted or player.mediaStatus() == QMediaPlayer.MediaStatus.InvalidMedia:
        QMessageBox.warning(parent, "无法读取音乐",
                            message or "未检测到有效音轨，请选择可播放的 MP3 或 OGG 文件。")
    return None


class NewProjectDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("新建项目")
        self.setMinimumWidth(440)
        self.cover = None
        self.music = None
        self.project = None

        form = QFormLayout(self)
        form.setSpacing(10)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("未命名")
        form.addRow("项目名称", self.name_edit)

        self.cover_label = QLabel("未选择")
        cover_button = QPushButton("上传封面（JPG / PNG）")
        cover_button.clicked.connect(self.pick_cover)
        form.addRow(cover_button, self.cover_label)

        self.music_label = QLabel("未选择")
        music_button = QPushButton("上传音乐（MP3 / OGG）")
        music_button.clicked.connect(self.pick_music)
        form.addRow(music_button, self.music_label)

        self.bpm_spin = QSpinBox()
        self.bpm_spin.setRange(30, MAX_BPM)
        self.bpm_spin.setValue(120)
        form.addRow("BPM", self.bpm_spin)

        self.duration_spin = QSpinBox()
        self.duration_spin.setRange(5, 600)
        self.duration_spin.setValue(30)
        self.duration_spin.setSuffix(" 秒")
        form.addRow("时长", self.duration_spin)

        buttons = QHBoxLayout()
        empty_button = QPushButton("空模板")
        empty_button.setToolTip("不带封面和音乐，保留上面填写的名称、BPM 和时长")
        cancel_button = QPushButton("取消")
        create_button = QPushButton("创建")
        create_button.setDefault(True)
        buttons.addWidget(empty_button)
        buttons.addStretch(1)
        buttons.addWidget(cancel_button)
        buttons.addWidget(create_button)
        form.addRow(buttons)

        empty_button.clicked.connect(self.use_empty_template)
        cancel_button.clicked.connect(self.reject)
        create_button.clicked.connect(self.create)

    def pick_cover(self):
        path = choose_cover(self)
        if path:
            self.cover = path
            self.cover_label.setText(Path(path).name)

    def pick_music(self):
        selected = choose_music(self)
        if selected:
            self.music, seconds = selected
            self.music_label.setText(Path(self.music).name)
            self.duration_spin.setValue(seconds)

    def name(self):
        return self.name_edit.text().strip() or "未命名"

    def use_empty_template(self):
        self.project = library.new_project(
            self.name(), self.bpm_spin.value(), self.duration_spin.value())
        self.accept()

    def create(self):
        if not self.cover or not self.music:
            QMessageBox.information(
                self, "还缺文件",
                "请先上传封面和音乐，或选择“空模板”。")
            return
        self.project = library.new_project(
            self.name(), self.bpm_spin.value(), self.duration_spin.value(),
            self.cover, self.music)
        self.accept()


class MenuWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Rhythm Editor - 桌面")
        self.settings = QSettings(
            SETTINGS_ORGANIZATION, SETTINGS_APPLICATION)
        self.color_scheme = normalize_color_scheme(
            self.settings.value(COLOR_SCHEME_SETTING, "default"))
        self.setStyleSheet(menu_style_for_theme(self.color_scheme))
        self.resize(720, 560)
        self.editor = None

        self.pages = QStackedWidget()
        self.pages.addWidget(self.build_home())
        self.pages.addWidget(self.build_library())
        self.pages.addWidget(self.build_settings())
        self.setCentralWidget(self.pages)

    def build_home(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addStretch(2)
        title = QLabel("Rhythm Editor")
        title.setObjectName("menuTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)
        layout.addSpacing(30)
        for text, slot in (("新建项目", self.create_project),
                           ("我的谱面库", self.show_library),
                           ("设置", self.show_settings)):
            button = QPushButton(text)
            button.setObjectName("bigButton")
            button.setFixedWidth(260)
            button.clicked.connect(slot)
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignHCenter)
            layout.addSpacing(10)
        layout.addStretch(3)
        return page

    def build_settings(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 24, 28, 24)
        heading = QLabel("设置")
        heading.setStyleSheet("font-size: 22px; font-weight: bold;")
        layout.addWidget(heading)

        form = QFormLayout()
        form.setSpacing(12)
        self.color_scheme_combo = QComboBox()
        for key, label in COLOR_SCHEME_OPTIONS:
            self.color_scheme_combo.addItem(label, key)
        index = self.color_scheme_combo.findData(self.color_scheme)
        self.color_scheme_combo.setCurrentIndex(max(0, index))
        self.color_scheme_combo.currentIndexChanged.connect(
            self.on_color_scheme_changed)
        form.addRow("配色", self.color_scheme_combo)
        if getattr(sys, "frozen", False):
            licenses = QPushButton("Godot 开源许可")
            licenses.clicked.connect(self.show_preview_licenses)
            form.addRow("内置预览器", licenses)
        layout.addLayout(form)
        layout.addStretch(1)

        back = QPushButton("返回首页")
        back.clicked.connect(lambda: self.pages.setCurrentIndex(0))
        layout.addWidget(back, 0, Qt.AlignmentFlag.AlignRight)
        return page

    def show_preview_licenses(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("内置预览器 · Godot 开源许可")
        dialog.resize(720, 480)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        path = _resource_dir() / "preview" / "Godot-LICENSE.txt"
        text.setPlainText(path.read_text(encoding="utf-8"))
        QVBoxLayout(dialog).addWidget(text)
        dialog.exec()

    def show_settings(self):
        index = self.color_scheme_combo.findData(self.color_scheme)
        if index >= 0:
            self.color_scheme_combo.setCurrentIndex(index)
        self.pages.setCurrentIndex(2)

    def on_color_scheme_changed(self, index):
        scheme = normalize_color_scheme(
            self.color_scheme_combo.itemData(index))
        if scheme == self.color_scheme:
            return
        self.color_scheme = scheme
        self.settings.setValue(COLOR_SCHEME_SETTING, scheme)
        self.setStyleSheet(menu_style_for_theme(scheme))
        if self.editor is not None:
            self.editor.apply_color_scheme(scheme)

    def build_library(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 16, 20, 16)
        heading = QLabel("我的谱面库")
        heading.setStyleSheet("font-size: 20px; font-weight: bold;")
        layout.addWidget(heading)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.project_list = QListWidget()
        self.project_list.setIconSize(QSize(64, 64))
        self.project_list.itemDoubleClicked.connect(self.open_item)
        layout.addWidget(self.project_list, 1)

        buttons = QHBoxLayout()
        back = QPushButton("返回")
        back.clicked.connect(lambda: self.pages.setCurrentIndex(0))
        open_button = QPushButton("打开")
        open_button.clicked.connect(
            lambda: self.open_item(self.project_list.currentItem()))
        import_button = QPushButton("导入 ZIP")
        import_button.clicked.connect(self.import_zip)
        self.delete_button = QPushButton("删除谱面")
        self.delete_button.setEnabled(False)
        self.delete_button.clicked.connect(self.delete_selected_project)
        self.project_list.itemSelectionChanged.connect(
            lambda: self.delete_button.setEnabled(bool(self.project_list.selectedItems())))
        buttons.addWidget(back)
        buttons.addStretch(1)
        buttons.addWidget(self.delete_button)
        buttons.addWidget(import_button)
        buttons.addWidget(open_button)
        layout.addLayout(buttons)
        return page

    def show_library(self):
        self.project_list.clear()
        projects, broken = library.list_projects()
        for folder, data in projects:
            pixmap = QPixmap(data["cover"]) if data["cover"] else QPixmap()
            if pixmap.isNull():
                pixmap = QPixmap(64, 64)
                pixmap.fill(QColor(theme_colors(self.color_scheme)["button"]))
            item = QListWidgetItem(
                QIcon(pixmap),
                f"{data['name']}\nBPM {data['bpm']}    "
                f"{data['duration']} 秒    "
                f"{len(data['notes']) + len(data.get('sky_notes', []))} 个音符")
            item.setData(Qt.ItemDataRole.UserRole, str(folder))
            self.project_list.addItem(item)
        if self.project_list.count():
            self.project_list.setCurrentRow(0)
        text = "双击打开项目" if projects else "还没有保存过谱面"
        if broken:
            text += f"（有 {broken} 个项目文件损坏，未列出）"
        self.hint.setText(f"{text}\n保存位置：{library.LIBRARY_DIR}")
        self.hint.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self.pages.setCurrentIndex(1)

    def delete_selected_project(self):
        selected = self.project_list.selectedItems()
        if not selected:
            return
        item = selected[0]
        row = self.project_list.row(item)
        folder = Path(item.data(Qt.ItemDataRole.UserRole))
        roots = (library.LIBRARY_DIR, library.FALLBACK_LIBRARY_DIR, library.OLD_LIBRARY_DIR)
        if (folder.parent not in roots or folder.is_symlink()
                or (hasattr(folder, "is_junction") and folder.is_junction())
                or not (folder / library.PROJECT_FILE).is_file()):
            QMessageBox.warning(self, "删除失败", "项目路径无效，请重新选择谱面。")
            self.show_library()
            return

        name = item.text().rsplit("\n", 1)[0]
        confirm = QMessageBox(self)
        confirm.setWindowTitle("删除谱面")
        confirm.setIcon(QMessageBox.Icon.Warning)
        confirm.setTextFormat(Qt.TextFormat.PlainText)
        confirm.setText(f"将「{name}」移到回收站？")
        confirm.setInformativeText(
            f"整个项目文件夹（含音乐和封面副本）将移到回收站。\n{folder}")
        remove = confirm.addButton("移到回收站", QMessageBox.ButtonRole.DestructiveRole)
        cancel = confirm.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        confirm.setDefaultButton(cancel)
        confirm.exec()
        if confirm.clickedButton() != remove:
            return

        if not QFile(str(folder)).moveToTrash():
            QMessageBox.warning(self, "删除失败", "无法移到回收站，请检查文件占用和目录权限。")
            return
        self.show_library()
        self.project_list.setCurrentRow(min(row, self.project_list.count() - 1))

    def import_zip(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "导入谱面 ZIP",
            QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.DownloadLocation),
            "ZIP 压缩包 (*.zip)")
        if not path:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            folder, name = chart_import.import_chart_zip(path)
        except chart_import.ChartImportError as error:
            folder, message = None, str(error)
        finally:
            QApplication.restoreOverrideCursor()
        if folder is None:
            QMessageBox.warning(self, "导入失败", message)
            return
        self.show_library()  # 刷新列表并选中刚导入的项目
        for row in range(self.project_list.count()):
            item = self.project_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == str(folder):
                self.project_list.setCurrentItem(item)
        QMessageBox.information(self, "导入完成", f"已导入谱面：{name}")

    def create_project(self):
        dialog = NewProjectDialog(self)
        if dialog.exec():
            self.open_editor(dialog.project, None)

    def open_item(self, item):
        if item is None:
            return
        folder = item.data(Qt.ItemDataRole.UserRole)
        try:
            data = library.load_project(folder)
        except (OSError, ValueError, TypeError) as error:
            QMessageBox.warning(self, "打开失败", str(error))
            return
        self.open_editor(data, folder)

    def open_editor(self, data, folder):
        self.editor = MainWindow(data, folder)
        self.editor.closed.connect(self.on_editor_closed)
        self.editor.show()
        self.hide()

    def on_editor_closed(self):
        self.editor.deleteLater()
        self.editor = None
        self.pages.setCurrentIndex(0)
        self.show()


def main():
    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(str(_resource_dir() / "mizuki.ico")))
    window = MenuWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
