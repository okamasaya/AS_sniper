"""
shot_app.py ― 遅延情報スクショ保存ツール（デスクトップ版）
DIY AutoML と同じ意匠（PySide6）で、delay_shot.py の機能を画面から使えるようにしたものです。

準備（1回だけ）
  pip install PySide6 pillow jpholiday

起動
  python shot_app.py

タブ
  範囲指定 … 撮りたい範囲をドラッグで決め、範囲ファイル（JSON）に保存。赤枠で確認もできます。
  自動撮影 … 開始〜終了時刻に、一定間隔で自動撮影（delay_shot.py の --daemon に当たります）。
  手動撮影 … 範囲ファイルを4つまで使い分け。ボタンかホットキー（既定 Ctrl+Shift+1〜4）で撮影。

範囲ファイルは delay_shot.py と同じ形式（{"region": [左, 上, 右, 下]}）なので、そのまま共用できます。
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

from PySide6.QtCore import (QAbstractNativeEventFilter, QEventLoop, QRectF, QThread, QTime, QTimer, Qt, QUrl)
from PySide6.QtCore import Signal
from PySide6.QtGui import QColor, QDesktopServices, QFontDatabase, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QMenuBar, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSpinBox,
    QTabWidget, QTimeEdit, QVBoxLayout, QWidget,
)

import shot_core as core
import shot_winapi as winapi

APP_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
DEFAULT_REGION_FILE = APP_DIR / "delay_shot_config.json"
DEFAULT_SKIP_FILE = APP_DIR / "skip_dates.txt"
DEFAULT_SETTINGS = APP_DIR / "shot_app_settings.json"
LOG_FILE = APP_DIR / "delay_shot.log"
JAPANESE_FONTS = ("Meiryo", "Yu Gothic", "Hiragino Sans", "Noto Sans CJK JP", "Noto Sans JP")
SLOTS = 4
WEEKDAYS = "月火水木金土日"

# DIY AutoML（bp_desktop.py）の STYLE と同じ配色・形。足したのは入力部品と ok 表示だけ。
STYLE = """
QWidget#shotWindow { background: #f3f6fb; }
QLabel { color: #1b2b42; }
QLabel#heading { font-size: 28px; font-weight: bold; }
QLabel#section { font-size: 17px; font-weight: bold; }
QLabel#detail { color: #4d617a; }
QLabel#error { color: #9b2828; }
QLabel#ok { color: #173967; }
QLabel#metric { font-size: 22px; font-weight: bold; color: #173967; }
QFrame#dropArea {
    background: #ffffff;
    border: 2px dashed #a9bdd7;
    border-radius: 12px;
}
QFrame#resultPanel { background: #ffffff; border-radius: 12px; }
QComboBox { min-height: 30px; }
QLineEdit, QSpinBox, QTimeEdit { min-height: 26px; }
QTabBar::tab { padding: 10px 15px; }
QPushButton { padding: 6px 13px; min-height: 23px; }
QPushButton#runButton {
    background: #234d85;
    border: 1px solid #234d85;
    border-radius: 6px;
    color: white;
    font-weight: bold;
}
QPushButton#runButton:hover { background: #193c6b; }
QPushButton#runButton:focus { border: 2px solid #80a5d6; }
QPushButton#runButton:disabled { background: #e0e7f1; border-color: #e0e7f1; color: #596b82; }
QPlainTextEdit { background: #ffffff; border: 1px solid #c8d4e6; border-radius: 6px; color: #1b2b42; }
"""


# ------------------------------------------------------------------ 小さな部品
def text_label(text="", role=None):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if role:
        label.setObjectName(role)
    return label


def set_role(label, role):
    """ラベルの役割（色）を切り替える。"""
    if label.objectName() != role:
        label.setObjectName(role)
        label.style().unpolish(label)
        label.style().polish(label)


def japanese_font_family():
    available = set(QFontDatabase.families(QFontDatabase.WritingSystem.Japanese))
    if available:
        return next((n for n in JAPANESE_FONTS if n in available), sorted(available)[0])
    return None


def panel():
    frame = QFrame()
    frame.setObjectName("resultPanel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(17, 14, 17, 14)
    layout.setSpacing(8)
    return frame, layout


def tab_page(widget):
    scroll = QScrollArea()
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setWidget(widget)
    return scroll


def labeled(caption, widget, stretch=0):
    box = QHBoxLayout()
    box.setSpacing(6)
    label = text_label(caption)
    label.setBuddy(widget)
    box.addWidget(label)
    box.addWidget(widget, stretch)
    return box


def phys_cursor(event, widget):
    """マウスの位置を、実ピクセルで返す。"""
    p = winapi.cursor_pos()
    if p is not None:
        return p
    g, r = event.globalPosition(), widget.devicePixelRatioF()
    return int(g.x() * r), int(g.y() * r)


# ------------------------------------------------------------------ 範囲ファイルの行
class RegionFileRow(QWidget):
    """範囲ファイルの指定欄。入力と同時に、中身が正しいかを点検して表示する。"""
    changed = Signal()

    def __init__(self, must_exist=True, pick=False, frame=False, default=""):
        super().__init__()
        self.must_exist = must_exist
        self.region = None
        self.ok = False
        self.edit = QLineEdit(str(default))
        self.edit.setPlaceholderText("範囲ファイル（.json）")
        self.browse = QPushButton("参照…")
        self.pick_button = QPushButton("範囲を指定…") if pick else None
        self.frame_button = QPushButton("赤枠") if frame else None
        self.status = text_label(role="detail")
        self.trailing = text_label(role="detail")            # 状態の行の右端に出す補足（手動撮影の「最後に撮った名前」）
        self.trailing.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        top = QHBoxLayout()
        top.addWidget(self.edit, 1)
        top.addWidget(self.browse)
        for b in (self.pick_button, self.frame_button):
            if b is not None:
                top.addWidget(b)
        state = QHBoxLayout()
        state.addWidget(self.status, 1)
        state.addWidget(self.trailing)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addLayout(top)
        layout.addLayout(state)
        self.browse.clicked.connect(self.choose)
        self.edit.textChanged.connect(self.refresh)
        self.refresh()

    def path(self):
        return self.edit.text().strip()

    def set_path(self, p):
        self.edit.setText(str(p))

    def choose(self):
        start = self.path() or str(APP_DIR)
        if self.must_exist:
            p, _ = QFileDialog.getOpenFileName(self, "範囲ファイルを選ぶ", start, "JSON (*.json);;すべて (*)")
        else:
            p, _ = QFileDialog.getSaveFileName(self, "範囲ファイルの保存先", start, "JSON (*.json);;すべて (*)")
        if p:
            self.set_path(p)

    def refresh(self):
        text = self.path()
        if not text:
            self.ok, self.region = False, None
            self.status.setText("未指定です")
            set_role(self.status, "detail")
        elif not self.must_exist and not Path(text).exists():
            self.ok, self.region = False, None
            self.status.setText("まだ作られていません（「範囲を指定」で作ります）")
            set_role(self.status, "detail")
        else:
            ok, message, region = core.check_region(text, core.virtual_screen_bounds())
            self.ok, self.region = ok, (region if ok else None)
            self.status.setText(("✔ " if ok else "✖ ") + message)
            set_role(self.status, "ok" if ok else "error")
        self.changed.emit()


# ------------------------------------------------------------------ 範囲の選択・赤枠
class PickOverlay(QWidget):
    """1つの画面を暗くして、ドラッグで範囲を選ばせる。座標は実ピクセルで返す。"""

    def __init__(self, screen, finish):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setGeometry(screen.geometry())
        self.finish = finish
        self.start = self.now = None       # 画面内の位置（描画用）
        self.start_phys = self.now_phys = None

    def paintEvent(self, event):
        p = QPainter(self)
        full = QPainterPath()
        full.addRect(QRectF(self.rect()))
        sel = None
        if self.start is not None and self.now is not None:
            sel = QRectF(self.start, self.now).normalized()
            hole = QPainterPath()
            hole.addRect(sel)
            full = full.subtracted(hole)
        p.fillPath(full, QColor(0, 0, 0, 110))
        p.setPen(QColor("white"))
        font = p.font()
        font.setPointSize(14)
        p.setFont(font)
        p.drawText(24, 40, "撮りたい範囲をドラッグしてください（Escで中止）")
        if sel is not None:
            p.fillRect(sel, QColor(0, 0, 0, 8))      # 穴の中でもクリックを受け取れるよう、ほぼ透明で塗る
            p.setPen(QPen(QColor("#ff3b3b"), 2))
            p.drawRect(sel)
            if self.start_phys and self.now_phys:
                w = abs(self.now_phys[0] - self.start_phys[0])
                h = abs(self.now_phys[1] - self.start_phys[1])
                p.setPen(QColor("white"))
                p.drawText(int(sel.left()), max(18, int(sel.top()) - 8), f"{w} × {h} px")

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            self.finish(None)
            return
        self.start = self.now = e.position()
        self.start_phys = self.now_phys = phys_cursor(e, self)
        self.update()

    def mouseMoveEvent(self, e):
        if self.start is not None:
            self.now = e.position()
            self.now_phys = phys_cursor(e, self)
            self.update()

    def mouseReleaseEvent(self, e):
        if self.start is None:
            return
        x0, y0 = self.start_phys
        x1, y1 = phys_cursor(e, self)
        region = [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
        if region[2] - region[0] < core.MIN_REGION_PX or region[3] - region[1] < core.MIN_REGION_PX:
            self.start = self.now = self.start_phys = self.now_phys = None     # 誤クリックは無視してやり直し
            self.update()
            return
        self.finish(region)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.finish(None)


def pick_region():
    """全画面を暗くして範囲をドラッグさせる。決まれば [左, 上, 右, 下]（実ピクセル）、中止なら None。"""
    loop, result = QEventLoop(), {}

    def finish(region):
        result["region"] = region
        loop.quit()

    overlays = [PickOverlay(s, finish) for s in QGuiApplication.screens()]
    for o in overlays:
        o.show()
    overlays[0].raise_()
    overlays[0].activateWindow()
    loop.exec()
    for o in overlays:
        o.close()
        o.deleteLater()
    return result.get("region")


class RegionFrame(QWidget):
    """範囲の外側に赤枠を出す（枠が撮影画像に写らないよう、範囲の1px外から描く）。"""
    BORDER = 4

    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)
        self.rect_phys = None

    def show_region(self, region, seconds=5):
        left, top, right, bottom = region
        b = self.BORDER
        self.rect_phys = (left - b, top - b, right - left + 2 * b, bottom - top + 2 * b)
        self.show()
        self._place()
        QTimer.singleShot(60, self._place)       # 画面の拡大率が違う画面へ出したときの再調整
        self.timer.start(seconds * 1000)

    def _place(self):
        if not self.isVisible() or self.rect_phys is None:
            return
        x, y, w, h = self.rect_phys
        if winapi.IS_WIN:
            winapi.place_topmost(int(self.winId()), x, y, w, h)
        else:
            r = self.devicePixelRatioF() or 1.0
            self.setGeometry(int(x / r), int(y / r), int(w / r), int(h / r))
        self.update()

    def hide_now(self):
        self.timer.stop()
        self.hide()

    def paintEvent(self, event):
        r = self.devicePixelRatioF() or 1.0
        width = 3 / r
        p = QPainter(self)
        pen = QPen(QColor("#e5252f"), width)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        p.setPen(pen)
        p.drawRect(QRectF(width / 2, width / 2, self.width() - width, self.height() - width))


# ------------------------------------------------------------------ ホットキー
class HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    def nativeEventFilter(self, event_type, message):
        if winapi.IS_WIN:
            try:
                kind = bytes(event_type) if isinstance(event_type, (bytes, bytearray)) else bytes(event_type.data())
                if kind == b"windows_generic_MSG":
                    hotkey_id = winapi.hotkey_id_from_message(int(message))
                    if hotkey_id is not None:
                        self.callback(hotkey_id)
                        return True, 0
            except Exception:
                pass
        return False, 0


# ------------------------------------------------------------------ 保存先パネル（最上段）
class OutputPanel(QFrame):
    """保存先フォルダと画像の形式。フォルダをドロップしても指定できる（DIY AutoMLのCSV欄と同じ見た目）。"""

    def __init__(self):
        super().__init__()
        self.setObjectName("dropArea")
        self.setAcceptDrops(True)
        self.edit = QLineEdit(str(APP_DIR / "shots"))
        self.browse = QPushButton("参照…")
        self.open_button = QPushButton("開く")
        self.format = QComboBox()
        for key, label in (("jpg", "jpg"), ("png", "png（無劣化・OCR向き）"),
                           ("webp", "webp（無劣化）"), ("gif", "gif（旧互換）")):
            self.format.addItem(label, key)
        self.hide_check = QCheckBox("撮る瞬間は、このウィンドウを隠す（範囲に重なるとき）")
        self.hide_check.setChecked(True)
        caption = text_label("スクショの保存先フォルダ", "section")
        hint = text_label("フォルダのドロップでも指定できます", "detail")
        hint.setWordWrap(False)
        head = QHBoxLayout()
        head.addWidget(caption)
        head.addWidget(hint, 1, Qt.AlignmentFlag.AlignRight)
        row = QHBoxLayout()
        row.addWidget(self.edit, 1)
        row.addWidget(self.browse)
        row.addWidget(self.open_button)
        row.addWidget(text_label("形式"))
        row.addWidget(self.format)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 15, 16, 15)
        layout.setSpacing(8)
        layout.addLayout(head)
        layout.addLayout(row)
        layout.addWidget(self.hide_check)
        self.browse.clicked.connect(self.choose)
        self.open_button.clicked.connect(self.open_folder)

    def folder(self):
        return self.edit.text().strip()

    def fmt(self):
        return self.format.currentData()

    def choose(self):
        p = QFileDialog.getExistingDirectory(self, "保存先フォルダを選ぶ", self.folder() or str(APP_DIR))
        if p:
            self.edit.setText(p)

    def open_folder(self):
        p = Path(self.folder())
        if p.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            if u.isLocalFile():
                p = Path(u.toLocalFile())
                self.edit.setText(str(p if p.is_dir() else p.parent))
                break


# ------------------------------------------------------------------ 手動撮影の1枠
class SlotPanel(QFrame):
    shoot_requested = Signal(int)
    pick_requested = Signal(int)
    frame_requested = Signal(int)
    hotkey_edited = Signal(int)

    def __init__(self, index, default_region="", default_hotkey=""):
        super().__init__()
        self.index = index
        self.setObjectName("resultPanel")
        self.row = RegionFileRow(must_exist=True, pick=True, frame=True, default=default_region)
        self.header = QLineEdit()
        self.header.setPlaceholderText("空欄でOK（例: A_ ）")
        self.number = QSpinBox()
        self.number.setRange(0, 99999999)
        self.number.setValue(1)
        self.hotkey = QLineEdit(default_hotkey)
        self.hotkey.setPlaceholderText("例: Ctrl+Shift+1")
        self.hotkey.setMaximumWidth(140)
        self.hotkey_state = text_label("", "detail")
        self.hotkey_state.setWordWrap(False)
        self.shoot = QPushButton(f"{index + 1} を撮影")
        self.shoot.setObjectName("runButton")
        self.shoot.setMinimumWidth(120)
        self.shoot.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        number = text_label(f"{index + 1}", "metric")
        number.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        number.setMinimumWidth(22)
        meta = QHBoxLayout()
        meta.setSpacing(16)
        meta.addLayout(labeled("ヘッダー", self.header, 1))
        meta.addLayout(labeled("次の番号", self.number))
        meta.addLayout(labeled("ホットキー", self.hotkey))
        meta.addWidget(self.hotkey_state)
        grid = QGridLayout(self)
        grid.setContentsMargins(14, 10, 14, 10)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        grid.addWidget(number, 0, 0, 2, 1)
        grid.addWidget(self.row, 0, 1)
        grid.addLayout(meta, 1, 1)
        grid.addWidget(self.shoot, 0, 2, 2, 1)
        grid.setColumnStretch(1, 1)
        self.shoot.clicked.connect(lambda: self.shoot_requested.emit(self.index))
        self.row.pick_button.clicked.connect(lambda: self.pick_requested.emit(self.index))
        self.row.frame_button.clicked.connect(lambda: self.frame_requested.emit(self.index))
        self.hotkey.editingFinished.connect(lambda: self.hotkey_edited.emit(self.index))
        self.row.changed.connect(self.update_enabled)
        self.update_enabled()

    def update_enabled(self):
        self.shoot.setEnabled(self.row.ok)

    def set_hotkey(self, ok, reason=""):
        """ok: True=登録できた / False=できない / None=未設定。理由はマウスを乗せると出る。"""
        self.hotkey_state.setText({True: "✔", False: "✖", None: "—"}[ok])
        set_role(self.hotkey_state, {True: "ok", False: "error", None: "detail"}[ok])
        self.hotkey_state.setToolTip(reason)

    def set_last(self, text):
        self.row.trailing.setText(text)


# ------------------------------------------------------------------ 本体
class ShotWindow(QWidget):
    def __init__(self, settings_path=None, grabber=None):
        super().__init__()
        self.settings_path = Path(settings_path) if settings_path else DEFAULT_SETTINGS
        self.grabber = grabber or core.grab_image
        self.auto_timer = QTimer(self)
        self.auto_timer.setInterval(1000)
        self.auto_timer.timeout.connect(self.auto_tick)
        self.auto_running = False
        self.auto_next = None
        self.auto_params = {}
        self.auto_count = 0
        self._busy = False
        self.frame = RegionFrame()

        self.setObjectName("shotWindow")
        self.setWindowTitle("DIY AutoML  |  Shot")
        self.setMinimumWidth(640)
        available = QGuiApplication.primaryScreen().availableGeometry().height()
        self.resize(860, max(640, min(1000, available - 40)))
        family = japanese_font_family()
        if family is not None:
            font = self.font()
            font.setFamily(family)
            self.setFont(font)
        self.setStyleSheet(STYLE)

        self.output = OutputPanel()
        self.tabs = QTabWidget()
        self.tabs.addTab(tab_page(self.build_range_tab()), "範囲指定")
        self.tabs.addTab(self.build_auto_tab(), "自動撮影")
        self.tabs.addTab(tab_page(self.build_manual_tab()), "手動撮影")

        self.log_file_check = QCheckBox("ログをファイルにも出力する（delay_shot.log）")
        self.log_file_check.setChecked(True)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(1000)
        self.log_view.setFixedHeight(80)
        log_head = QHBoxLayout()
        log_head.addWidget(text_label("ログ", "section"))
        log_head.addStretch(1)
        log_head.addWidget(self.log_file_check)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(10)
        menu = QMenuBar(self)
        menu.addMenu("ヘルプ").addAction("使い方…").triggered.connect(self.show_help)
        layout.setMenuBar(menu)
        layout.addWidget(self.output)
        layout.addWidget(self.tabs, 1)
        layout.addLayout(log_head)
        layout.addWidget(self.log_view)

        self.range_row.changed.connect(self.update_range_metric)
        self.range_row.changed.connect(self.update_auto_controls)
        self.auto_row.changed.connect(self.update_auto_controls)
        self.auto_mode.currentIndexChanged.connect(self.update_auto_controls)
        self.skip_edit.textChanged.connect(self.update_auto_controls)
        for w in (self.auto_header, self.skip_edit):
            w.textChanged.connect(self.update_preview)
        self.interval.timeChanged.connect(self.update_preview)
        self.output.format.currentIndexChanged.connect(self.update_preview)
        self.manual_naming.currentIndexChanged.connect(self.update_manual_controls)

        self.hotkey_filter = HotkeyFilter(self.on_hotkey)
        QApplication.instance().installNativeEventFilter(self.hotkey_filter)

        self.load_settings()
        self.update_range_metric()
        self.update_auto_controls()
        self.update_manual_controls()
        self.update_preview()
        self.register_hotkeys()
        self.auto_status.setText("停止中")

    # ---------------- 画面づくり
    def build_range_tab(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 12, 4, 8)
        lay.setSpacing(10)
        lay.addWidget(text_label("撮影範囲を決める", "section"))
        lay.addWidget(text_label("「範囲を指定」を押すと画面が暗くなります。撮りたい範囲をドラッグしてください（Escで中止）。"
                                 "指定したあと、「保存」で下のファイルに書き込みます。", "detail"))
        self.range_row = RegionFileRow(must_exist=False, default=DEFAULT_REGION_FILE)
        lay.addWidget(self.range_row)
        self.pending_region = None            # 指定したが、まだ保存していない範囲
        pick_row = QHBoxLayout()
        self.pick_button = QPushButton("範囲を指定…")
        self.pick_button.setObjectName("runButton")
        self.range_frame_button = QPushButton("赤枠で確認（5秒）")
        pick_row.addWidget(self.pick_button)
        pick_row.addWidget(self.range_frame_button)
        pick_row.addStretch(1)
        lay.addLayout(pick_row)
        box, inner = panel()
        self.range_caption = text_label("今の範囲", "section")
        self.range_size = text_label("—", "metric")
        self.range_detail = text_label("", "detail")
        self.save_pending_button = QPushButton("保存")
        self.save_pending_button.setObjectName("runButton")
        self.discard_pending_button = QPushButton("破棄")
        self.save_as_button = QPushButton("名前を付けて保存…")
        decide = QHBoxLayout()
        decide.addWidget(self.save_pending_button)
        decide.addWidget(self.discard_pending_button)
        decide.addWidget(self.save_as_button)
        decide.addStretch(1)
        inner.addWidget(self.range_caption)
        inner.addWidget(self.range_size)
        inner.addWidget(self.range_detail)
        inner.addLayout(decide)
        lay.addWidget(box)
        lay.addStretch(1)
        self.pick_button.clicked.connect(self.pick_range)
        self.range_frame_button.clicked.connect(self.show_range_frame)
        self.save_pending_button.clicked.connect(self.save_pending)
        self.discard_pending_button.clicked.connect(self.discard_pending)
        self.save_as_button.clicked.connect(self.save_pending_as)
        return page

    def build_auto_tab(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 12, 4, 8)
        lay.setSpacing(10)
        lay.addWidget(text_label("自動撮影", "section"))
        lay.addWidget(text_label("開始と終了の時刻のあいだ、一定の間隔で撮り続けます。ウィンドウは開いたままにしてください。", "detail"))
        self.auto_row = RegionFileRow(must_exist=True, frame=True, default=DEFAULT_REGION_FILE)
        lay.addWidget(self.auto_row)
        self.auto_row.frame_button.clicked.connect(lambda: self.show_frame(self.auto_row))

        self.auto_header = QLineEdit()
        self.auto_header.setPlaceholderText("空欄でOK（例: A_ ）")
        self.preview = text_label(role="detail")
        self.preview.setWordWrap(False)
        head_row = labeled("ファイル名のヘッダー", self.auto_header, 1)
        head_row.setSpacing(10)
        head_row.addWidget(self.preview)
        lay.addLayout(head_row)

        self.auto_mode = QComboBox()
        for key, label in core.MODE_LABELS.items():
            self.auto_mode.addItem(label, key)
        self.auto_mode.setCurrentIndex(self.auto_mode.findData(core.MODE_HOLIDAY))
        lay.addLayout(labeled("撮影モード", self.auto_mode, 1))

        self.skip_edit = QLineEdit(str(DEFAULT_SKIP_FILE))
        self.skip_browse = QPushButton("参照…")
        self.skip_browse.clicked.connect(self.choose_skip)
        self.skip_status = text_label(role="detail")
        self.skip_status.setWordWrap(False)
        skip_row = QHBoxLayout()
        skip_row.setSpacing(8)
        skip_row.addWidget(text_label("休業日リスト"))
        skip_row.addWidget(self.skip_edit, 1)
        skip_row.addWidget(self.skip_browse)
        skip_row.addWidget(self.skip_status)
        lay.addLayout(skip_row)

        self.t_start = QTimeEdit(QTime(5, 0))
        self.t_end = QTimeEdit(QTime(10, 0))
        for t in (self.t_start, self.t_end):
            t.setDisplayFormat("HH:mm")
        self.interval = QTimeEdit(QTime(0, 5, 0))
        self.interval.setDisplayFormat("HH:mm:ss")
        self.interval.setMinimumTime(QTime(0, 0, 1))
        self.interval.setToolTip("撮影の間隔（時:分:秒）。上限は 23:59:59（約1440分）です。")
        self.allday_button = QPushButton("終日（00:00〜23:59）")
        self.allday_button.clicked.connect(lambda: (self.t_start.setTime(QTime(0, 0)), self.t_end.setTime(QTime(23, 59))))
        times = QHBoxLayout()
        times.setSpacing(16)
        times.addLayout(labeled("開始", self.t_start))
        times.addLayout(labeled("終了", self.t_end))
        times.addLayout(labeled("間隔（時:分:秒）", self.interval))
        times.addWidget(self.allday_button)
        times.addStretch(1)
        lay.addLayout(times)

        self.keep_awake = QCheckBox("撮影中は、パソコンが自動でスリープしないようにする")
        self.keep_awake.setChecked(True)
        self.keep_awake.setToolTip("オンにすると、撮影を始めてから止めるまで、Windowsが自動でスリープに入るのを防ぎます。")
        lay.addWidget(self.keep_awake)
        lay.addWidget(text_label("防げるのは「自動のスリープ」だけです。画面のロック、手動のスリープ、ふたを閉じる操作は防げません"
                                 "（スリープ中・ロック中は、黒い画像になります）。", "detail"))
        lay.addStretch(1)

        # 開始ボタンは、スクロールしても見えるよう、タブの下に固定する
        self.auto_button = QPushButton("撮影開始")
        self.auto_button.setObjectName("runButton")
        self.auto_button.setMinimumWidth(130)
        self.auto_button.clicked.connect(self.toggle_auto)
        self.auto_status = text_label("停止中", "detail")
        run_box = QWidget()
        run = QHBoxLayout(run_box)
        run.setContentsMargins(4, 8, 4, 8)
        run.addWidget(self.auto_button)
        run.addWidget(self.auto_status, 1)
        container = QWidget()
        outer = QVBoxLayout(container)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(tab_page(page), 1)
        outer.addWidget(run_box)
        self.auto_inputs = (self.auto_row, self.auto_header, self.auto_mode, self.skip_edit, self.skip_browse,
                            self.t_start, self.t_end, self.interval, self.allday_button, self.keep_awake)
        return container

    def build_manual_tab(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 12, 4, 8)
        lay.setSpacing(10)
        lay.addWidget(text_label("範囲ファイルを4つまで使い分けます。ボタンか、ホットキー（どの画面からでも効きます）で撮影します。", "detail"))
        box, inner = panel()
        self.manual_naming = QComboBox()
        self.manual_naming.addItem("時刻名（月日_時分）", "time")
        self.manual_naming.addItem("通し番号（開始番号を指定）", "serial")
        self.manual_numbering = QCheckBox("同名があれば番号を付ける（_2, _3 …）")
        self.manual_numbering.setChecked(True)
        self.serial_width = QSpinBox()
        self.serial_width.setRange(1, 8)
        self.serial_width.setValue(4)
        self.naming_note = text_label(role="detail")
        top = QHBoxLayout()
        top.setSpacing(16)
        top.addLayout(labeled("ファイル名", self.manual_naming, 1))
        top.addWidget(self.manual_numbering)
        top.addLayout(labeled("桁数", self.serial_width))
        inner.addLayout(top)
        inner.addWidget(self.naming_note)
        lay.addWidget(box)
        self.slots = []
        for i in range(SLOTS):
            slot = SlotPanel(i, default_region=str(DEFAULT_REGION_FILE) if i == 0 else "",
                             default_hotkey=f"Ctrl+Shift+{i + 1}")
            slot.shoot_requested.connect(lambda idx: self.capture_slot(idx, interactive=True))
            slot.pick_requested.connect(self.pick_slot)
            slot.frame_requested.connect(lambda idx: self.show_frame(self.slots[idx].row))
            slot.hotkey_edited.connect(lambda idx: self.register_hotkeys())
            self.slots.append(slot)
            lay.addWidget(slot)
        lay.addStretch(1)
        return page

    # ---------------- ログ・設定
    def log(self, message):
        line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {message}"
        self.log_view.appendPlainText(line)
        if self.log_file_check.isChecked():
            try:
                with open(LOG_FILE, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass

    def settings_dict(self):
        return {
            "outdir": self.output.folder(), "format": self.output.fmt(),
            "hide_window": self.output.hide_check.isChecked(), "log_file": self.log_file_check.isChecked(),
            "range_file": self.range_row.path(),
            "auto": {
                "region_file": self.auto_row.path(), "header": self.auto_header.text(),
                "mode": self.auto_mode.currentData(), "skip_file": self.skip_edit.text(),
                "start": self.t_start.time().toString("HH:mm"), "end": self.t_end.time().toString("HH:mm"),
                "interval_s": self.interval_seconds(), "keep_awake": self.keep_awake.isChecked(),
            },
            "manual": {
                "naming": self.manual_naming.currentData(), "numbering": self.manual_numbering.isChecked(),
                "width": self.serial_width.value(),
                "slots": [{"region_file": s.row.path(), "header": s.header.text(),
                           "number": s.number.value(), "hotkey": s.hotkey.text()} for s in self.slots],
            },
        }

    def save_settings(self):
        try:
            self.settings_path.write_text(json.dumps(self.settings_dict(), ensure_ascii=False, indent=2),
                                          encoding="utf-8")
        except OSError:
            pass

    def load_settings(self):
        try:
            d = json.loads(self.settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(d, dict):
            return
        a, m = d.get("auto") or {}, d.get("manual") or {}
        if d.get("outdir"):
            self.output.edit.setText(d["outdir"])
        i = self.output.format.findData(d.get("format"))
        if i >= 0:
            self.output.format.setCurrentIndex(i)
        self.output.hide_check.setChecked(bool(d.get("hide_window", True)))
        self.log_file_check.setChecked(bool(d.get("log_file", True)))
        if d.get("range_file"):
            self.range_row.set_path(d["range_file"])
        if a.get("region_file"):
            self.auto_row.set_path(a["region_file"])
        self.auto_header.setText(a.get("header", ""))
        i = self.auto_mode.findData(a.get("mode"))
        if i >= 0:
            self.auto_mode.setCurrentIndex(i)
        if a.get("skip_file"):
            self.skip_edit.setText(a["skip_file"])
        for edit, key in ((self.t_start, "start"), (self.t_end, "end")):
            t = QTime.fromString(a.get(key, ""), "HH:mm")
            if t.isValid():
                edit.setTime(t)
        seconds = a.get("interval_s")
        if seconds is None and isinstance(a.get("interval"), (int, float)):    # 旧い設定（分）
            seconds = round(a["interval"] * 60)
        if isinstance(seconds, (int, float)) and 1 <= seconds < 86400:
            self.interval.setTime(QTime(0, 0, 0).addSecs(int(seconds)))
        self.keep_awake.setChecked(bool(a.get("keep_awake", True)))
        i = self.manual_naming.findData(m.get("naming"))
        if i >= 0:
            self.manual_naming.setCurrentIndex(i)
        self.manual_numbering.setChecked(bool(m.get("numbering", True)))
        if isinstance(m.get("width"), int):
            self.serial_width.setValue(m["width"])
        for slot, s in zip(self.slots, m.get("slots") or []):
            if not isinstance(s, dict):
                continue
            slot.row.set_path(s.get("region_file", ""))
            slot.header.setText(s.get("header", ""))
            if isinstance(s.get("number"), int):
                slot.number.setValue(s["number"])
            if s.get("hotkey") is not None:
                slot.hotkey.setText(s["hotkey"])

    def show_help(self):
        QMessageBox.information(self, "使い方", (
            "1. 最上段で、スクショの保存先と形式を決めます。\n"
            "2. 「範囲指定」タブで、撮りたい範囲をドラッグして範囲ファイルに保存します（赤枠で確認できます）。\n"
            "3. 「自動撮影」タブ: 開始・終了時刻と間隔を決め、「撮影開始」を押します。ウィンドウは開いたままにしてください。\n"
            "4. 「手動撮影」タブ: 範囲ファイルを4つまで使い分けます。ボタンか、ホットキー（既定 Ctrl+Shift+1〜4）で撮影します。\n\n"
            "休業日リスト: 1行に1日、YYYY-MM-DD の形式で書きます（# 以降はコメント）。\n"
            "範囲ファイルは delay_shot.py と共用できます。"))

    # ---------------- 共通チェック・撮影
    def common_error(self):
        if not self.output.folder():
            return "保存先フォルダを指定してください"
        return None

    def take(self, region, path, fmt, tag):
        """1枚撮って保存する。失敗しても全体は止めない。"""
        if self._busy:
            self.log(f"[{tag}] 前の撮影中のため、今回は見送りました")
            return False
        self._busy = True
        hidden = False
        try:
            self.frame.hide_now()
            if (self.output.hide_check.isChecked() and self.isVisible() and not self.isMinimized()
                    and self.window_overlaps(region)):
                hidden = True
                self.setWindowOpacity(0.0)
                QApplication.processEvents()
                QThread.msleep(150)
                QApplication.processEvents()
            try:
                image = self.grabber(region)
            except Exception as e:
                self.log(f"[失敗] 撮影できませんでした: {e!r}")
                return False
            finally:
                if hidden:
                    self.setWindowOpacity(1.0)
            try:
                core.save_image(image, path, fmt)
            except Exception as e:
                self.log(f"[失敗] 保存できませんでした: {e!r}")
                return False
            self.log(f"[{tag}] 保存 {Path(path).name}")
            return True
        finally:
            self._busy = False

    def window_overlaps(self, region):
        rect = winapi.window_rect(int(self.winId()))
        if rect is None:
            return True
        left, top, right, bottom = region
        return not (rect[2] <= left or rect[0] >= right or rect[3] <= top or rect[1] >= bottom)

    def show_frame(self, row):
        row.refresh()
        if row.region is None:
            QMessageBox.warning(self, "赤枠", "範囲ファイルが正しく読めないため、枠を出せません。")
            return
        self.frame.show_region(row.region)

    # ---------------- 範囲指定
    def run_picker(self):
        self.frame.hide_now()
        self.setWindowOpacity(0.0)
        QApplication.processEvents()
        QThread.msleep(150)
        try:
            return pick_region()
        finally:
            self.setWindowOpacity(1.0)
            self.raise_()
            self.activateWindow()

    def pick_into(self, row, default_name="delay_shot_config.json"):
        path = row.path()
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "範囲ファイルの保存先", str(APP_DIR / default_name),
                                                  "JSON (*.json)")
            if not path:
                return
            row.set_path(path)
        region = self.run_picker()
        if region is None:
            self.log("範囲の指定を中止しました")
            return
        try:
            core.write_region(path, region)
        except OSError as e:
            QMessageBox.warning(self, "範囲の保存", f"範囲ファイルに書けませんでした。\n{e}")
            return
        row.refresh()
        self.log(f"範囲を保存しました: {path}  {region}  （{region[2] - region[0]}×{region[3] - region[1]} px）")
        if row is self.range_row and not self.auto_row.path():
            self.auto_row.set_path(path)
        if row.region is not None:
            self.frame.show_region(row.region)
        self.save_settings()

    def pick_slot(self, index):
        self.pick_into(self.slots[index].row, default_name=f"region{index + 1}.json")

    def update_range_metric(self):
        pending = self.pending_region
        r = pending if pending is not None else self.range_row.region
        self.range_caption.setText("指定した範囲（まだ保存していません）" if pending is not None else "今の範囲")
        if r is None:
            self.range_size.setText("—")
            self.range_detail.setText("範囲ファイルがまだ読めません")
        else:
            self.range_size.setText(f"{r[2] - r[0]} × {r[3] - r[1]} px")
            self.range_detail.setText(f"左 {r[0]} ／ 上 {r[1]} ／ 右 {r[2]} ／ 下 {r[3]}")
        self.save_pending_button.setEnabled(pending is not None)
        self.discard_pending_button.setEnabled(pending is not None)
        self.save_as_button.setEnabled(pending is not None or self.range_row.ok)

    def pick_range(self):
        """範囲をドラッグで指定する。ここでは保存せず、「保存」か「破棄」を待つ。"""
        region = self.run_picker()
        if region is None:
            self.log("範囲の指定を中止しました")
            return
        self.pending_region = region
        self.update_range_metric()
        self.frame.show_region(region)
        self.log(f"範囲を指定しました（まだ保存していません）: {region}  （{region[2] - region[0]}×{region[3] - region[1]} px）")

    def show_range_frame(self):
        if self.pending_region is not None:
            self.frame.show_region(self.pending_region)
        else:
            self.show_frame(self.range_row)

    def write_range(self, path, region):
        """範囲ファイルに書く。書けなければ警告して False。"""
        try:
            core.write_region(path, region)
        except OSError as e:
            QMessageBox.warning(self, "範囲の保存", f"範囲ファイルに書けませんでした。\n{e}")
            return False
        self.log(f"範囲を保存しました: {path}  {region}  （{region[2] - region[0]}×{region[3] - region[1]} px）")
        return True

    def save_pending(self):
        if self.pending_region is None:
            return
        path = self.range_row.path()
        if not path:
            self.save_pending_as()
            return
        if self.write_range(path, self.pending_region):
            self.finish_range_save(path)

    def discard_pending(self):
        if self.pending_region is None:
            return
        self.pending_region = None
        self.frame.hide_now()
        self.update_range_metric()
        self.log("指定した範囲を破棄しました（保存していません）")

    def save_pending_as(self):
        """ふつうの「名前を付けて保存」の画面を開く。未保存の範囲があればそれを、なければ今のファイルの範囲を保存する。"""
        region = self.pending_region if self.pending_region is not None else self.range_row.region
        if region is None:
            return
        start = self.range_row.path() or str(DEFAULT_REGION_FILE)
        path, _ = QFileDialog.getSaveFileName(self, "範囲ファイルを名前を付けて保存", start, "JSON (*.json);;すべて (*)")
        if not path:
            return
        if not Path(path).suffix:
            path += ".json"
        if self.write_range(path, region):
            self.range_row.set_path(path)
            self.finish_range_save(path)

    def finish_range_save(self, path):
        self.pending_region = None
        self.range_row.refresh()
        self.update_range_metric()
        if not self.auto_row.path():
            self.auto_row.set_path(path)
        self.save_settings()

    # ---------------- 自動撮影
    def choose_skip(self):
        p, _ = QFileDialog.getOpenFileName(self, "休業日リストを選ぶ", self.skip_edit.text() or str(APP_DIR),
                                           "テキスト (*.txt);;すべて (*)")
        if p:
            self.skip_edit.setText(p)

    def update_auto_controls(self):
        uses_list = self.auto_mode.currentData() != core.MODE_BUSINESS
        idle = not self.auto_running
        self.skip_edit.setEnabled(uses_list and idle)
        self.skip_browse.setEnabled(uses_list and idle)
        if not uses_list:
            self.skip_status.setText("営業日モードでは使いません")
            set_role(self.skip_status, "detail")
        else:
            path = Path(self.skip_edit.text().strip() or "-")
            if path.is_file():
                days, warnings = core.load_skip_dates(path)
                self.skip_status.setText(f"✔ {len(days)}日" + ("（読めない行あり）" if warnings else ""))
                set_role(self.skip_status, "ok")
            else:
                self.skip_status.setText("ファイルなし（リストの日なし）")
                set_role(self.skip_status, "detail")
        self.auto_button.setEnabled(self.auto_running or self.auto_row.ok)

    def update_preview(self):
        header = self.auto_header.text()
        err = core.header_error(header)
        if err:
            self.preview.setText("✖ " + err)
            set_role(self.preview, "error")
            return
        step_s = self.interval_seconds()
        now = dt.datetime.now()
        pattern = "%m%d_%H%M%S" if step_s % 60 else "%m%d_%H%M"
        self.preview.setText(f"保存名の例: {core.clean_header(header)}{now.strftime(pattern)}.{self.output.fmt()}")
        set_role(self.preview, "detail")

    def interval_seconds(self):
        return QTime(0, 0, 0).secsTo(self.interval.time())

    def toggle_auto(self):
        if self.auto_running:
            self.stop_auto()
        else:
            self.start_auto()

    def compute_next(self, after, report=False):
        p = self.auto_params
        skip, warnings = core.load_skip_dates(p["skip_file"] if p["mode"] != core.MODE_BUSINESS else None)
        if report:
            for w in warnings:
                self.log(f"[警告] {w}")
        return core.next_tick(after, p["start_s"], p["end_s"], p["step_s"], p["mode"], skip)

    def start_auto(self):
        problems = []
        if not self.auto_row.ok:
            problems.append("範囲ファイルが正しくありません（" + self.auto_row.status.text().lstrip("✖ ") + "）")
        if self.common_error():
            problems.append(self.common_error())
        if core.header_error(self.auto_header.text()):
            problems.append("ヘッダー: " + core.header_error(self.auto_header.text()))
        start_s = core.hm_to_seconds(self.t_start.time().toString("HH:mm"))
        end_s = core.hm_to_seconds(self.t_end.time().toString("HH:mm"))
        if start_s >= end_s:
            problems.append("開始時刻は終了時刻より前にしてください（日をまたぐ設定はできません）")
        if problems:
            QMessageBox.warning(self, "撮影を始められません", "\n".join("・" + t for t in problems))
            return
        step_s = self.interval_seconds()
        self.auto_params = {
            "region": self.auto_row.region, "header": self.auto_header.text(), "mode": self.auto_mode.currentData(),
            "skip_file": self.skip_edit.text().strip() or None, "start_s": start_s, "end_s": end_s,
            "step_s": step_s, "with_seconds": (step_s % 60) != 0,
        }
        self.auto_count = 0
        self.auto_next = self.compute_next(dt.datetime.now(), report=True)
        self.auto_running = True
        if self.keep_awake.isChecked():
            winapi.set_keep_awake(True)
        for w in self.auto_inputs:
            w.setEnabled(False)
        self.auto_button.setText("撮影を停止")
        self.auto_button.setEnabled(True)
        self.auto_timer.start()
        p = self.auto_params
        self.log(f"自動撮影を開始: {core.MODE_LABELS[p['mode']]} ／ {self.t_start.time().toString('HH:mm')}〜"
                 f"{self.t_end.time().toString('HH:mm')} ／ {core.fmt_step(step_s)}おき")
        if self.auto_next is None:
            self.log("[注意] 撮影できる日が見つかりません（休業日リストを確認してください）")
        else:
            self.log(f"最初の撮影予定: {self.auto_next:%Y-%m-%d %H:%M:%S}")
        self.save_settings()
        self.update_auto_status()

    def stop_auto(self):
        self.auto_timer.stop()
        self.auto_running = False
        self.auto_next = None
        winapi.set_keep_awake(False)
        for w in self.auto_inputs:
            w.setEnabled(True)
        self.auto_button.setText("撮影開始")
        self.log(f"自動撮影を停止しました（この回の撮影枚数 {self.auto_count}）")
        self.update_auto_controls()
        self.update_auto_status()

    def auto_tick(self):
        if not self.auto_running:
            return
        now = dt.datetime.now()
        p = self.auto_params
        if self.auto_next is not None and now >= self.auto_next:
            tick = self.auto_next
            late = (now - tick).total_seconds()
            if late > min(60, p["step_s"]):
                self.log(f"[飛ばし] {tick:%m/%d %H:%M:%S} の撮影は {late:.0f} 秒遅れたため見送りました（スリープ復帰など）")
            else:
                path = core.time_name(self.output.folder(), p["header"], tick, self.output.fmt(),
                                      with_seconds=p["with_seconds"], numbering=True)
                if self.take(p["region"], path, self.output.fmt(), "自動"):
                    self.auto_count += 1
            nxt = self.compute_next(max(dt.datetime.now(), tick + dt.timedelta(milliseconds=1)))
            if nxt is not None and nxt.date() != tick.date():
                self.log(f"次の撮影予定: {nxt:%Y-%m-%d %H:%M}")
            self.auto_next = nxt
        self.update_auto_status()

    def update_auto_status(self):
        if not self.auto_running:
            self.auto_status.setText("停止中")
            return
        if self.auto_next is None:
            self.auto_status.setText(f"撮影中 ｜ 撮影 {self.auto_count} 枚 ｜ 次の予定なし")
            return
        remain = max(0, int((self.auto_next - dt.datetime.now()).total_seconds()))
        n = self.auto_next
        self.auto_status.setText(
            f"撮影中 ｜ 撮影 {self.auto_count} 枚 ｜ 次: {n:%m/%d}（{WEEKDAYS[n.weekday()]}）{n:%H:%M:%S}"
            f"　あと {remain // 3600}:{remain % 3600 // 60:02d}:{remain % 60:02d}")

    # ---------------- 手動撮影
    def update_manual_controls(self):
        serial = self.manual_naming.currentData() == "serial"
        self.manual_numbering.setEnabled(not serial)
        self.serial_width.setEnabled(serial)
        for s in self.slots:
            s.number.setEnabled(serial)
        if serial:
            self.naming_note.setText("通し番号: 「次の番号」から振り、撮るたびに進みます（例 0025.jpg）。同名があれば次の空き番号にします。")
        else:
            self.naming_note.setText("時刻名: ヘッダー_月日_時分。チェックを外すと、重複しないよう秒まで付けます。")

    def capture_slot(self, index, interactive=False):
        slot = self.slots[index]
        tag = f"手動{index + 1}"
        slot.row.refresh()
        problem = None
        if not slot.row.ok:
            problem = "範囲ファイルが正しくありません（" + slot.row.status.text().lstrip("✖ ") + "）"
        elif self.common_error():
            problem = self.common_error()
        elif core.header_error(slot.header.text()):
            problem = "ヘッダー: " + core.header_error(slot.header.text())
        if problem:
            self.log(f"[{tag}] 撮影できません: {problem}")
            if interactive:
                QMessageBox.warning(self, "撮影できません", problem)
            return False
        fmt, header, outdir = self.output.fmt(), slot.header.text(), self.output.folder()
        serial = self.manual_naming.currentData() == "serial"
        if serial:
            want = slot.number.value()
            path, number = core.serial_name(outdir, header, want, self.serial_width.value(), fmt)
            if number != want:
                self.log(f"[注意] {want} 番は既にあるため、{number} 番にします")
        else:
            path = core.time_name(outdir, header, dt.datetime.now(), fmt, numbering=self.manual_numbering.isChecked())
        if not self.take(slot.row.region, path, fmt, tag):
            return False
        slot.set_last(f"最後: {path.name}（{dt.datetime.now():%H:%M:%S}）")
        if serial:
            slot.number.setValue(number + 1)
        self.save_settings()
        return True

    # ---------------- ホットキー
    def register_hotkeys(self):
        for i in range(SLOTS):
            winapi.unregister_hotkey(i + 1)
        for i, slot in enumerate(self.slots):
            text = slot.hotkey.text().strip()
            if not text:
                slot.set_hotkey(None, "ホットキーなし")
                continue
            try:
                text = winapi.normalize_hotkey(text)
                slot.hotkey.setText(text)
            except ValueError as e:
                slot.set_hotkey(False, str(e))
                continue
            ok, reason = winapi.register_hotkey(i + 1, text)
            if ok:
                slot.set_hotkey(True, f"{text} を登録しました（どの画面からでも撮影できます）")
            elif winapi.IS_WIN:
                slot.set_hotkey(False, reason)
                self.log(f"[注意] ホットキー {text}（撮影範囲{i + 1}）を登録できません: {reason}")
            else:
                slot.set_hotkey(None, reason)

    def on_hotkey(self, hotkey_id):
        index = hotkey_id - 1
        if 0 <= index < SLOTS:
            QTimer.singleShot(0, lambda: self.capture_slot(index, interactive=False))

    # ---------------- 終了
    def closeEvent(self, event):
        if self.auto_running:
            answer = QMessageBox.question(self, "自動撮影中です", "自動撮影を止めて終了しますか？")
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.stop_auto()
        self.save_settings()
        for i in range(SLOTS):
            winapi.unregister_hotkey(i + 1)
        winapi.set_keep_awake(False)
        self.frame.hide_now()
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("DIY AutoML Shot")
    window = ShotWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
