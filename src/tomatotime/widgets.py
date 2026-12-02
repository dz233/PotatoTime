"""可复用的圆形计时器、对话框与配色。"""

from datetime import timedelta
import math

from PySide6.QtCore import QLocale, Qt, Signal, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap, QPalette
from PySide6.QtWidgets import (QCalendarWidget, QCheckBox, QComboBox, QDateEdit, QDateTimeEdit, QDialog, QDialogButtonBox, QDoubleSpinBox,
                              QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QSpinBox, QVBoxLayout, QWidget)
from PySide6.QtWidgets import QListWidget, QListWidgetItem
from PySide6.QtWidgets import QApplication, QScrollArea, QPushButton, QTableView

from .core import now
from .themes import palette, stylesheet
from .branding import APP_NAME


def theme(dark=False):
    return stylesheet(dark)


class PopupCalendar(QCalendarWidget):
    def showEvent(self, event):
        super().showEvent(event)
        colors = palette(QApplication.instance().property("potatoTheme"))
        view = self.findChild(QTableView)
        colors_for_dates = view.palette()
        for role, color in ((QPalette.ColorRole.Base, colors["card"]), (QPalette.ColorRole.Window, colors["bg"]),
                            (QPalette.ColorRole.Text, colors["text"]), (QPalette.ColorRole.Highlight, colors["accent"]),
                            (QPalette.ColorRole.HighlightedText, "#ffffff")):
            colors_for_dates.setColor(role, QColor(color))
        colors_for_dates.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(colors["muted"]))
        view.setPalette(colors_for_dates)


def calendar_popup(edit, display_format="yyyy-MM-dd"):
    edit.setDisplayFormat(display_format)
    edit.setCalendarPopup(True)
    calendar = PopupCalendar(edit)
    calendar.setLocale(QLocale(QLocale.Language.Chinese, QLocale.Country.China))
    calendar.setFirstDayOfWeek(Qt.DayOfWeek.Monday)
    calendar.setHorizontalHeaderFormat(QCalendarWidget.HorizontalHeaderFormat.ShortDayNames)
    calendar.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
    calendar.setMinimumSize(300, 260)
    edit.setCalendarWidget(calendar)
    return edit


def icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#0078d4"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(2, 2, 60, 60)
    pen = QPen(QColor("white"), 5)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.drawArc(13, 13, 38, 38, 90 * 16, 280 * 16)
    painter.drawLine(32, 21, 32, 33)
    painter.drawLine(32, 33, 40, 37)
    painter.end()
    return QIcon(pixmap)


class DesktopNotice(QDialog):
    """不发系统通知、不抢输入焦点的桌面小弹窗。"""

    opened = Signal()

    def __init__(self, parent):
        super().__init__(parent, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle(APP_NAME + " · 提醒")
        self.setWindowIcon(icon())
        self.setFixedWidth(360)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        self.title = QLabel()
        self.title.setObjectName("subheading")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setWordWrap(True)
        self.body = QLabel()
        self.body.setTextFormat(Qt.TextFormat.PlainText)
        self.body.setWordWrap(True)
        layout.addWidget(self.title)
        layout.addWidget(self.body)
        actions = QHBoxLayout()
        self.open_button = QPushButton("打开应用")
        self.open_button.setObjectName("primary")
        close = QPushButton("关闭")
        for item in (self.open_button, close):
            item.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            actions.addWidget(item)
        layout.addLayout(actions)
        self.open_button.clicked.connect(lambda: (self.dismiss(), self.opened.emit()))
        close.clicked.connect(self.dismiss)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.dismiss)

    def present(self, title, body):
        self.title.setText(title)
        self.body.setText(body)
        self.adjustSize()
        screen = self.parentWidget().screen() or QApplication.primaryScreen()
        if screen:
            area = screen.availableGeometry()
            self.move(area.right() - self.width() - 20, area.bottom() - self.height() - 20)
        self.show()
        self.timer.start(12000)

    def dismiss(self):
        self.timer.stop()
        self.hide()


class Ring(QWidget):
    def __init__(self, mini=False):
        super().__init__()
        self.mini = mini
        self.seconds, self.ratio, self.free, self.dark = 1500, 0, False, False
        self.setMinimumSize(190 if mini else 310, 190 if mini else 310)

    def update_time(self, seconds, ratio, free=False, dark=False):
        self.seconds, self.ratio, self.free, self.dark = seconds, ratio, free, dark
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = palette(self.dark)
        side = min(self.width(), self.height()) - 28
        x, y = (self.width() - side) / 2, (self.height() - side) / 2
        painter.setPen(QPen(QColor(colors["line"]), 8))
        painter.drawEllipse(int(x), int(y), int(side), int(side))
        pen = QPen(QColor(colors["accent"]), 8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawArc(int(x), int(y), int(side), int(side), 90 * 16, -int(min(1, self.ratio) * 360 * 16))
        painter.setPen(QColor(colors["text"]))
        painter.setFont(QFont("Segoe UI", 27 if self.mini else 45))
        seconds = int(self.seconds if self.free else math.ceil(self.seconds))
        display = f"{seconds // 60:02d}:{seconds % 60:02d}" if seconds < 360000 else f"{seconds // 3600}h"
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, display)
        painter.end()


class Form(QDialog):
    validation_failed = Signal(object)
    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(530, 560)
        self.setMinimumSize(430, 350)
        if QApplication.primaryScreen():
            self.setMaximumHeight(max(400, QApplication.primaryScreen().availableGeometry().height() - 60))
        self.layout_box = QVBoxLayout(self)
        form_widget = QWidget()
        self.form = QFormLayout(form_widget)
        self.form.setSpacing(12)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(form_widget)
        self.layout_box.addWidget(scroll, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("保存")
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.layout_box.addWidget(self.buttons)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setMaximumHeight(110)
        self.error_label.setStyleSheet("color:#c74646")
        self.error_label.setObjectName("validationError")
        self.error_label.hide()
        self.layout_box.insertWidget(self.layout_box.count() - 1, self.error_label)

    def validate_with(self, action):
        self.buttons.accepted.disconnect(self.accept)
        def submit():
            try:
                action()
            except (ValueError, OSError) as error:
                self.validation_exception = error
                self.error_label.setText(str(error))
                self.error_label.show()
                self.validation_failed.emit(error)
                self.adjustSize()
            else:
                self.accept()
        self.buttons.accepted.connect(submit)
        return submit

    def task_list(self, tasks, selected=(), label="关联任务（可多选）", *, group_status=False):
        widget = QListWidget()
        widget.setMaximumHeight(230 if group_status else 170)
        widget.setMinimumHeight(95)
        groups = (("未完成", [task for task in tasks if task["status"] not in ("done", "carried")]),
                  ("已完成", [task for task in tasks if task["status"] == "done"]),
                  ("已迁移", [task for task in tasks if task["status"] == "carried"])) if group_status else (("", tasks),)
        for heading, entries in groups:
            if heading and entries:
                header = QListWidgetItem(heading)
                header.setFlags(Qt.ItemFlag.NoItemFlags)
                widget.addItem(header)
            for task in entries:
                item = QListWidgetItem(task["title"])
                item.setData(Qt.ItemDataRole.UserRole, task["id"])
                if heading == "未完成":
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if task["id"] in selected else Qt.CheckState.Unchecked)
                widget.addItem(item)
        self.form.addRow(label, widget)
        return widget

    @staticmethod
    def selected_tasks(widget):
        return [widget.item(i).data(Qt.ItemDataRole.UserRole) for i in range(widget.count())
                if widget.item(i).checkState() == Qt.CheckState.Checked and widget.item(i).data(Qt.ItemDataRole.UserRole) is not None]

    def text(self, label, value="", multiline=False):
        widget = QPlainTextEdit(value) if multiline else QLineEdit(value)
        if multiline:
            widget.setMaximumHeight(100)
        self.form.addRow(label, widget)
        return widget

    def number(self, label, value=0, maximum=99999, decimal=False):
        widget = QDoubleSpinBox() if decimal else QSpinBox()
        widget.setRange(0, maximum)
        if decimal:
            widget.setDecimals(1)
        widget.setValue(value)
        self.form.addRow(label, widget)
        return widget

    def choice(self, label, entries, value=None):
        widget = QComboBox()
        for text, data in entries:
            widget.addItem(text, data)
        if value is not None:
            widget.setCurrentIndex(max(0, widget.findData(value)))
        self.form.addRow(label, widget)
        return widget

    def date_time(self, label, value=None, seconds=False):
        initial = value or now() + timedelta(minutes=10)
        widget = QDateTimeEdit(initial if seconds else initial.replace(second=0, microsecond=0))
        calendar_popup(widget, "yyyy-MM-dd HH:mm:ss" if seconds else "yyyy-MM-dd HH:mm")
        self.form.addRow(label, widget)
        return widget

    def date(self, label, value):
        widget = calendar_popup(QDateEdit(value))
        self.form.addRow(label, widget)
        return widget

    def check(self, label, value=False):
        widget = QCheckBox(label)
        widget.setChecked(value)
        self.form.addRow(widget)
        return widget

    def weekdays(self, selected=()):
        box = QWidget()
        layout = QHBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        checks = []
        for i, day in enumerate(("一", "二", "三", "四", "五", "六", "日")):
            check = QCheckBox(day)
            check.setChecked(i in selected)
            layout.addWidget(check)
            checks.append(check)
        self.form.addRow("每周星期", box)
        return checks


class HeightHandle(QWidget):
    resized = Signal(int)

    def __init__(self, target):
        super().__init__()
        self.target = target
        self.setFixedHeight(12)
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        self.setToolTip("上下拖动调整待办列表高度")

    def mousePressEvent(self, event):
        self.origin = event.globalPosition().y()
        self.initial = self.target.height()

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton:
            height = max(140, min(850, self.initial + int(event.globalPosition().y() - self.origin)))
            self.target.setFixedHeight(height)
            self.resized.emit(height)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(QPen(QColor("#91abc8"), 2))
        painter.drawLine(self.width() // 2 - 20, 6, self.width() // 2 + 20, 6)
