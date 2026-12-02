"""四个主要页面：今日、专注、历史、设置。"""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime, timedelta
import json
from pathlib import Path

from PySide6.QtCore import QDate, Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDateEdit,
    QDialog, QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
    QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox,
    QDoubleSpinBox, QStackedWidget, QSystemTrayIcon, QTableWidget, QTableWidgetItem,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget, QLineEdit)

from .audio import EVENTS
from .synthesis import DEFAULT_PRESETS, PRESETS
from .core import Config, LABELS, day_seconds, minutes, now, parse
from .allocation import assignments, effective_before, references, task_title
from .widgets import DesktopNotice, Form, Ring, HeightHandle, calendar_popup, icon, theme
from .storage import MAX_PLAN_DAYS
from . import __version__
from .branding import APP_NAME, APP_TITLE
from .themes import THEMES
from .quotes import QuoteClient


def label(text, name=None):
    widget = QLabel(text)
    if name:
        widget.setObjectName(name)
    widget.setWordWrap(True)
    return widget


def button(text, callback, primary=False):
    widget = QPushButton(text)
    if primary:
        widget.setObjectName("primary")
    widget.clicked.connect(callback)
    return widget


def card():
    box = QFrame()
    box.setObjectName("card")
    layout = QVBoxLayout(box)
    layout.setContentsMargins(20, 18, 20, 18)
    layout.setSpacing(12)
    return box, layout


def table(columns):
    widget = QTableWidget(0, len(columns))
    widget.setHorizontalHeaderLabels(columns)
    widget.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    widget.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    widget.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    widget.verticalHeader().hide()
    widget.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    widget.setAlternatingRowColors(True)
    return widget


class MainWindow(QMainWindow):
    def __init__(self, controller, audio, no_tray=False, auto_tick=True):
        super().__init__()
        self.ctrl, self.store, self.audio = controller, controller.store, audio
        self.quitting = False
        self.dialogs = []
        self.summary_savers = []
        self.note_id = None
        self.note_pending = None
        self.day_pending = None
        self.loaded_day = None
        self.notice_dialog = None
        self.notification_popup = None
        self.countup_dialog = None
        self.notice_records = []
        self.deferred_dialog = None
        self.was_active = False
        self.was_resting = False
        self.mini = None
        self.tray = None
        self.selected_tasks = list(self.ctrl.task_ids)
        self.focus_task_day = None
        self.focus_selection_explicit = False
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(icon())
        self.resize(1180, 840)
        self.setMinimumSize(980, 680)
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setSingleShot(True)
        self.refresh_timer.timeout.connect(self.refresh)
        self.note_timer = QTimer(self)
        self.note_timer.setSingleShot(True)
        self.note_timer.timeout.connect(self.flush_note)
        self.day_timer = QTimer(self)
        self.day_timer.setSingleShot(True)
        self.day_timer.timeout.connect(self.flush_day)

        root = QWidget()
        row = QHBoxLayout(root)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(175)
        navigation = QVBoxLayout(sidebar)
        navigation.setContentsMargins(12, 24, 12, 18)
        navigation.addWidget(label(APP_NAME, "subheading"))
        byline = label("by dz233 · 专注与学习日志", "muted")
        byline.setStyleSheet("font-size:11px")
        navigation.addWidget(byline)
        navigation.addWidget(label("专注，也留下一点收获", "muted"))
        navigation.addSpacing(24)
        self.pages = QStackedWidget()
        self.nav_buttons = []
        for index, text in enumerate(("今日", "专注", "历史", "设置")):
            item = QPushButton(text)
            item.setObjectName("nav")
            item.setCheckable(True)
            item.clicked.connect(lambda checked=False, i=index: self.navigate(i))
            navigation.addWidget(item)
            self.nav_buttons.append(item)
        navigation.addStretch()
        navigation.addWidget(button("迷你窗口", self.show_mini))
        self.pin = QCheckBox("始终置顶")
        self.pin.setChecked(self.store.get("pinned", False))
        self.pin.toggled.connect(self.set_pinned)
        navigation.addWidget(self.pin)
        navigation.addWidget(label("记录保存在本机", "muted"))
        row.addWidget(sidebar)
        row.addWidget(self.pages, 1)
        self.setCentralWidget(root)
        self.create_today()
        self.create_focus()
        self.create_history()
        self.create_settings()
        self.apply_theme()
        self.ctrl.changed.connect(lambda: self.refresh_timer.start(120))
        self.ctrl.phase_changed.connect(self.phase_changed)
        self.ctrl.note_ready.connect(self.bind_note)
        self.ctrl.session_finished.connect(self.show_session_summary)
        self.ctrl.notices.connect(self.show_notices)
        self.ctrl.message.connect(lambda text: self.statusBar().showMessage(text, 30000))
        self.audio.error.connect(lambda text: self.statusBar().showMessage(text, 15000))
        self.ctrl.sound.connect(self.audio.queue)
        self.ctrl.countup_notice.connect(self.show_countup_notice)
        self.quotes = QuoteClient(self.store, self, network=auto_tick)
        self.quotes.refreshed.connect(self.set_quote)
        self.quotes.refresh()
        self.tick_timer = QTimer(self)
        self.tick_timer.timeout.connect(self.tick)
        if auto_tick:
            self.tick_timer.start(250)
        self.tray = None
        if not no_tray and QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(icon(), self)
            self.tray.setToolTip(APP_NAME)
            menu = QMenu(self)
            menu.addAction("打开窗口", self.reveal)
            menu.addAction("暂停／继续", lambda: self.guard(self.toggle_pause))
            menu.addAction("查看提醒", self.manage_reminders)
            menu.addSeparator()
            menu.addAction("退出", self.exit_app)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(lambda reason: self.reveal() if reason == QSystemTrayIcon.ActivationReason.DoubleClick else None)
            self.tray.show()
        geometry = self.store.get("geometry")
        if geometry:
            self.restoreGeometry(bytes.fromhex(geometry))
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self.pin.isChecked())
        self.refresh()
        self.phase_changed()
        self.navigate(0)
        if self.ctrl.recovery:
            self.navigate(1)
            self.statusBar().showMessage("发现未完成计划，已恢复为暂停状态；关闭期间未计入专注。可继续或结束。", 60000)
            if self.ctrl.timer.check_pending:
                QTimer.singleShot(0, lambda: self.show_countup_notice("countup_check"))
        if self.ctrl.last_note:
            self.bind_note(self.ctrl.last_note)

    def guard(self, action):
        try:
            return action()
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "请检查", str(error))

    def page(self, title, subtitle):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(26, 24, 26, 24)
        layout.setSpacing(16)
        layout.addWidget(label(title, "heading"))
        if subtitle:
            layout.addWidget(label(subtitle, "muted"))
        scroll.setWidget(content)
        self.pages.addWidget(scroll)
        return layout

    def navigate(self, index):
        self.pages.setCurrentIndex(index)
        for i, item in enumerate(self.nav_buttons):
            item.setChecked(i == index)
        if index == 2:
            self.flush_day()
            self.refresh_history()
        elif index == 1 and not self.ctrl.timer.active and not self.focus_selection_explicit:
            self.focus_task_day = self.local_today().toString("yyyy-MM-dd")
            self.refresh_focus_tasks()

    def local_today(self):
        return QDate(self.ctrl.clock.now().astimezone().date())

    def create_today(self):
        layout = self.page("今天，准备做些什么？", None)
        quote_row = QHBoxLayout()
        self.quote_label = label("", "muted")
        self.quote_label.setTextFormat(Qt.TextFormat.PlainText)
        quote_row.addWidget(self.quote_label, 1)
        self.quote_button = button("换一句", lambda: self.quotes.refresh(True))
        quote_row.addWidget(self.quote_button)
        layout.addLayout(quote_row)
        toolbar = QHBoxLayout()
        self.day_picker = calendar_popup(QDateEdit(self.local_today()))
        self.day_picker.dateChanged.connect(self.change_day)
        toolbar.addWidget(self.day_picker)
        toolbar.addWidget(button("回到今天", lambda: self.day_picker.setDate(self.local_today())))
        toolbar.addStretch()
        toolbar.addWidget(button("新建提醒", lambda: self.reminder_form()))
        toolbar.addWidget(button("管理提醒", self.manage_reminders))
        layout.addLayout(toolbar)
        stats_row = QHBoxLayout()
        self.stat_labels = []
        for title in ("实际专注", "完整番茄", "待办完成"):
            box, inner = card()
            inner.addWidget(label(title, "muted"))
            value = label("0", "stat")
            inner.addWidget(value)
            stats_row.addWidget(box)
            self.stat_labels.append(value)
        layout.addLayout(stats_row)
        box, inner = card()
        inner.addWidget(label("今日待办", "subheading"))
        self.task_estimate_total = label("", "muted")
        inner.addWidget(self.task_estimate_total)
        self.tasks_table = table(("完成", "任务", "备注", "预计／当日投入"))
        self.tasks_table.setMinimumHeight(180)
        self.tasks_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.tasks_table.itemChanged.connect(self.task_checked)
        self.tasks_table.cellDoubleClicked.connect(lambda *_: self.edit_task())
        inner.addWidget(self.tasks_table)
        handle = HeightHandle(self.tasks_table)
        handle.resized.connect(lambda height: self.store.set("task_table_height", height))
        inner.addWidget(handle)
        actions = QHBoxLayout()
        for text, action in (("添加", lambda: self.edit_task(True)), ("编辑", self.edit_task),
                             ("开始专注", self.focus_task), ("上移", lambda: self.move_task(-1)),
                             ("下移", lambda: self.move_task(1)), ("带到明天", self.carry_task), ("删除", self.delete_task)):
            actions.addWidget(button(text, lambda checked=False, fn=action: self.guard(fn)))
        inner.addLayout(actions)
        layout.addWidget(box)
        box, inner = card()
        self.upcoming = label("暂无待处理提醒", "muted")
        inner.addWidget(self.upcoming)
        inner.addWidget(label("当天备注", "subheading"))
        self.day_note = QPlainTextEdit()
        self.day_note.setPlaceholderText("今天的安排、状态或临时想法……")
        self.day_note.setMaximumHeight(85)
        self.day_note.textChanged.connect(self.queue_day)
        inner.addWidget(self.day_note)
        layout.addWidget(box)
        box, inner = card()
        inner.addWidget(label("今天的时间轴", "subheading"))
        self.timeline = self.make_timeline()
        inner.addWidget(self.timeline)
        inner.addWidget(button("补记时间段", lambda: self.manual_form(day=self.day_picker.date().toPython())))
        layout.addWidget(box)
        box, inner = card()
        self.daily_summary = label("", "muted")
        inner.addWidget(label("当日总结", "subheading"))
        inner.addWidget(self.daily_summary)
        self.day_review = QPlainTextEdit()
        self.day_review.setPlaceholderText("今天学到了什么？明天准备怎样调整？（可选）")
        self.day_review.setMaximumHeight(100)
        self.day_review.textChanged.connect(self.queue_day)
        inner.addWidget(self.day_review)
        actions = QHBoxLayout()
        actions.addWidget(button("结束今天", self.close_day, True))
        actions.addWidget(button("导出当日日志", lambda: self.export_day(self.selected_day())))
        inner.addLayout(actions)
        layout.addWidget(box)

    def selected_day(self):
        return self.day_picker.date().toString("yyyy-MM-dd")

    def change_day(self, *_):
        self.flush_day()
        self.refresh()

    def queue_day(self):
        self.day_pending = (self.selected_day(), self.day_note.toPlainText(), self.day_review.toPlainText())
        self.day_timer.start(400)

    def flush_day(self):
        self.day_timer.stop()
        if self.day_pending:
            day, note, reflection = self.day_pending
            self.day_pending = None
            self.store.save_day(day, note=note, reflection=reflection, closed=0)

    def task_id(self):
        row = self.tasks_table.currentRow()
        return self.tasks_table.item(row, 0).data(Qt.ItemDataRole.UserRole) if row >= 0 else None

    def edit_task(self, new=False):
        identity = None if new else self.task_id()
        data = self.store.one("tasks", identity) if identity else None
        if not new and not data:
            return
        plan = self.store.task_plan(data)
        template = plan or data
        form = Form("添加待办" if new else "编辑待办", self)
        title = form.text("任务", template["title"] if template else "")
        notes = form.text("备注", template["notes"] if template else "", True)
        estimate = form.number("预计分钟（0 表示不填）", template["estimate"] / 60 if template else 0, decimal=True)
        unit = form.choice("估时单位", [("分钟", 60), ("小时", 3600), ("番茄（按当前专注时长）", self.focus_minutes.value() * 60)])
        state = form.choice("状态", [("未完成", "todo"), ("进行中", "doing"), ("已完成", "done")], data["status"] if data else "todo")
        recurring = form.check("长期计划", bool(plan))
        first = form.date("起始日期", QDate.fromString(plan["start_day"], "yyyy-MM-dd") if plan else self.day_picker.date())
        length = (date.fromisoformat(plan["end_day"]) - date.fromisoformat(plan["start_day"])).days + 1 if plan else 7
        days = form.number("连续执行天数", length, maximum=MAX_PLAN_DAYS)
        days.setMinimum(1)
        detail = label("名称、备注和单日估时应用到计划范围，完成状态按天记录。", "muted")
        form.form.addRow(detail)
        def show_plan_fields(checked):
            form.form.setRowVisible(first, checked)
            form.form.setRowVisible(days, checked)
            form.form.setRowVisible(detail, checked)
        recurring.toggled.connect(show_plan_fields)
        show_plan_fields(recurring.isChecked())
        def save():
            values = (title.text().strip(), notes.toPlainText(), estimate.value() * unit.currentData(), state.currentData())
            if not values[0]:
                raise ValueError("请输入任务名称")
            if recurring.isChecked():
                self.store.save_task_plan(first.date().toPython(), days.value(), *values, task_id=identity)
            elif identity:
                self.store.save_single_task(identity, *values)
            else:
                self.store.add_task(self.selected_day(), *values)
            self.refresh()
        form.validate_with(save)
        form.exec()

    def task_checked(self, item):
        if item.column() != 0:
            return
        identity = item.data(Qt.ItemDataRole.UserRole)
        self.ctrl.complete_task(identity, item.checkState() == Qt.CheckState.Checked)
        self.refresh_timer.start(100)

    def focus_task(self):
        identity = self.task_id()
        if identity:
            self.focus_task_day = self.selected_day()
            self.focus_selection_explicit = True
            self.selected_tasks = [identity]
            if self.ctrl.timer.active:
                self.ctrl.associate([identity])
            self.refresh()
            self.task_combo.setCurrentIndex(max(0, self.task_combo.findData(identity)))
        self.navigate(1)

    def move_task(self, offset):
        tasks, row = self.store.tasks(self.selected_day()), self.tasks_table.currentRow()
        if row < 0 or not 0 <= row + offset < len(tasks):
            return
        tasks[row], tasks[row + offset] = tasks[row + offset], tasks[row]
        for position, task in enumerate(tasks):
            self.store.update("tasks", task["id"], position=position)
        self.refresh()
        self.tasks_table.selectRow(row + offset)

    def carry_task(self):
        if self.task_id():
            self.store.carry(self.task_id())
            self.refresh()

    def delete_task(self):
        if self.task_id() and QMessageBox.question(self, "删除待办", "删除这项待办？已有学习记录会保留。") == QMessageBox.StandardButton.Yes:
            self.store.update("tasks", self.task_id(), deleted=1)
            self.refresh()

    def create_focus(self):
        layout = self.page("专注时段", "选择一件事，把这一段时间留给它。")
        columns = QHBoxLayout()
        box, inner = card()
        box.setMinimumWidth(365)
        self.phase_label = label("准备开始", "subheading")
        inner.addWidget(self.phase_label)
        self.ring = Ring()
        self.ring.setMaximumHeight(340)
        inner.addWidget(self.ring, 1)
        self.next_label = label("", "muted")
        inner.addWidget(self.next_label)
        buttons = QHBoxLayout()
        self.start_button = button("开始专注", lambda: self.guard(self.start_focus), True)
        self.pause_button = button("暂停", lambda: self.guard(self.toggle_pause))
        self.stop_button = button("结束", self.stop_focus)
        for item in (self.start_button, self.pause_button, self.stop_button):
            buttons.addWidget(item)
        inner.addLayout(buttons)
        rests = QHBoxLayout()
        self.skip_button = button("跳过休息", self.ctrl.skip_rest)
        self.extend_button = button("休息 +5 分钟", self.ctrl.extend_rest)
        rests.addWidget(self.skip_button)
        rests.addWidget(self.extend_button)
        inner.addLayout(rests)
        note_actions = QHBoxLayout()
        note_actions.addWidget(button("随手记", self.quick_note))
        note_actions.addWidget(button("稍后处理", lambda: self.capture_deferred()))
        self.deferred_button = button("查看待处理", lambda: self.show_deferred())
        note_actions.addWidget(self.deferred_button)
        inner.addLayout(note_actions)
        note_actions = QHBoxLayout()
        note_actions.addWidget(button("本次总结", lambda: self.show_session_summary(self.ctrl.session_id, True) if self.ctrl.session_id and not self.ctrl.timer.active else None))
        note_actions.addStretch()
        inner.addLayout(note_actions)
        columns.addWidget(box, 1, Qt.AlignmentFlag.AlignTop)
        right = QVBoxLayout()
        box, inner = card()
        inner.addWidget(label("本次计划", "subheading"))
        modes = QHBoxLayout()
        self.mode_buttons = [button("番茄计时", lambda: self.free_mode.setChecked(False)),
                             button("正计时", lambda: self.free_mode.setChecked(True))]
        for item in self.mode_buttons:
            item.setObjectName("mode")
            item.setCheckable(True)
            modes.addWidget(item)
        inner.addLayout(modes)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        self.task_combo = QComboBox()
        self.task_combo.currentIndexChanged.connect(lambda _: self.select_next_task())
        self.tasks_button = button("选择关联任务（可多选）", self.choose_tasks)
        grid.addWidget(self.tasks_button, 0, 0, 1, 3)
        grid.addWidget(label("当前记录任务", "muted"), 1, 0)
        grid.addWidget(self.task_combo, 1, 1, 1, 2)
        legacy = self.store.get("timer_defaults", asdict(Config()))
        defaults = Config(**self.store.get("pomodoro_defaults", legacy))
        countup = Config(**self.store.get("countup_defaults", legacy))
        self.focus_minutes = self.duration_spin(defaults.focus / 60)
        self.short_minutes = self.duration_spin(defaults.short / 60)
        self.long_minutes = self.duration_spin(defaults.long / 60)
        self.cycles = QSpinBox()
        self.cycles.setRange(1, 99)
        self.cycles.setValue(defaults.cycles)
        self.long_every = QSpinBox()
        self.long_every.setRange(1, 99)
        self.long_every.setValue(defaults.long_every)
        self.long_enabled = QCheckBox("开启长休息")
        self.long_enabled.setChecked(defaults.long_enabled)
        self.free_mode = QCheckBox("正计时", self)
        self.free_mode.setChecked(bool(legacy.get("free")))
        self.free_mode.hide()
        for col, (title, widget) in enumerate((("专注／分钟", self.focus_minutes), ("短休息／分钟", self.short_minutes), ("番茄数量", self.cycles))):
            grid.addWidget(label(title, "muted"), 2, col)
            grid.addWidget(widget, 3, col)
        grid.addWidget(self.long_enabled, 4, 0, 1, 2)
        grid.addWidget(label("长休息间隔／个", "muted"), 5, 0)
        grid.addWidget(self.long_every, 6, 0)
        grid.addWidget(label("长休息／分钟", "muted"), 5, 1, 1, 2)
        grid.addWidget(self.long_minutes, 6, 1, 1, 2)
        self.timing_widgets = [grid.itemAt(i).widget() for i in range(grid.count()) if grid.getItemPosition(i)[0] >= 2]
        inner.addLayout(grid)
        self.countup_settings = QWidget()
        countup_layout = QFormLayout(self.countup_settings)
        countup_layout.setContentsMargins(0, 0, 0, 0)
        self.rest_enabled = QCheckBox("定期提醒休息")
        self.rest_enabled.setChecked(countup.rest_reminder > 0)
        self.rest_minutes = self.duration_spin(max(1, countup.rest_reminder / 60))
        self.rest_minutes.setRange(1, 1440)
        self.check_minutes = self.duration_spin(countup.check_every / 60)
        self.check_minutes.setRange(1, 1440)
        countup_layout.addRow(self.rest_enabled)
        countup_layout.addRow("休息提醒间隔／分钟", self.rest_minutes)
        countup_layout.addRow("长时确认间隔／分钟", self.check_minutes)
        self.countup_warning = label("", "muted")
        self.countup_warning.setObjectName("countupPauseWarning")
        countup_layout.addRow(self.countup_warning)
        inner.addWidget(self.countup_settings)
        self.estimate_label = label("", "muted")
        inner.addWidget(self.estimate_label)
        inner.addWidget(button("预约自动开始", lambda: self.reminder_form(schedule=True)))
        right.addWidget(box)
        self.config_controls = [self.focus_minutes, self.short_minutes, self.long_minutes, self.cycles, self.long_every, self.long_enabled, self.free_mode,
                                self.rest_enabled, self.rest_minutes, self.check_minutes, *self.mode_buttons]
        for item in self.config_controls:
            if hasattr(item, "valueChanged"):
                item.valueChanged.connect(lambda *_: self.estimate_plan())
            else:
                item.toggled.connect(lambda *_: self.estimate_plan())
        box, inner = card()
        box.setProperty("colorRole", "second")
        self.record_card = box
        self.note_title = label("这一段的记录", "subheading")
        inner.addWidget(self.note_title)
        self.note_content = QPlainTextEdit()
        self.note_content.setPlaceholderText("这段时间做了什么？（可选）")
        self.note_reflection = QPlainTextEdit()
        self.note_reflection.setPlaceholderText("感想、问题或收获……（可选）")
        self.note_next = QPlainTextEdit()
        self.note_next.setPlaceholderText("下一步准备做什么？（可选）")
        for item in (self.note_content, self.note_reflection, self.note_next):
            item.setMaximumHeight(55)
            item.setEnabled(False)
            item.textChanged.connect(self.queue_note)
            inner.addWidget(item)
        inner.addWidget(label("输入自动保存，填写不影响计时。", "muted"))
        right.addWidget(box)
        columns.addLayout(right, 1)
        layout.addLayout(columns)
        layout.addStretch()
        self.estimate_plan()

    @staticmethod
    def duration_spin(value):
        widget = QDoubleSpinBox()
        widget.setRange(.1, 9999)
        widget.setDecimals(1)
        widget.setValue(value)
        return widget

    def config(self):
        return Config(self.focus_minutes.value() * 60, self.short_minutes.value() * 60, self.cycles.value(),
                      self.long_enabled.isChecked(), self.long_every.value(), self.long_minutes.value() * 60, self.free_mode.isChecked(),
                      self.rest_minutes.value() * 60 if self.rest_enabled.isChecked() else 0, self.check_minutes.value() * 60)

    def update_mode(self):
        free, active = self.free_mode.isChecked(), self.ctrl.timer.active
        for i, item in enumerate(self.mode_buttons):
            item.setChecked(i == int(free))
        for widget in self.timing_widgets:
            widget.setVisible(not active and not free)
        self.countup_settings.setVisible(not active and free)
        self.rest_minutes.setEnabled(not active and self.rest_enabled.isChecked())
        self.countup_warning.setText(f"注意：每累计 {self.check_minutes.value():g} 分钟的运行时间，长时确认会自动暂停计时。\n"
                                    "即使你仍在学习，也需要回来点击“继续学习”才会继续记录。开始前会再次提醒。")

    def estimate_plan(self):
        self.update_mode()
        config = self.config()
        end = self.ctrl.clock.now() + timedelta(seconds=config.total())
        self.estimate_label.setText("正计时从零累计，暂停不计入专注；结束时可以修正实际停止时间。" if config.free else
            f"预计总计 {minutes(config.total())}，现在开始约 {end:%H:%M} 结束。\n长休息替代短休息，最后一个番茄直接完成。")
        if not self.ctrl.timer.active:
            self.long_every.setEnabled(config.long_enabled and not config.free)
            self.long_minutes.setEnabled(config.long_enabled and not config.free)
        if not self.ctrl.timer.active:
            self.update_clock()

    def select_next_task(self):
        if self.ctrl.timer.active:
            self.ctrl.switch_task(self.task_combo.currentData())
            self.statusBar().showMessage("已切换当前记录任务；原计时继续，切换前的投入保留。", 10000)
        else:
            self.focus_selection_explicit = True

    def available_tasks(self, record=None, day=None):
        day = parse(record["start"]).astimezone().date().isoformat() if record else day or self.selected_day()
        tasks = self.store.tasks(day)
        extras = references(record) if record else self.store.task_references(self.selected_tasks)
        for ref in extras:
            if all(task["id"] != ref["id"] for task in tasks):
                task = self.store.one("tasks", ref["id"])
                if task:
                    tasks.append(task)
        return tasks

    def choose_tasks(self):
        form = Form("选择本次专注的任务", self)
        current = self.selected_tasks or ([self.task_combo.currentData()] if self.task_combo.currentData() else [])
        selected = form.task_list(self.available_tasks(day=self.focus_task_day), current, group_status=True)
        form.form.addRow(label("多选后总时间只计一次。可切换当前任务留下分界，也可结束后右键划分；未分配时显示“未细分”。", "muted"))
        def save():
            self.focus_selection_explicit = True
            self.selected_tasks = form.selected_tasks(selected)
            if self.ctrl.timer.active:
                self.ctrl.associate(self.selected_tasks)
            elif not self.selected_tasks:
                self.task_combo.blockSignals(True)
                self.task_combo.setCurrentIndex(0)
                self.task_combo.blockSignals(False)
            self.refresh_focus_tasks()
        form.validate_with(save)
        form.exec()

    def start_focus(self):
        self.flush_note()
        if self.free_mode.isChecked():
            warning = Form("正计时开始前提示", self)
            warning.setObjectName("countupStartWarning")
            warning.resize(540, 310)
            warning.form.addRow(label("长时确认会自动暂停计时", "subheading"))
            warning.form.addRow(label(self.countup_warning.text()))
            warning.form.addRow(label("如果暂时不看电脑屏幕，请记住这一规则；等待确认的时间不会自动计入专注。", "muted"))
            warning.buttons.button(warning.buttons.StandardButton.Ok).setText("我已了解，开始正计时")
            if not warning.exec():
                return
        chosen = self.selected_tasks or ([self.task_combo.currentData()] if self.task_combo.currentData() else [])
        self.ctrl.start(self.config(), self.task_combo.currentData(), task_ids=chosen)
        self.navigate(1)

    def toggle_pause(self):
        if self.ctrl.timer.active:
            if self.ctrl.timer.check_pending:
                self.show_countup_notice("countup_check")
                return
            self.ctrl.resume() if self.ctrl.timer.paused else self.ctrl.pause()

    def stop_focus(self):
        if self.ctrl.timer.active and self.ctrl.timer.kind == "free":
            self.end_countup_form()
            return
        if self.ctrl.timer.active and QMessageBox.question(self, "结束本次计划", "结束当前计划？已投入时间和记录会保存。") == QMessageBox.StandardButton.Yes:
            self.ctrl.stop()

    def show_countup_notice(self, kind):
        if not self.ctrl.timer.active or self.ctrl.timer.kind != "free":
            return
        check = kind == "countup_check"
        if not check and not self.store.get("notifications", True):
            return
        if self.countup_dialog:
            self.countup_dialog.close()
        dialog = QDialog(self, Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint)
        dialog.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setObjectName("countupConfirm" if check else "countupRest")
        dialog.setWindowTitle(APP_NAME + (" · 长时学习确认" if check else " · 休息提醒"))
        dialog.resize(460, 250)
        layout = QVBoxLayout(dialog)
        layout.addWidget(label("还在学习吗？记得进行适当休息！" if check else "学了一段时间，休息一下吧。", "subheading"))
        layout.addWidget(label(("计时已经暂停，等待确认的时间不计入专注。\n" if check else "计时仍在继续；选择去休息后才会暂停。\n")
                              + f"本次已计入 {minutes(self.ctrl.timer.elapsed)}。"))
        actions = QHBoxLayout()
        def continue_learning():
            if self.ctrl.timer.active and self.ctrl.timer.kind == "free" and self.ctrl.timer.paused:
                self.ctrl.resume()
            dialog.close()
        actions.addWidget(button("继续学习", continue_learning, True))
        if check:
            actions.addWidget(button("没有学习了，结束任务", self.end_countup_form))
        else:
            def take_rest():
                self.ctrl.pause()
                dialog.close()
                if self.store.deferred_items():
                    self.show_deferred(automatic=True)
            actions.addWidget(button("去休息", take_rest))
        layout.addLayout(actions)
        if check:
            layout.addWidget(label("若早已离开学习，可在结束时填写最后专注时间，扣除误计部分。关闭此窗口仍保持暂停。", "muted"))
        self.countup_dialog = dialog
        dialog.finished.connect(lambda _: setattr(self, "countup_dialog", None) if self.countup_dialog is dialog else None)
        dialog.show()

    def end_countup_form(self):
        if not self.ctrl.timer.active or self.ctrl.timer.kind != "free":
            return
        self.flush_note()
        was_paused = self.ctrl.timer.paused
        if not was_paused:
            self.ctrl.pause()
        if self.countup_dialog:
            self.countup_dialog.close()
        record = self.store.one("segments", self.ctrl.segment_id)
        fragments = self.ctrl.timer.fragments()
        start = parse(record["start"])
        limit = parse(fragments[-1]["end"]) if fragments else start
        form = Form("结束正计时 · 修正实际专注", self)
        form.setObjectName("countupEndForm")
        form.form.addRow(label(f"开始：{start.astimezone():%Y-%m-%d %H:%M:%S}\n最后计入：{limit.astimezone():%Y-%m-%d %H:%M:%S}"))
        end = form.date_time("最后专注到什么时候", limit, seconds=True)
        end.setObjectName("countupEnd")
        original_widget = end.dateTime().toPython()
        def selected_end():
            return limit if end.dateTime().toPython() == original_widget else end.dateTime().toPython().astimezone()
        total = label("")
        def calculate(*_):
            total.setText(f"实际计入：{minutes(effective_before(fragments, selected_end()))}；暂停自动扣除。")
        end.dateTimeChanged.connect(calculate)
        calculate()
        form.form.addRow(total)
        content = form.text("做了什么（可选）", record["content"], True)
        reflection = form.text("感想（可选）", record["reflection"], True)
        form.form.addRow(label("默认保留所有已计入时间；若中途已经没有专注，请把上面的时间改为实际停止时刻。原记录可在历史中查看或撤销调整。", "muted"))
        form.buttons.button(form.buttons.StandardButton.Ok).setText("修正并结束")
        form.validate_with(lambda: self.ctrl.stop_countup(selected_end(), content.toPlainText(), reflection.toPlainText()))
        accepted = form.exec()
        if not accepted and self.ctrl.timer.active:
            if self.ctrl.timer.check_pending:
                self.show_countup_notice("countup_check")
            elif not was_paused:
                self.ctrl.resume()

    def quick_note(self):
        if self.ctrl.timer.active and self.ctrl.timer.kind in ("focus", "free"):
            self.bind_note(self.ctrl.segment_id)

    def bind_note(self, identity):
        self.flush_note()
        record = self.store.one("segments", identity)
        if not record:
            return
        self.note_id = identity
        self.record_card.show()
        self.note_title.setText(self.record_title(record))
        for widget, key in ((self.note_content, "content"), (self.note_reflection, "reflection"), (self.note_next, "next_step")):
            widget.blockSignals(True)
            widget.setEnabled(True)
            widget.setPlainText(record[key])
            widget.blockSignals(False)

    def record_title(self, record):
        start = parse(record["start"]).astimezone()
        span = f"{start:%H:%M}–{parse(record['end']).astimezone():%H:%M}" if record["end"] else f"{start:%H:%M} 开始 · 进行中"
        sequence = f" · 第 {record['round']} 个番茄" if record["kind"] == "focus" else ""
        return f"{LABELS[record['kind']]}记录{sequence}｜{span}\n{task_title(record)}"

    def queue_note(self):
        if self.note_id:
            self.note_pending = (self.note_id, self.note_content.toPlainText(), self.note_reflection.toPlainText(), self.note_next.toPlainText())
            self.note_timer.start(400)

    def flush_note(self):
        self.note_timer.stop()
        if self.note_pending:
            pending, self.note_pending = self.note_pending, None
            self.ctrl.save_note(*pending)

    def phase_changed(self):
        timer = self.ctrl.timer
        active = timer.active
        for item in self.config_controls:
            item.setEnabled(not active)
        self.update_mode()
        self.start_button.setEnabled(not active)
        self.pause_button.setEnabled(active)
        self.pause_button.setText("继续" if timer.paused else "暂停")
        self.stop_button.setEnabled(active)
        resting = active and timer.kind in ("short", "long")
        if (resting and not self.was_resting) or (self.was_active and not active):
            if self.store.deferred_items() and not self.quitting:
                QTimer.singleShot(0, lambda: self.show_deferred(automatic=True))
        if self.was_active and not active:
            self.selected_tasks = []
            self.focus_selection_explicit = False
            self.focus_task_day = self.local_today().toString("yyyy-MM-dd") if self.pages.currentIndex() == 1 else None
            self.refresh_focus_tasks()
        self.was_active, self.was_resting = active, resting
        self.skip_button.setEnabled(resting)
        self.extend_button.setEnabled(resting)
        if active:
            title = LABELS[timer.kind] if timer.kind == "free" else f"{LABELS[timer.kind]} · 第 {timer.round}／{timer.config.cycles} 个"
            self.phase_label.setText(title + (" · 已暂停" if timer.paused else ""))
            if timer.kind in ("focus", "free"):
                if timer.kind == "free":
                    next_text = ("已暂停，等待长时学习确认" if timer.check_pending else
                                 (f"休息提醒 · 再运行 {minutes(max(0, timer.next_rest - timer.elapsed))}\n" if timer.config.rest_reminder else "")
                                 + f"长时确认会暂停 · 再运行 {minutes(max(0, timer.next_check - timer.elapsed))}")
                elif timer.round >= timer.config.cycles:
                    next_text = "这一段结束后完成本次计划"
                else:
                    is_long = timer.config.long_enabled and (timer.completed + 1) % timer.config.long_every == 0
                    next_text = f"下一个：{minutes(timer.config.long if is_long else timer.config.short)}{'长休息' if is_long else '短休息'}"
            else:
                next_text = f"下一个：第 {timer.round + 1} 个番茄"
            self.next_label.setText(next_text)
        else:
            self.phase_label.setText("本次计时已结束" if self.ctrl.session_id else "准备开始")
            self.next_label.setText("可以调整计划，开始下一次专注。")
            self.estimate_plan()
        self.update_clock()
        if (active and self.store.get("notifications", True)
                and getattr(self, "notified_segment", None) != self.ctrl.segment_id):
            self.show_notification(LABELS[timer.kind] + "开始", self.next_label.text() + ("。可以补充刚才的学习记录。" if resting else ""))
        self.notified_segment = self.ctrl.segment_id

    def show_notification(self, title, body):
        if self.notification_popup is None:
            self.notification_popup = DesktopNotice(self)
            self.notification_popup.opened.connect(self.open_notification)
        self.notification_popup.present(title, body)

    def open_notification(self):
        self.reveal()
        self.navigate(1)
        if not self.ctrl.timer.active:
            summary = next((dialog for dialog in reversed(self.dialogs) if dialog.windowTitle() == "本次专注总结"), None)
            if summary:
                summary.show()
                summary.raise_()

    def update_clock(self):
        timer = self.ctrl.timer
        if timer.active:
            seconds, free = (timer.elapsed if timer.kind == "free" else timer.remaining), timer.kind == "free"
            if free:
                interval = timer.config.rest_reminder or timer.config.check_every
                deadline = timer.next_rest if timer.config.rest_reminder else timer.next_check
                ratio = max(0, min(1, (timer.elapsed - (deadline - interval)) / interval))
            else:
                ratio = timer.elapsed / timer.duration
        else:
            free = self.free_mode.isChecked()
            seconds, ratio = (0 if free else self.focus_minutes.value() * 60), 0
        dark = self.theme_name()
        self.ring.update_time(seconds, ratio, free, dark)
        if self.mini:
            self.mini_ring.update_time(seconds, ratio, free, dark)
            self.mini_title.setText(self.phase_label.text())
            self.mini_pause.setText("继续" if timer.paused else "暂停")
            self.mini_pause.setEnabled(timer.active)
            self.mini_stop.setEnabled(timer.active)
        if self.tray:
            self.tray.setToolTip(f"{APP_NAME} · {self.phase_label.text()} · {int(seconds) // 60:02}:{int(seconds) % 60:02}")

    def tick(self):
        self.ctrl.tick()
        self.update_clock()

    def show_session_summary(self, identity, manual=False):
        self.flush_note()
        session = self.store.one("sessions", identity)
        if not session or not session["end"]:
            return
        records = self.store.rows("SELECT * FROM segments WHERE session_id=?", (identity,))
        focus = sum(r["seconds"] for r in records if r["kind"] in ("focus", "free"))
        rest = sum(r["seconds"] for r in records if r["kind"] in ("short", "long"))
        count = sum(r["kind"] == "focus" and r["status"] == "complete" for r in records)
        form = Form("本次专注总结", self)
        form.form.addRow(label(f"{parse(session['start']).astimezone():%H:%M}–{parse(session['end']).astimezone():%H:%M}\n完整番茄 {count} 个 · 专注 {minutes(focus)} · 休息 {minutes(rest)}"))
        activities = form.text("这段时间做了什么", session["activities"], True)
        activities.setObjectName("sessionActivities")
        summary = form.text("总结与感想", session["summary"], True)
        summary.setObjectName("sessionSummary")
        def quote_notes():
            activities.setPlainText("\n".join(f"{parse(r['start']).astimezone():%H:%M} · {task_title(r)}：{r['content']}" for r in records if r["content"]))
        form.form.addRow(button("引用各段学习内容", quote_notes))
        form.form.addRow(label("以上两项涵盖这次启动的整个周期，独立保存；分段记录仍保留在各自时段。", "muted"))
        pending = QTimer(form)
        pending.setSingleShot(True)
        dirty = set()
        def save():
            pending.stop()
            self.flush_note()
            if "activities" in dirty:
                self.store.update("sessions", identity, activities=activities.toPlainText())
            if "summary" in dirty:
                self.store.update("sessions", identity, summary=summary.toPlainText())
            dirty.clear()
            self.refresh_timer.start(100)
        pending.timeout.connect(save)
        self.summary_savers.append(save)
        for key, item in (("summary", summary), ("activities", activities)):
            item.textChanged.connect(lambda k=key: (dirty.add(k), pending.start(400)))
        form.finished.connect(lambda *_: save())
        task_ids = list(dict.fromkeys(t["id"] for r in [session, *records] for t in references(r)))
        feedback = label("", "muted")
        feedback.setObjectName("completionFeedback")
        task_box = QWidget()
        task_rows = QVBoxLayout(task_box)
        task_rows.setContentsMargins(0, 0, 0, 0)
        states = []
        for task_id in task_ids:
            task = self.store.one("tasks", task_id)
            if not task:
                continue
            row = QHBoxLayout()
            complete = QPushButton()
            undo = QPushButton("撤销")
            complete.setToolTip(task["title"])
            complete.clicked.connect(lambda checked=False, i=task_id: feedback.setText(self.ctrl.complete_task(i)))
            undo.clicked.connect(lambda checked=False, i=task_id: feedback.setText(self.ctrl.complete_task(i, False)))
            row.addWidget(complete, 1)
            row.addWidget(undo)
            task_rows.addLayout(row)
            states.append((task_id, complete, undo))
        def refresh_states():
            for i, complete, undo in states:
                task = self.store.one("tasks", i)
                done = task and task["status"] == "done"
                complete.setText(("✓ 已完成 · " if done else "标记完成 · ") + (task["title"][:25] if task else "任务不存在"))
                complete.setEnabled(bool(task) and not done)
                undo.setEnabled(bool(done))
        refresh_states()
        self.ctrl.changed.connect(refresh_states)
        if states:
            scroller = QScrollArea()
            scroller.setWidgetResizable(True)
            scroller.setWidget(task_box)
            scroller.setFixedHeight(min(150, len(states) * 45 + 15))
            form.form.addRow("任务完成情况", scroller)
            form.form.addRow(feedback)
        form.buttons.button(form.buttons.StandardButton.Ok).setText("保存并关闭")
        form.buttons.button(form.buttons.StandardButton.Cancel).hide()
        self.dialogs.append(form)
        if self.isVisible() or manual or (self.mini and self.mini.isVisible()):
            form.show()
        if self.store.get("notifications", True) and not manual:
            self.show_notification("本次计划结束", f"专注 {minutes(focus)}，可以写下本次收获。")

    def flush_summaries(self):
        for save in self.summary_savers:
            save()

    def make_timeline(self):
        tree = QTreeWidget()
        tree.setHeaderLabels(("时间", "阶段", "任务／记录", "时长与状态"))
        tree.setMinimumHeight(225)
        tree.setWordWrap(True)
        tree.setColumnWidth(0, 220)
        tree.setColumnWidth(1, 85)
        tree.setColumnWidth(2, 300)
        tree.itemDoubleClicked.connect(lambda item, _: self.edit_record(item))
        tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tree.customContextMenuRequested.connect(lambda point, t=tree: self.timeline_menu(t, point))
        return tree

    def timeline_menu(self, tree, point):
        item = tree.itemAt(point)
        if not item:
            return
        tree.setCurrentItem(item)
        identity = item.data(0, Qt.ItemDataRole.UserRole)
        record = self.store.one("segments", identity)
        menu = QMenu(tree)
        menu.addAction("编辑内容与感想", lambda: self.edit_record(identity))
        if record["content"] or record["reflection"]:
            menu.addAction("安排复习", lambda: self.review_form(identity))
        menu.addAction("增加／移除关联任务", lambda: self.association_form(identity))
        split = menu.addAction("按时间划分任务", lambda: self.split_form(identity))
        time = menu.addAction("修正时间与非专注部分", lambda: self.manual_form(record))
        undo = menu.addAction("撤销上次调整", lambda: self.guard(lambda: (self.store.undo_segment(identity), self.refresh())))
        split.setEnabled(bool(record["end"]) and record["kind"] in ("focus", "free"))
        time.setEnabled(bool(record["end"]))
        undo.setEnabled(bool(record["end"]) and bool(json.loads(record["revisions"])))
        menu.addAction("查看原始记录", lambda: self.original_form(identity))
        menu.exec(tree.viewport().mapToGlobal(point))

    def original_form(self, identity):
        record = self.store.one("segments", identity)
        form = Form("原始记录与调整历史", self)
        history = json.loads(record["revisions"])
        original = json.loads(record["original"]) if record["original"] else record
        text = form.text("原始计时", json.dumps(original, ensure_ascii=False, indent=2), True)
        text.setMaximumHeight(360)
        text.setReadOnly(True)
        form.form.addRow(label("\n".join(f"{parse(row['time']).astimezone():%m-%d %H:%M} · {row['reason']}" for row in history) or "尚未调整"))
        form.buttons.button(form.buttons.StandardButton.Ok).setText("关闭")
        form.buttons.button(form.buttons.StandardButton.Cancel).hide()
        form.exec()

    def association_form(self, identity):
        record = self.store.one("segments", identity)
        form = Form("调整这个时间段的关联任务", self)
        selected = form.task_list(self.available_tasks(record), [t["id"] for t in references(record)])
        form.form.addRow(label("仅调整归属，不增加计时。多任务可稍后按时间划分，未明确分配的部分单独显示。", "muted"))
        def save():
            ids = form.selected_tasks(selected)
            if identity == self.ctrl.segment_id and self.ctrl.timer.active:
                self.selected_tasks = ids
                self.ctrl.associate(ids)
            else:
                self.store.associate_segment(identity, ids)
            self.refresh()
        form.validate_with(save)
        form.exec()

    def split_form(self, identity):
        record = self.store.one("segments", identity)
        if not record["end"]:
            return
        form = Form("按时间划分任务（原计时只计一次）", self)
        form.resize(940, 520)
        start, finish = parse(record["start"]), parse(record["end"])
        form.form.addRow(label(f"原时段 {start.astimezone():%Y-%m-%d %H:%M:%S} — {finish.astimezone():%H:%M:%S}\n有效专注 {minutes(record['seconds'])}；暂停会自动扣除。请确认分界时间后保存。", "muted"))
        allocation_table = table(("开始", "结束／分界", "任务", "有效投入"))
        allocation_table.setObjectName("allocationTable")
        allocation_table.setStyleSheet("QTableWidget::item {padding:3px;}")
        allocation_table.verticalHeader().setMinimumSectionSize(44)
        allocation_table.verticalHeader().setDefaultSectionSize(48)
        header = allocation_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        allocation_table.setMinimumHeight(190)
        form.form.addRow(allocation_table)
        tasks = self.available_tasks(record)
        entries = [("未细分任务", None)] + [(t["title"], t["id"]) for t in tasks]
        boundaries = []
        def refresh_amounts(*_):
            cursor = start
            for row, (boundary, task) in enumerate(boundaries):
                edge = boundary.dateTime().toPython().astimezone()
                allocation_table.setItem(row, 0, QTableWidgetItem(f"{cursor.astimezone():%H:%M:%S}"))
                amount = max(0, effective_before(json.loads(record["intervals"]), edge) - effective_before(json.loads(record["intervals"]), cursor))
                allocation_table.setItem(row, 3, QTableWidgetItem(minutes(amount)))
                cursor = edge
        def add_row(edge, task_id):
            row = len(boundaries)
            allocation_table.setRowCount(row + 1)
            from PySide6.QtWidgets import QDateTimeEdit
            boundary = QDateTimeEdit(edge)
            boundary.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
            task = QComboBox()
            for title, value in entries:
                task.addItem(title, value)
            task.setCurrentIndex(max(0, task.findData(task_id)))
            task.setMinimumWidth(170)
            task.currentTextChanged.connect(task.setToolTip)
            task.setToolTip(task.currentText())
            allocation_table.setCellWidget(row, 1, boundary)
            allocation_table.setCellWidget(row, 2, task)
            allocation_table.setColumnWidth(1, max(230, boundary.sizeHint().width() + 18))
            def size_row():
                height = max(boundary.sizeHint().height(), task.sizeHint().height(), boundary.minimumSizeHint().height(), task.minimumSizeHint().height())
                for index in range(allocation_table.rowCount()):
                    if allocation_table.cellWidget(index, 1) is boundary:
                        allocation_table.setRowHeight(index, max(48, height + 12))
                        break
            size_row()
            QTimer.singleShot(0, size_row)
            boundaries.append((boundary, task))
            boundary.dateTimeChanged.connect(refresh_amounts)
        configured = assignments(record)
        if record["allocation_mode"] != "auto" and len(configured) > 1:
            for i, a in enumerate(configured):
                edge = parse(a["intervals"][-1]["end"]) if a["intervals"] else start
                add_row(finish if i == len(configured) - 1 else edge, a["task_id"])
        elif len(references(record)) >= 2:
            add_row(start + (finish - start) / 2, references(record)[0]["id"])
            add_row(finish, references(record)[1]["id"])
        else:
            add_row(finish, references(record)[0]["id"] if references(record) else None)
        boundaries[-1][0].setReadOnly(True)
        boundaries[-1][0].setToolTip("最后一行固定为原时段结束；修改原结束时间请使用历史中的“修正时间”。")
        refresh_amounts()
        def add_boundary():
            last_time, last_task = boundaries[-1]
            preceding = start if len(boundaries) == 1 else boundaries[-2][0].dateTime().toPython().astimezone()
            last_time.setReadOnly(False)
            last_time.setDateTime(preceding + (finish - preceding) / 2)
            add_row(finish, None)
            boundaries[-1][0].setReadOnly(True)
            refresh_amounts()
        def remove_boundary():
            if len(boundaries) <= 1:
                return
            row = allocation_table.currentRow()
            row = max(0, min(row, len(boundaries) - 2))
            boundaries.pop(row)
            allocation_table.removeRow(row)
            boundaries[-1][0].setDateTime(finish)
            boundaries[-1][0].setReadOnly(True)
            refresh_amounts()
        actions = QHBoxLayout()
        actions.addWidget(button("增加分界", add_boundary))
        actions.addWidget(button("删除选中分界", remove_boundary))
        form.form.addRow(actions)
        estimated = any(abs((parse(f["end"]) - parse(f["start"])).total_seconds() - f["seconds"]) > .1 for f in json.loads(record["intervals"]))
        estimate = form.check("这条补记没有休息位置，同意按区间比例估算任务投入", False) if estimated else None
        def save():
            ranges = [(finish if i == len(boundaries) - 1 else boundary.dateTime().toPython().astimezone(), task.currentData())
                      for i, (boundary, task) in enumerate(boundaries)]
            self.store.split_segment(identity, ranges, bool(estimate and estimate.isChecked()))
            self.refresh()
        form.validate_with(save)
        form.exec()

    def fill_timeline(self, tree, records, day=None):
        tree.clear()
        status = {"complete": "完成", "running": "进行中", "paused": "暂停", "stopped": "提前结束", "skipped": "跳过", "manual": "补记", "unconfirmed": "未确认"}
        for r in records:
            start = parse(r["start"]).astimezone()
            end = parse(r["end"]).astimezone() if r["end"] else None
            display = f"{start:%H:%M}–{end:%H:%M}" if end else f"{start:%H:%M}–进行中"
            if not day or (end and start.date() != end.date()):
                display = f"{start:%m-%d} " + display
            seconds = day_seconds(json.loads(r["intervals"])).get(day, 0) if day else r["seconds"]
            item = QTreeWidgetItem((display, LABELS[r["kind"]], task_title(r), f"{minutes(seconds)} · {status.get(r['status'], r['status'])}"))
            item.setData(0, Qt.ItemDataRole.UserRole, r["id"])
            if end:
                span_seconds = (end - start).total_seconds()
                item.setToolTip(3, f"起止跨度 {minutes(span_seconds)}；有效投入 {minutes(r['seconds'])}；未计入 {minutes(max(0, span_seconds-r['seconds']))}。")
            tree.addTopLevelItem(item)
            if r["kind"] in ("focus", "free") and (len(references(r)) > 1 or r["allocation_mode"] != "auto"):
                for allocation in assignments(r):
                    fragments = allocation["intervals"]
                    amount = day_seconds(fragments).get(day, 0) if day else allocation["seconds"]
                    span = f"{parse(fragments[0]['start']).astimezone():%H:%M:%S}–{parse(fragments[-1]['end']).astimezone():%H:%M:%S}" if fragments else "待计时"
                    child = QTreeWidgetItem((span, "任务划分", allocation["task_name"], minutes(amount)))
                    child.setData(0, Qt.ItemDataRole.UserRole, r["id"])
                    item.addChild(child)
            for title, key in (("内容", "content"), ("感想", "reflection"), ("下一步", "next_step")):
                if r[key]:
                    child = QTreeWidgetItem(("", title, r[key], ""))
                    child.setData(0, Qt.ItemDataRole.UserRole, r["id"])
                    child.setToolTip(2, r[key])
                    item.addChild(child)
            item.setExpanded(True)

    def edit_record(self, item):
        identity = item if isinstance(item, int) else item.data(0, Qt.ItemDataRole.UserRole)
        record = self.store.one("segments", identity)
        form = Form("编辑时间段记录", self)
        form.form.addRow(label(f"{parse(record['start']).astimezone():%Y-%m-%d %H:%M} · {LABELS[record['kind']]}"))
        content = form.text("做了什么", record["content"], True)
        reflection = form.text("感想／问题", record["reflection"], True)
        form.form.addRow(button("安排复习", lambda: self.review_form(identity, parent=form)))
        next_step = form.text("下一步", record["next_step"], True)
        selected = form.task_list(self.available_tasks(record), [t["id"] for t in references(record)])
        def save():
            self.ctrl.save_note(identity, content.toPlainText(), reflection.toPlainText(), next_step.toPlainText())
            ids = form.selected_tasks(selected)
            if ids != [t["id"] for t in references(record)]:
                if identity == self.ctrl.segment_id and self.ctrl.timer.active:
                    self.selected_tasks = ids
                    self.ctrl.associate(ids)
                else:
                    self.store.associate_segment(identity, ids)
            if identity == self.note_id:
                self.bind_note(identity)
            self.refresh()
        form.validate_with(save)
        form.exec()

    def manual_form(self, record=None, *, day=None):
        form = Form("修正时间（保留原始信息）" if record else "补记时间段", self)
        entry_day = day or self.day_picker.date().toPython()
        current = self.ctrl.clock.now().astimezone()
        initial_end = datetime.combine(entry_day, current.time().replace(second=0, microsecond=0))
        midnight = datetime.combine(entry_day, datetime.min.time())
        if entry_day < current.date():
            initial_end = max(initial_end, midnight + timedelta(hours=1))
        initial_start = max(midnight, initial_end - timedelta(hours=1))
        start = form.date_time("开始时间", parse(record["start"]) if record else initial_start, seconds=True)
        end = form.date_time("结束时间", parse(record["end"]) if record else initial_end, seconds=True)
        start.setObjectName("manualStart")
        end.setObjectName("manualEnd")
        original_start_widget, original_end_widget = start.dateTime().toPython(), end.dateTime().toPython()
        span = (parse(record["end"]) - parse(record["start"])).total_seconds() if record else 3600
        has_break = form.check("期间包含休息／离开", bool(record and span - record["seconds"] > .5))
        excluded = form.number("其中非专注／分钟", max(0, (span - record["seconds"]) / 60) if record else 0, decimal=True)
        excluded.setDecimals(2)
        only_record = form.check("只保存记录，不累计专注时长", bool(record and record["status"] == "unconfirmed"))
        calculated = label("", "muted")
        calculated.setObjectName("manualDuration")
        form.form.addRow(calculated)
        selected = form.task_list(self.available_tasks(record, day=entry_day.isoformat()),
                                  [t["id"] for t in references(record)] if record else [])
        content = form.text("做了什么", record["content"] if record else "", True)
        content.setObjectName("manualContent")
        reflection = form.text("感想／问题", record["reflection"] if record else "", True)
        alignment = {}
        def dates():
            first, last = start.dateTime().toPython().astimezone(), end.dateTime().toPython().astimezone()
            if record and start.dateTime().toPython() == original_start_widget:
                first = parse(record["start"])
            if record and end.dateTime().toPython() == original_end_widget:
                last = parse(record["end"])
            if alignment and start.dateTime().toPython() == alignment["widget"]:
                first = alignment["exact"]
            return first, last
        def update_duration(*_):
            first, last = dates()
            total = (last - first).total_seconds()
            actual = max(0, total - (excluded.value() * 60 if has_break.isChecked() else 0))
            excluded.setVisible(has_break.isChecked())
            form.form.labelForField(excluded).setVisible(has_break.isChecked())
            calculated.setText(f"时段共 {minutes(max(0, total))}；" + ("仅保存记录，不计时" if only_record.isChecked() else f"计入专注 {minutes(actual)}"))
        for widget in (start, end):
            widget.dateTimeChanged.connect(update_duration)
        has_break.toggled.connect(update_duration)
        only_record.toggled.connect(update_duration)
        excluded.valueChanged.connect(update_duration)
        update_duration()
        align_button = button("紧接冲突记录之后开始", lambda: None)
        align_button.setEnabled(False)
        def align():
            boundary = form.validation_exception.conflict_end
            start.setDateTime(boundary)
            alignment.update(exact=boundary, widget=start.dateTime().toPython())
            update_duration()
        align_button.clicked.disconnect()
        align_button.clicked.connect(align)
        form.validation_failed.connect(lambda error: align_button.setEnabled(hasattr(error, "conflict_end")))
        form.form.addRow(align_button)
        if record:
            form.form.addRow(label("只改文字会保留原有效时间片；修改时间或扣除量会重算并清除旧任务划分，原信息可右键查看或撤销。", "muted"))
        def save():
            first, last = dates()
            actual = None if only_record.isChecked() else (last - first).total_seconds() - (excluded.value() * 60 if has_break.isChecked() else 0)
            ids = form.selected_tasks(selected)
            unchanged = (record and first == parse(record["start"]) and last == parse(record["end"]) and
                         ((actual is None and record["status"] == "unconfirmed") or (actual is not None and abs(actual - record["seconds"]) < .5)))
            if unchanged:
                self.store.revise_segment(record["id"], "补充记录内容", content=content.toPlainText(), reflection=reflection.toPlainText())
                if ids != [t["id"] for t in references(record)]:
                    self.store.associate_segment(record["id"], ids)
            else:
                self.store.manual(first, last, actual, ids[0] if len(ids) == 1 else None, content.toPlainText(), reflection.toPlainText(),
                                  record["id"] if record else None, task_ids=ids)
            self.refresh()
        form.validate_with(save)
        form.exec()

    def create_history(self):
        layout = self.page("学习日志", "时间、内容和感想，一起留下。双击时间段可以补充记录。")
        actions = QHBoxLayout()
        self.history_date = calendar_popup(QDateEdit(self.local_today()))
        self.history_search = QLineEdit()
        self.history_search.setPlaceholderText("搜索全部历史：任务、内容、感想……")
        self.history_search.textChanged.connect(self.refresh_history)
        self.history_date.dateChanged.connect(lambda *_: self.change_history_day())
        actions.addWidget(self.history_date)
        actions.addWidget(button("前一天", lambda: self.change_history_day(self.history_date.date().addDays(-1))))
        actions.addWidget(button("回到今天", lambda: self.change_history_day(self.local_today())))
        actions.addWidget(button("后一天", lambda: self.change_history_day(self.history_date.date().addDays(1))))
        actions.addWidget(self.history_search, 1)
        layout.addLayout(actions)
        actions = QHBoxLayout()
        actions.addWidget(button("补记时间段", lambda: self.manual_form(day=self.history_date.date().toPython())))
        actions.addStretch()
        actions.addWidget(button("导出当天", lambda: self.export_day(self.history_date.date().toString("yyyy-MM-dd"))))
        actions.addWidget(button("导出日期范围", self.export_range))
        actions.addWidget(button("周期总结", self.browse_summaries))
        layout.addLayout(actions)
        self.history_tree = self.make_timeline()
        self.history_tree.setMinimumHeight(380)
        layout.addWidget(self.history_tree)
        self.history_summary = label("", "muted")
        layout.addWidget(self.history_summary)
        self.history_review = QPlainTextEdit()
        self.history_review.setReadOnly(True)
        self.history_review.setMaximumHeight(160)
        layout.addWidget(self.history_review)
        layout.addStretch()

    def change_history_day(self, day=None):
        self.flush_day()
        if day is not None and day != self.history_date.date():
            self.history_date.setDate(day)
            return
        if self.history_search.text():
            self.history_search.clear()
        else:
            self.refresh_history()

    def browse_summaries(self):
        day = self.history_date.date().toString("yyyy-MM-dd")
        sessions = [s for s in self.store.rows("SELECT * FROM sessions WHERE end IS NOT NULL ORDER BY start") if parse(s["start"]).astimezone().date().isoformat() == day]
        if not sessions:
            QMessageBox.information(self, "周期总结", "该日尚无已结束的专注计划。")
            return
        form = Form("选择专注计划", self)
        selected = form.choice("本次计划", [(f"{parse(s['start']).astimezone():%H:%M}–{parse(s['end']).astimezone():%H:%M} · {s['task_name'] or '未关联任务'}", s["id"]) for s in sessions])
        if form.exec():
            self.show_session_summary(selected.currentData(), True)

    def refresh_history(self, *_):
        if not hasattr(self, "history_tree"):
            return
        day = self.history_date.date().toString("yyyy-MM-dd")
        text = self.history_search.text().strip().casefold()
        records = self.store.rows("SELECT * FROM segments ORDER BY start,id") if text else self.store.segments(day)
        if text:
            records = [r for r in records if text in " ".join(r[k] or "" for k in ("task_name", "content", "reflection", "next_step")).casefold()]
        current = self.history_tree.currentItem()
        selected = (current.data(0, Qt.ItemDataRole.UserRole), current.text(1)) if current else None
        self.fill_timeline(self.history_tree, records, None if text else day)
        if selected:
            self.select_history_note(*selected)
        stats = self.store.stats(day)
        self.history_summary.setText(f"{day} · 专注 {minutes(stats['focus'])} · 完整番茄 {stats['completed']} 个")
        self.history_review.setPlainText(self.store.day(day)["reflection"])

    def select_history_note(self, identity, detail=None):
        for index in range(self.history_tree.topLevelItemCount()):
            item = self.history_tree.topLevelItem(index)
            if item.data(0, Qt.ItemDataRole.UserRole) == identity:
                target = next((item.child(i) for i in range(item.childCount())
                               if item.child(i).text(1) == detail), item)
                self.history_tree.setCurrentItem(target)
                return target
        return None

    def close_day(self):
        if self.ctrl.timer.active:
            QMessageBox.information(self, "仍在专注", "当前计划尚未结束，请先结束计划后再结束今天。")
            return
        self.flush_day()
        self.flush_note()
        day = self.selected_day()
        self.store.save_day(day, closed=1)
        folder = self.store.get("archive_folder")
        if folder:
            self.guard(lambda: self.archive_day(day, Path(folder)))
        self.refresh()
        self.statusBar().showMessage("当天总结已保存，之后仍可补记或继续学习。AI 点评为后续可选功能。", 15000)

    def archive_day(self, day, folder):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{day}.md"
        if path.exists():
            path = folder / f"{day}-{now():%H%M%S-%f}.md"
        path.write_text(self.store.markdown(day), encoding="utf-8")

    def export_day(self, day):
        self.flush_note()
        self.flush_day()
        path, _ = QFileDialog.getSaveFileName(self, "导出学习日志", f"{day}.md", "Markdown (*.md)")
        if path:
            self.guard(lambda: Path(path).write_text(self.store.markdown(day), encoding="utf-8"))

    def export_range(self):
        form = Form("导出日期范围", self)
        start = form.date_time("从", now() - timedelta(days=7))
        end = form.date_time("到", now())
        if form.exec():
            first, last = start.dateTime().toPython().date(), end.dateTime().toPython().date()
            if last < first or (last - first).days > 3660:
                QMessageBox.warning(self, "日期范围", "请选择有效范围，最长十年。")
                return
            folder = QFileDialog.getExistingDirectory(self, "选择导出目录")
            if folder:
                self.flush_day()
                self.flush_note()
                for offset in range((last - first).days + 1):
                    self.guard(lambda d=(first + timedelta(days=offset)).isoformat(): self.archive_day(d, Path(folder)))
                self.statusBar().showMessage("日期范围日志已导出；已有同名文件时生成新版本。", 10000)

    def review_form(self, segment_id, parent=None):
        if not self.store.one("segments", segment_id):
            self.statusBar().showMessage("原学习记录不存在", 10000)
            return False
        existing = self.store.review_reminder(segment_id)
        current = self.ctrl.clock.now().astimezone()
        previous = parse(existing["due"]).astimezone() if existing else None
        future = previous and previous > current
        form = Form("安排复习", parent or self)
        mode = form.choice("复习日期", [("明天", "tomorrow"), ("若干天后", "relative"), ("具体日期时间", "date")],
                           "date" if future else "tomorrow")
        days = form.number("几天后", 3, maximum=3650)
        days.setMinimum(1)
        due = form.date_time("日期与时间", previous if future else current + timedelta(days=1))
        def choose_date(*_):
            choice = mode.currentData()
            form.form.setRowVisible(days, choice == "relative")
            if choice != "date":
                due.blockSignals(True)
                due.setDate(self.local_today().addDays(days.value() if choice == "relative" else 1))
                due.blockSignals(False)
        mode.currentIndexChanged.connect(choose_date)
        days.valueChanged.connect(choose_date)
        due.dateChanged.connect(lambda _: mode.setCurrentIndex(mode.findData("date")))
        choose_date()
        form.validate_with(lambda: self.ctrl.schedule_review(segment_id, due.dateTime().toPython().astimezone()))
        if form.exec():
            self.refresh()
            self.update_notice_text()
            return True
        return False

    def open_review_note(self):
        notice = self.notice_reviews.currentData()
        record = self.store.one("segments", notice["segment_id"]) if notice else None
        if record:
            self.reveal()
            day = QDate(parse(record["start"]).astimezone().date())
            self.change_history_day(day)
            self.navigate(2)
            item = self.select_history_note(record["id"], "内容" if record["content"] else "感想")
            if item:
                self.history_tree.scrollToItem(item)
                self.history_tree.setFocus()

    def reminder_form(self, schedule=False, existing=None):
        form = Form("预约自动开始" if schedule else "事项提醒", self)
        title = form.text("标题", existing["title"] if existing else "自动开始专注" if schedule else "")
        due = form.date_time("日期与时间", parse(existing["due"]) if existing else None)
        note = form.text("备注", existing["note"] if existing else "", True)
        task = form.choice("关联待办", [("未关联任务", None)] + [(t["title"], t["id"]) for t in self.store.tasks(self.selected_day())],
                           existing["task_id"] if existing else self.task_combo.currentData() if schedule else None)
        repeat = form.choice("重复", [("单次", "once"), ("每天", "daily"), ("工作日", "weekdays"), ("每周指定星期", "weekly")], existing["repeat"] if existing else "once")
        checks = form.weekdays(json.loads(existing["weekdays"]) if existing else [])
        sounds = [("使用默认提醒音", "default"), ("静音", "silent")] + [(p.name, p.name) for p in self.store.audio_dir.iterdir() if p.is_file() and not p.name.startswith("builtin-")]
        sound = form.choice("音效", sounds, existing["sound"] if existing else "default")
        if schedule:
            form.form.addRow(label("使用当前专注参数；到点已有计划时跳过。\n应用需保持运行，收至托盘也有效。", "muted"))
            scheduled = Config(**{k: v for k, v in json.loads(existing["config"]).items() if not k.startswith("_")}) if existing else self.config()
            if scheduled.free:
                acknowledged = form.check(f"我已了解：预约正计时每 {scheduled.check_every / 60:g} 分钟会因长时确认自动暂停，需回到电脑确认。")
                form.buttons.button(form.buttons.StandardButton.Ok).setEnabled(False)
                acknowledged.toggled.connect(form.buttons.button(form.buttons.StandardButton.Ok).setEnabled)
        if form.exec():
            def save():
                config = json.loads(existing["config"]) if existing and schedule else asdict(self.config()) if schedule else {}
                if schedule and scheduled.free:
                    config["_pause_acknowledged"] = True
                if schedule and not existing:
                    config["_task_ids"] = list(self.selected_tasks)
                self.ctrl.add_reminder(title.text(), due.dateTime().toPython().astimezone(), note.toPlainText(), task.currentData(),
                    repeat.currentData(), [i for i, check in enumerate(checks) if check.isChecked()],
                    "schedule" if schedule else "reminder", config, sound.currentData(), existing["id"] if existing else None)
                self.refresh()
            self.guard(save)

    def manage_reminders(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("提醒与预约")
        dialog.resize(850, 570)
        layout = QVBoxLayout(dialog)
        items = table(("标题", "时间", "类型", "重复", "状态"))
        layout.addWidget(items)
        history = table(("最近提醒", "计划时间", "处理情况"))
        history.setMaximumHeight(170)
        layout.addWidget(history)
        def refresh():
            records = self.store.rows("SELECT * FROM reminders WHERE kind!='deleted' ORDER BY due")
            items.setRowCount(len(records))
            for row, r in enumerate(records):
                kind = {"schedule": "预约", "review": "复习"}.get(r["kind"], "提醒")
                for col, text in enumerate((r["title"], f"{parse(r['due']).astimezone():%Y-%m-%d %H:%M}", kind, r["repeat"], "启用" if r["enabled"] else "暂停／已触发")):
                    item = QTableWidgetItem(text)
                    item.setData(Qt.ItemDataRole.UserRole, r["id"])
                    items.setItem(row, col, item)
            occurrences = self.store.rows("SELECT * FROM occurrences ORDER BY fired DESC LIMIT 20")
            history.setRowCount(len(occurrences))
            statuses = {"pending": "待处理", "done": "已处理", "seen": "已查看", "snoozed": "稍后提醒", "skipped": "已跳过", "started": "已启动", "canceled": "已取消", "reviewed": "已复习", "rescheduled": "已另约"}
            for row, r in enumerate(occurrences):
                for col, text in enumerate((r["title"], f"{parse(r['planned']).astimezone():%m-%d %H:%M}", statuses.get(r["status"], r["status"]))):
                    history.setItem(row, col, QTableWidgetItem(text))
        def selected():
            row = items.currentRow()
            return self.store.one("reminders", items.item(row, 0).data(Qt.ItemDataRole.UserRole)) if row >= 0 else None
        def edit():
            r = selected()
            if r:
                if r["kind"] == "review":
                    self.review_form(r["segment_id"], parent=dialog)
                else:
                    self.reminder_form(r["kind"] == "schedule", r)
                refresh()
        def toggle():
            r = selected()
            if r:
                if not r["enabled"] and parse(r["due"]) <= self.ctrl.clock.now():
                    edit()
                    return
                self.store.update("reminders", r["id"], enabled=int(not r["enabled"]))
                refresh()
                self.refresh()
        def delete():
            r = selected()
            if r:
                self.store.update("reminders", r["id"], enabled=0, kind="deleted")
                for occurrence in self.store.rows("SELECT id FROM occurrences WHERE reminder_id=? AND status IN ('pending','snoozed')", (r["id"],)):
                    self.ctrl.acknowledge([occurrence["id"]], "canceled")
                refresh()
                self.refresh()
                self.update_notice_text()
        actions = QHBoxLayout()
        for text, fn in (("新增", lambda: (self.reminder_form(), refresh())), ("编辑", edit), ("启用／暂停", toggle), ("删除", delete)):
            actions.addWidget(button(text, fn))
        actions.addWidget(button("查看待复习", self.show_pending_reviews))
        layout.addLayout(actions)
        items.cellDoubleClicked.connect(lambda *_: edit())
        refresh()
        self.dialogs.append(dialog)
        dialog.show()

    def show_notices(self, records):
        known = {r["id"] for r in self.notice_records}
        self.notice_records.extend(r for r in records if r["id"] not in known)
        if not self.notice_dialog:
            dialog = QDialog(self, Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint)
            dialog.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.setWindowTitle(APP_NAME + " · 到时间了")
            dialog.resize(500, 380)
            layout = QVBoxLayout(dialog)
            layout.addWidget(label("到时间了", "heading"))
            self.notice_text = QPlainTextEdit()
            self.notice_text.setReadOnly(True)
            layout.addWidget(self.notice_text)
            actions = QHBoxLayout()
            self.notice_done = button("已处理", lambda: self.finish_notices("done"), True)
            actions.addWidget(self.notice_done)
            actions.addWidget(button("关闭", lambda: self.finish_notices("seen")))
            layout.addLayout(actions)
            self.notice_snooze = QWidget()
            snooze = QHBoxLayout(self.notice_snooze)
            snooze.setContentsMargins(0, 0, 0, 0)
            self.snooze_minutes = QSpinBox()
            self.snooze_minutes.setRange(1, 1440)
            self.snooze_minutes.setValue(10)
            snooze.addWidget(label("稍后／分钟"))
            snooze.addWidget(self.snooze_minutes)
            for value in (5, 10, 30):
                snooze.addWidget(button(str(value), lambda checked=False, v=value: self.snooze_minutes.setValue(v)))
            snooze.addWidget(button("稍后提醒", lambda: self.finish_notices("snoozed")))
            layout.addWidget(self.notice_snooze)
            self.notice_task = button("打开关联待办", self.open_notice_task)
            layout.addWidget(self.notice_task)
            self.notice_review_controls = QWidget()
            reviews = QVBoxLayout(self.notice_review_controls)
            reviews.setContentsMargins(0, 0, 0, 0)
            self.notice_reviews = QComboBox()
            reviews.addWidget(self.notice_reviews)
            review_actions = QHBoxLayout()
            review_actions.addWidget(button("打开原笔记", self.open_review_note))
            review_actions.addWidget(button("标为已复习", self.complete_review, True))
            review_actions.addWidget(button("另约时间", self.reschedule_review))
            reviews.addLayout(review_actions)
            layout.addWidget(self.notice_review_controls)
            dialog.finished.connect(self.notice_closed)
            self.notice_dialog = dialog
        self.update_notice_text()
        if self.notice_dialog:
            self.notice_dialog.show()

    def update_notice_text(self):
        if not self.notice_dialog:
            return
        current = self.notice_reviews.currentData()
        self.notice_records = [r for r in self.notice_records
                               if (self.store.one("occurrences", r["id"]) or {}).get("status") == "pending"]
        if not self.notice_records:
            self.notice_dialog.close()
            return
        ordinary = [r for r in self.notice_records if not r.get("segment_id")]
        self.notice_done.setVisible(bool(ordinary))
        self.notice_snooze.setVisible(bool(ordinary))
        self.notice_task.setVisible(any(r["task_id"] for r in ordinary))
        self.notice_reviews.clear()
        for r in self.notice_records:
            if r.get("segment_id"):
                self.notice_reviews.addItem(r["title"], r)
                if current and r["id"] == current["id"]:
                    self.notice_reviews.setCurrentIndex(self.notice_reviews.count() - 1)
        self.notice_review_controls.setVisible(bool(self.notice_reviews.count()))
        self.notice_text.setPlainText("\n\n".join(("错过的提醒 · " if r["missed"] else "") + f"{parse(r['planned']).astimezone():%m-%d %H:%M}\n{r['title']}\n{r['note']}" for r in self.notice_records))

    def complete_review(self):
        if notice := self.notice_reviews.currentData():
            self.ctrl.acknowledge([notice["id"]], "reviewed")
            self.update_notice_text()

    def reschedule_review(self):
        if notice := self.notice_reviews.currentData():
            self.review_form(notice["segment_id"], parent=self.notice_dialog)

    def finish_notices(self, status):
        if status == "seen":
            if self.notice_dialog:
                self.notice_dialog.close()
            return
        ordinary = [r["id"] for r in self.notice_records if not r.get("segment_id")]
        self.ctrl.acknowledge(ordinary, status, self.snooze_minutes.value())
        self.update_notice_text()

    def notice_closed(self, *_):
        ordinary = [r["id"] for r in self.notice_records if not r.get("segment_id")]
        if ordinary:
            self.ctrl.acknowledge(ordinary, "seen")
        self.notice_records = []
        self.notice_dialog = None

    def open_notice_task(self):
        task = next((self.store.one("tasks", r["task_id"]) for r in self.notice_records if r["task_id"]), None)
        self.reveal()
        self.navigate(0)
        if task:
            self.day_picker.setDate(QDate.fromString(task["day"], "yyyy-MM-dd"))
            for row in range(self.tasks_table.rowCount()):
                if self.tasks_table.item(row, 0).data(Qt.ItemDataRole.UserRole) == task["id"]:
                    self.tasks_table.selectRow(row)

    def show_pending_reviews(self):
        records = self.store.rows("""SELECT o.*, r.segment_id FROM occurrences o
            JOIN reminders r ON r.id=o.reminder_id WHERE o.status='pending' AND r.kind='review' ORDER BY o.planned""")
        if records:
            self.show_notices(records)
            if self.notice_dialog:
                self.notice_dialog.raise_()
        else:
            QMessageBox.information(self, "待复习", "暂无到期的复习笔记。")

    def create_settings(self):
        layout = self.page("设置", "让它适合你的专注习惯。")
        box, inner = card()
        inner.addWidget(label("外观与窗口", "subheading"))
        self.theme_combo = QComboBox()
        for key, colors in THEMES.items():
            self.theme_combo.addItem(colors["name"], key)
        self.theme_combo.setCurrentIndex(max(0, self.theme_combo.findData(self.theme_name())))
        self.theme_combo.currentIndexChanged.connect(lambda _: (self.store.set("theme", self.theme_combo.currentData()), self.apply_theme()))
        inner.addWidget(self.theme_combo)
        self.close_to_tray = QCheckBox("关闭主窗口时收至托盘，继续计时和提醒")
        self.close_to_tray.setChecked(self.store.get("close_to_tray", True))
        self.close_to_tray.toggled.connect(lambda value: self.store.set("close_to_tray", value))
        inner.addWidget(self.close_to_tray)
        notifications = QCheckBox("阶段切换和周期结束时显示桌面小弹窗")
        notifications.setChecked(self.store.get("notifications", True))
        notifications.toggled.connect(lambda value: self.store.set("notifications", value))
        inner.addWidget(notifications)
        inner.addWidget(label("应用退出或电脑睡眠时不保证准时提醒，重新打开后会提示错过事项。", "muted"))
        layout.addWidget(box)
        box, inner = card()
        box.setProperty("colorRole", "third")
        inner.addWidget(label("每日一言", "subheading"))
        quote_enabled = QCheckBox("联网获取句子（失败时使用本地句子）")
        quote_enabled.setChecked(self.store.get("quotes_enabled", True))
        quote_mode = QComboBox()
        quote_mode.addItem("每日一句", "daily")
        quote_mode.addItem("每次启动随机", "random")
        quote_mode.setCurrentIndex(max(0, quote_mode.findData(self.store.get("quote_mode", "daily"))))
        def quote_settings():
            self.store.set("quotes_enabled", quote_enabled.isChecked())
            self.store.set("quote_mode", quote_mode.currentData())
            if hasattr(self, "quotes"):
                self.quotes.refresh()
        quote_enabled.toggled.connect(quote_settings)
        quote_mode.currentIndexChanged.connect(quote_settings)
        inner.addWidget(quote_enabled)
        inner.addWidget(quote_mode)
        inner.addWidget(label("使用 UAPI 的中文句子；仅获取句子，不发送学习记录。每日模式会缓存。API Key 服务接入可在后续版本扩展。", "muted"))
        layout.addWidget(box)
        box, inner = card()
        inner.addWidget(label("音效", "subheading"))
        controls = QHBoxLayout()
        muted = QCheckBox("全部静音")
        muted.setChecked(self.store.get("muted", False))
        muted.toggled.connect(lambda value: self.store.set("muted", value))
        controls.addWidget(muted)
        volume = QSpinBox()
        volume.setRange(0, 100)
        volume.setSuffix(" %")
        volume.setValue(self.store.get("volume", 60))
        volume.valueChanged.connect(lambda value: self.store.set("volume", value))
        controls.addWidget(label("音量"))
        controls.addWidget(volume)
        controls.addStretch()
        inner.addLayout(controls)
        inner.addWidget(label("桌面小弹窗的提醒声音由这里控制。", "muted"))
        self.sound_combos = {}
        for event, title in EVENTS.items():
            row = QHBoxLayout()
            row.addWidget(label(title))
            combo = QComboBox()
            combo.setMinimumWidth(250)
            combo.addItem("默认 · " + PRESETS[DEFAULT_PRESETS[event]][0], "default")
            for preset, (name, _) in PRESETS.items():
                combo.addItem(name, "preset:" + preset)
            combo.addItem("静音", "silent")
            value = self.store.get("sound:" + event, "default")
            if combo.findData(value) < 0:
                combo.addItem("自定义 · " + value, value)
            combo.setCurrentIndex(max(0, combo.findData(value)))
            combo.currentIndexChanged.connect(lambda _, e=event, c=combo: self.store.set("sound:" + e, c.currentData()))
            self.sound_combos[event] = combo
            row.addWidget(combo, 1)
            row.addWidget(button("选择文件", lambda checked=False, e=event: self.import_sound(e)))
            row.addWidget(button("试听", lambda checked=False, e=event: self.audio.play(e)))
            inner.addLayout(row)
        def restore_sounds():
            muted.setChecked(False)
            volume.setValue(60)
            self.store.set("muted", False)
            self.store.set("volume", 60)
            for event, combo in self.sound_combos.items():
                combo.setCurrentIndex(combo.findData("default"))
                self.store.set("sound:" + event, "default")
            self.statusBar().showMessage("已恢复全部内置提示音，音量为 60%。可以点击各项“试听”检查声音。", 15000)
        restore = button("恢复内置音效", restore_sounds)
        restore.setObjectName("restoreBuiltinSounds")
        inner.addWidget(restore)
        layout.addWidget(box)
        box, inner = card()
        inner.addWidget(label("日志与备份", "subheading"))
        self.data_path = label(str(self.store.directory), "muted")
        inner.addWidget(self.data_path)
        actions = QHBoxLayout()
        actions.addWidget(button("导出完整备份", self.backup))
        actions.addWidget(button("恢复备份", self.restore))
        actions.addWidget(button("设置每日归档目录", self.choose_archive))
        actions.addWidget(button("关闭自动归档", lambda: self.store.set("archive_folder", None)))
        inner.addLayout(actions)
        inner.addWidget(label("启用后，点击“结束今天”保存 Markdown；同名日志存在时另存一个版本。", "muted"))
        layout.addWidget(box)
        box, inner = card()
        inner.addWidget(label("AI 与 DSH（可选，后续实现）", "subheading"))
        inner.addWidget(label("当前版本不向外部服务发送学习记录。API 点评和 deepseek-harness 接入将在本地功能稳定后单独实现。", "muted"))
        layout.addWidget(box)
        layout.addStretch()

    def import_sound(self, event):
        path, _ = QFileDialog.getOpenFileName(self, "选择提示音", "", "音频 (*.mp3 *.wav *.ogg)")
        if path:
            def save():
                name = self.audio.import_file(path)
                combo = self.sound_combos[event]
                if combo.findData(name) < 0:
                    combo.addItem("自定义 · " + Path(path).name, name)
                combo.setCurrentIndex(combo.findData(name))
            self.guard(save)

    def backup(self):
        path, _ = QFileDialog.getSaveFileName(self, "导出完整备份", f"PotatoTime-{now():%Y%m%d}.json", "JSON (*.json)")
        if path:
            self.flush_day()
            self.flush_note()
            self.flush_summaries()
            self.ctrl.save()
            self.guard(lambda: self.store.backup(Path(path)))

    def restore(self):
        if self.ctrl.timer.active:
            QMessageBox.information(self, "请先结束计划", "恢复备份前请结束当前专注计划。")
            return
        path, _ = QFileDialog.getOpenFileName(self, "恢复备份", "", "JSON (*.json)")
        if not path:
            return
        if QMessageBox.question(self, "恢复备份", "替换当前数据？恢复前会自动保存一份现有数据备份。恢复后请重新启动应用。") != QMessageBox.StandardButton.Yes:
            return
        def perform():
            self.flush_day()
            self.flush_note()
            self.flush_summaries()
            self.audio.close()
            QApplication.processEvents()
            self.store.restore(Path(path))
            # 避免退出过程中的旧状态覆盖恢复出来的数据。
            self.ctrl.timer.active = False
            self.ctrl.session_id = self.ctrl.segment_id = None
            self.note_pending = self.day_pending = None
            self.summary_savers.clear()
            self.tick_timer.stop()
            self.exit_app(save_state=False)
        self.guard(perform)

    def choose_archive(self):
        folder = QFileDialog.getExistingDirectory(self, "每日 Markdown 归档目录")
        if folder:
            self.store.set("archive_folder", folder)
            self.statusBar().showMessage("每日归档已启用：" + folder, 15000)

    def apply_theme(self):
        QApplication.instance().setProperty("potatoTheme", self.theme_name())
        QApplication.instance().setStyleSheet(theme(self.theme_name()))
        self.setStyleSheet(theme(self.theme_name()))
        if self.mini:
            self.mini.setStyleSheet(self.styleSheet())
        self.update_clock()

    def theme_name(self):
        return self.store.get("theme") or ("dark" if self.store.get("dark", False) else "light")

    def set_quote(self, item):
        text = item["content"]
        self.quote_label.setText(text[:140] + ("…" if len(text) > 140 else "") + "\n" + " · ".join(filter(None, (item.get("author"), item.get("source")))))
        self.quote_label.setToolTip(text)
        self.quote_button.setEnabled(self.store.get("quotes_enabled", True))

    def set_pinned(self, value):
        self.store.set("pinned", value)
        visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, value)
        if visible:
            self.show()
        # 改变顶层窗口标志不应让页面跳到刚才获得焦点的底部控件。
        self.pages.currentWidget().verticalScrollBar().setValue(0)

    def show_mini(self):
        if not self.mini:
            self.mini = QWidget(None, Qt.WindowType.Window)
            self.mini.setWindowTitle(APP_NAME + " · 迷你")
            self.mini.setWindowIcon(icon())
            self.mini.resize(290, 330)
            layout = QVBoxLayout(self.mini)
            self.mini_title = label("专注", "muted")
            layout.addWidget(self.mini_title)
            self.mini_ring = Ring(True)
            layout.addWidget(self.mini_ring, 1)
            controls = QHBoxLayout()
            self.mini_pause = button("暂停", self.toggle_pause)
            controls.addWidget(self.mini_pause)
            controls.addWidget(button("记录", self.quick_record_popup))
            self.mini_stop = button("结束本次", self.stop_focus)
            controls.addWidget(self.mini_stop)
            layout.addLayout(controls)
            layout.addWidget(button("稍后处理", lambda: self.capture_deferred(self.mini)))
            pin = QCheckBox("始终置顶")
            pin.setChecked(self.store.get("mini_pinned", True))
            def set_pin(value):
                self.store.set("mini_pinned", value)
                self.mini.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, value)
                self.mini.show()
            pin.toggled.connect(set_pin)
            layout.addWidget(pin)
            self.mini.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, pin.isChecked())
            geometry = self.store.get("mini_geometry")
            if geometry:
                self.mini.restoreGeometry(bytes.fromhex(geometry))
            self.mini.setStyleSheet(self.styleSheet())
        self.update_clock()
        self.mini.show()

    def capture_deferred(self, parent=None):
        text, confirmed = QInputDialog.getText(parent or self, "稍后处理", "先记下一行想法")
        if confirmed and text.strip():
            self.ctrl.defer_idea(text)
            self.refresh_deferred()
            self.statusBar().showMessage("已加入稍后处理", 5000)

    def show_deferred(self, *, automatic=False):
        if self.quitting or (automatic and not self.store.deferred_items()):
            return
        if not self.deferred_dialog:
            dialog = QDialog(self, Qt.WindowType.Window)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.setWindowTitle("稍后处理")
            dialog.resize(540, 340)
            layout = QVBoxLayout(dialog)
            self.deferred_list = QListWidget()
            self.deferred_list.setWordWrap(True)
            layout.addWidget(self.deferred_list)
            actions = QHBoxLayout()
            self.deferred_actions = [
                button("转为今天的待办", lambda: self.process_deferred("task")),
                button("设提醒", lambda: self.process_deferred("reminder")),
                button("标为已处理", lambda: self.process_deferred("done")),
            ]
            for action in self.deferred_actions:
                actions.addWidget(action)
            actions.addWidget(button("关闭", dialog.close))
            layout.addLayout(actions)
            def selected(current, _):
                for action in self.deferred_actions:
                    action.setEnabled(current is not None)
            self.deferred_list.currentItemChanged.connect(selected)
            dialog.finished.connect(lambda _: setattr(self, "deferred_dialog", None))
            self.deferred_dialog = dialog
        self.refresh_deferred()
        self.deferred_dialog.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, automatic)
        self.deferred_dialog.show()
        if not automatic:
            self.deferred_dialog.raise_()
            self.deferred_dialog.activateWindow()

    def refresh_deferred(self):
        pending = self.store.deferred_items()
        self.deferred_button.setText(f"待处理（{len(pending)}）" if pending else "查看待处理")
        if not self.deferred_dialog:
            return
        current = self.deferred_list.currentItem()
        previous = current.data(Qt.ItemDataRole.UserRole) if current else None
        self.deferred_list.clear()
        for idea in pending:
            item = QListWidgetItem(idea["text"])
            item.setData(Qt.ItemDataRole.UserRole, idea["id"])
            self.deferred_list.addItem(item)
            if idea["id"] == previous:
                self.deferred_list.setCurrentItem(item)
        if not self.deferred_list.currentItem():
            self.deferred_list.setCurrentRow(0)
        for action in self.deferred_actions:
            action.setEnabled(bool(pending))

    def process_deferred(self, action):
        selected = self.deferred_list.currentItem()
        if not selected:
            return
        identity = selected.data(Qt.ItemDataRole.UserRole)
        if action == "reminder":
            form = Form("为这条想法设提醒", self.deferred_dialog)
            title = selected.text()
            form.form.addRow(label(title, "muted"))
            due = form.date_time("日期与时间", self.ctrl.clock.now().astimezone() + timedelta(minutes=10))
            form.validate_with(lambda: self.ctrl.add_reminder(
                title, due.dateTime().toPython().astimezone(), deferred_id=identity))
            form.exec()
        else:
            day = self.local_today().toString("yyyy-MM-dd") if action == "task" else None
            self.guard(lambda: self.store.finish_deferred(identity, day))
        self.refresh()

    def quick_record_popup(self):
        if not self.ctrl.timer.active:
            if self.ctrl.session_id:
                self.show_session_summary(self.ctrl.session_id, True)
            return
        identity = self.ctrl.segment_id if self.ctrl.timer.kind in ("focus", "free") else self.ctrl.last_note
        if not identity:
            return
        self.flush_note()
        record = self.store.one("segments", identity)
        form = Form("记录当前专注" if self.ctrl.timer.kind in ("focus", "free") else "记录刚结束的专注", self.mini)
        form.form.addRow(label(self.record_title(record), "muted"))
        content = form.text("做了什么", record["content"], True)
        reflection = form.text("感想／问题", record["reflection"], True)
        next_step = form.text("下一步（可选）", record["next_step"], True)
        dirty = set()
        pending = QTimer(form)
        pending.setSingleShot(True)
        fields = {"content": content, "reflection": reflection, "next_step": next_step}
        def save():
            pending.stop()
            self.flush_note()
            current = self.store.one("segments", identity)
            if current and dirty:
                data = {key: fields[key].toPlainText() if key in dirty else current[key] for key in fields}
                self.ctrl.save_note(identity, data["content"], data["reflection"], data["next_step"])
                if self.note_id == identity:
                    self.bind_note(identity)
            dirty.clear()
        pending.timeout.connect(save)
        for key, widget in fields.items():
            widget.textChanged.connect(lambda k=key: (dirty.add(k), pending.start(400)))
        form.finished.connect(lambda *_: save())
        form.form.addRow(button("打开完整界面", lambda: (save(), self.reveal(), self.navigate(1), form.accept())))
        self.summary_savers.append(save)
        self.dialogs.append(form)
        form.show()

    def refresh(self):
        day = self.selected_day()
        data = self.store.day(day)
        if day != self.loaded_day:
            self.loaded_day = day
            for widget, key in ((self.day_note, "note"), (self.day_review, "reflection")):
                widget.blockSignals(True)
                widget.setPlainText(data[key])
                widget.blockSignals(False)
        stats, tasks = self.store.stats(day), self.store.tasks(day)
        self.stat_labels[0].setText(minutes(stats["focus"]))
        self.stat_labels[1].setText(str(stats["completed"]))
        self.stat_labels[2].setText(f"{sum(t['status'] == 'done' for t in tasks)}／{len(tasks)}")
        planned_hours, remainder = divmod(sum(t["estimate"] or 0 for t in tasks), 3600)
        total = f"{int(planned_hours)} 小时" if planned_hours else ""
        if remainder >= 3 or not total:
            total = " ".join(filter(None, (total, minutes(remainder))))
        self.task_estimate_total.setText(f"总预计用时 {total} · {sum(not t['estimate'] for t in tasks)} 项未估时")
        self.tasks_table.blockSignals(True)
        previous = self.task_id()
        self.tasks_table.setRowCount(len(tasks))
        self.tasks_table.ensurePolished()
        self.tasks_table.horizontalHeader().ensurePolished()
        row_height = max(32, self.tasks_table.fontMetrics().height() + 17, self.tasks_table.verticalHeader().minimumSectionSize())
        self.tasks_table.verticalHeader().setDefaultSectionSize(row_height)
        header_height = max(self.tasks_table.horizontalHeader().height(), self.tasks_table.horizontalHeader().sizeHint().height(), self.tasks_table.fontMetrics().height() + 24)
        displayed_rows = min(10, max(3, len(tasks)))
        row_pixels = sum(self.tasks_table.rowHeight(i) for i in range(min(10, len(tasks)))) + max(0, displayed_rows - len(tasks)) * row_height
        default_height = header_height + row_pixels + self.tasks_table.frameWidth() * 2 + 16
        self.tasks_table.setFixedHeight(self.store.get("task_table_height", default_height))
        state_names = {"todo": "", "doing": "（进行中）", "done": "", "carried": "（已带到明天）"}
        for row, t in enumerate(tasks):
            check = QTableWidgetItem("")
            check.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            check.setCheckState(Qt.CheckState.Checked if t["status"] == "done" else Qt.CheckState.Unchecked)
            check.setData(Qt.ItemDataRole.UserRole, t["id"])
            self.tasks_table.setItem(row, 0, check)
            name = t["title"] + state_names.get(t["status"], "")
            if self.store.task_plan(t):
                name += " · 长期计划"
            for col, text in enumerate((name, t["notes"],
                                       f"{minutes(t['estimate']) if t['estimate'] else '未设置'}／{self.task_time_text(stats, t['id'])}"), 1):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.tasks_table.setItem(row, col, item)
            if t["id"] == previous:
                self.tasks_table.selectRow(row)
        self.tasks_table.blockSignals(False)
        self.refresh_focus_tasks()
        if self.note_id:
            record = self.store.one("segments", self.note_id)
            if record:
                self.note_title.setText(self.record_title(record))
        self.fill_timeline(self.timeline, self.store.segments(day), day)
        upcoming = self.store.rows("SELECT * FROM reminders WHERE enabled=1 ORDER BY due LIMIT 3")
        self.upcoming.setText("即将到来：\n" + "\n".join(f"{parse(r['due']).astimezone():%m-%d %H:%M} · {r['title']}" for r in upcoming) if upcoming else "暂无已启用的提醒或预约")
        self.daily_summary.setText(("当天已结束 · " if data["closed"] else "持续更新 · ") +
            f"专注 {minutes(stats['focus'])} · 休息 {minutes(stats['rest'])} · 提前结束 {stats['partial']} 段\n" +
            "\n".join(f"{title}：{minutes(value)}" for title, value in stats["by_task"].items()))
        self.refresh_deferred()
        self.refresh_history()

    def refresh_focus_tasks(self):
        selected = self.ctrl.next_task if self.ctrl.timer.active else self.task_combo.currentData()
        if self.ctrl.timer.active:
            self.selected_tasks = list(self.ctrl.task_ids)
        elif self.focus_task_day and not self.focus_selection_explicit:
            selected = next((task["id"] for task in self.store.tasks(self.focus_task_day)
                             if task["status"] not in ("done", "carried")), None)
            self.selected_tasks = [selected] if selected else []
        elif self.selected_tasks:
            if len(self.selected_tasks) == 1:
                selected = self.selected_tasks[0]
            elif selected not in self.selected_tasks:
                selected = None
        tasks = self.available_tasks(day=self.focus_task_day)
        self.task_combo.blockSignals(True)
        self.task_combo.clear()
        self.task_combo.addItem("暂不细分任务" if len(self.selected_tasks) > 1 else "未关联任务", None)
        for t in tasks:
            if (t["status"] != "carried" or t["id"] in self.selected_tasks) and (not self.selected_tasks or t["id"] in self.selected_tasks):
                self.task_combo.addItem(t["title"], t["id"])
        if selected and self.ctrl.timer.active and self.task_combo.findData(selected) < 0:
            old = self.store.one("tasks", selected)
            if old:
                self.task_combo.addItem(old["title"] + "（其他日期）", selected)
        self.task_combo.setCurrentIndex(max(0, self.task_combo.findData(selected)))
        self.task_combo.blockSignals(False)
        picked = [self.store.one("tasks", identity) for identity in self.selected_tasks]
        names = "、".join(task["title"] for task in picked if task)
        self.tasks_button.setText("关联任务：" + (names if len(names) < 32 else names[:30] + "…") if names else "选择关联任务（可多选）")
        self.tasks_button.setToolTip(names)

    def reveal(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    @staticmethod
    def task_time_text(stats, identity):
        amount = stats["task_seconds"].get(identity, 0)
        if identity in stats["unresolved"]:
            return "未细分" if amount < .001 else minutes(amount) + "＋未细分"
        return minutes(amount)

    def closeEvent(self, event):
        self.flush_note()
        self.flush_day()
        self.flush_summaries()
        self.store.set("geometry", bytes(self.saveGeometry()).hex())
        if self.mini:
            self.store.set("mini_geometry", bytes(self.mini.saveGeometry()).hex())
        if not self.quitting and self.tray and self.store.get("close_to_tray", True):
            event.ignore()
            self.hide()
            if not self.store.get("tray_explained", False):
                self.show_notification("已收至托盘", "计时和提醒继续。通过托盘菜单可以退出。")
                self.store.set("tray_explained", True)
            return
        if not self.quitting:
            self.exit_app()
        event.accept()

    def exit_app(self, save_state=True):
        self.flush_note()
        self.flush_day()
        self.flush_summaries()
        self.tick_timer.stop()
        if save_state:
            if self.ctrl.timer.active:
                self.ctrl.pause()
            self.ctrl.save()
            self.store.set("geometry", bytes(self.saveGeometry()).hex())
            if self.mini:
                self.store.set("mini_geometry", bytes(self.mini.saveGeometry()).hex())
        self.quitting = True
        self.quotes.close()
        if self.countup_dialog:
            self.countup_dialog.close()
        if self.notification_popup:
            self.notification_popup.dismiss()
        self.audio.close()
        if self.tray:
            self.tray.hide()
        QApplication.instance().quit()
