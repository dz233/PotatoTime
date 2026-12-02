import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QDate, QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDateEdit, QDateTimeEdit, QDialogButtonBox,
                               QInputDialog, QLineEdit, QListWidget, QPushButton, QSpinBox, QTableView)
from shiboken6 import delete

from test_business import FakeClock
from tomatotime.app import load_fonts
from tomatotime.audio import Audio
from tomatotime.controller import Controller
from tomatotime.core import Config, parse
from tomatotime.storage import Store
from tomatotime.window import MainWindow


def click(parent, text):
    next(button for button in parent.findChildren(QPushButton) if button.isVisible() and button.text() == text).click()


def save(form):
    form.buttons.button(QDialogButtonBox.StandardButton.Ok).click()


class ReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        load_fonts()

    def setUp(self):
        self.data = tempfile.TemporaryDirectory()
        self.clock = FakeClock(datetime(2026, 12, 2, 13).astimezone())
        self.open_window()

    def tearDown(self):
        self.close_window()
        self.data.cleanup()

    def open_window(self):
        self.store = Store(Path(self.data.name))
        self.store.set("muted", True)
        self.store.set("notifications", False)
        self.controller = Controller(self.store, self.clock)
        self.window = MainWindow(self.controller, Audio(self.store), no_tray=True, auto_tick=False)
        self.window.show()
        self.app.processEvents()

    def close_window(self):
        self.window.quitting = True
        self.window.close()
        self.window.audio.close()
        if self.window.mini:
            delete(self.window.mini)
        delete(self.window)
        self.store.close()

    def submit(self, open_form, action):
        errors = []

        def interact():
            form = self.app.activeModalWidget()
            try:
                self.assertIsNotNone(form)
                action(form)
                if form.isVisible():
                    self.fail("表单保存后仍打开")
            except BaseException as error:
                errors.append(error)
                if form and form.isVisible():
                    form.reject()

        QTimer.singleShot(0, interact)
        open_form()
        if errors:
            raise errors[0]

    def test_calendar_header_and_adjacent_month(self):
        self.window.navigate(2)
        edit = self.window.history_date
        edit.setDate(QDate(2026, 11, 30))
        QTest.mouseClick(edit, Qt.MouseButton.LeftButton, pos=QPoint(edit.width() - 10, edit.height() // 2))
        self.app.processEvents()
        calendar = edit.calendarWidget()
        self.assertTrue(calendar.isVisible())
        view = calendar.findChild(QTableView)
        model = view.model()
        sunday = model.index(0, 6)
        header = str(sunday.data())
        self.assertTrue(header.endswith("日"), header)
        self.assertGreater(view.visualRect(sunday).width(), view.fontMetrics().horizontalAdvance(header) + 4)
        self.assertGreater(view.visualRect(sunday).height(), view.fontMetrics().height())
        for month, outside_day in ((11, "26"), (12, "30")):
            calendar.setCurrentPage(2026, month)
            self.app.processEvents()
            outside, inside = model.index(1, 0), model.index(2, 0)
            self.assertEqual(str(outside.data()), outside_day)
            self.assertNotEqual(outside.data(Qt.ItemDataRole.ForegroundRole), inside.data(Qt.ItemDataRole.ForegroundRole))
        self.assertEqual(calendar.selectedDate(), QDate(2026, 11, 30))
        QTest.keyClick(view, Qt.Key.Key_Escape)

    def test_history_navigation_and_manual_record_use_history_date(self):
        old_task = self.store.add_task("2026-11-30", "旧待办")
        self.store.add_task("2026-12-02", "今天待办")
        self.store.save_day("2026-11-30", reflection="旧回顾")
        self.window.navigate(2)
        self.window.history_date.setDate(QDate(2026, 11, 30))

        def fill(form):
            start = form.findChild(QDateTimeEdit, "manualStart")
            end = form.findChild(QDateTimeEdit, "manualEnd")
            self.assertEqual(start.date(), QDate(2026, 11, 30))
            self.assertEqual(end.date(), QDate(2026, 11, 30))
            tasks = form.findChild(QListWidget)
            self.assertEqual(tasks.count(), 1)
            self.assertEqual(tasks.item(0).data(Qt.ItemDataRole.UserRole), old_task)
            tasks.item(0).setCheckState(Qt.CheckState.Checked)
            save(form)

        with patch("tomatotime.storage.now", self.clock.now):
            self.submit(lambda: click(self.window.pages.currentWidget(), "补记时间段"), fill)
        self.assertEqual(self.store.stats("2026-11-30")["task_seconds"], {old_task: 3600})
        self.assertEqual(self.store.stats("2026-12-02")["focus"], 0)
        self.assertEqual(self.window.history_review.toPlainText(), "旧回顾")
        self.window.history_search.setText("旧待办")
        self.assertEqual(self.window.history_tree.topLevelItemCount(), 1)
        click(self.window.pages.currentWidget(), "后一天")
        self.assertEqual(self.window.history_date.date(), QDate(2026, 12, 1))
        self.assertEqual(self.window.history_search.text(), "")
        self.assertEqual(self.window.history_tree.topLevelItemCount(), 0)
        self.assertEqual(self.window.history_review.toPlainText(), "")
        click(self.window.pages.currentWidget(), "前一天")
        self.assertEqual(self.window.history_tree.topLevelItemCount(), 1)
        click(self.window.pages.currentWidget(), "回到今天")
        self.assertEqual(self.window.history_date.date(), QDate(2026, 12, 2))

    def test_estimates_and_automatic_focus_respect_manual_selection(self):
        day = "2026-12-02"
        done = self.store.add_task(day, "已完成", estimate=25 * 60, status="done")
        first = self.store.add_task(day, "第一项", estimate=45 * 60)
        second = self.store.add_task(day, "第二项", estimate=50 * 60)
        unestimated = self.store.add_task(day, "无估时")
        self.window.refresh()
        self.assertIn("2 小时 · 1 项未估时", self.window.task_estimate_total.text())
        self.window.day_picker.setDate(QDate(2026, 12, 1))
        self.assertNotIn("2 小时", self.window.task_estimate_total.text())
        self.window.nav_buttons[1].click()
        self.assertEqual(self.window.selected_tasks, [first])

        def clear(form):
            items = form.findChild(QListWidget)
            visible = [items.item(i) for i in range(items.count())]
            self.assertEqual([item.data(Qt.ItemDataRole.UserRole) for item in visible],
                             [None, first, second, unestimated, None, done])
            self.assertTrue(visible[1].font().bold())
            self.assertEqual(visible[1].checkState(), Qt.CheckState.Checked)
            visible[1].setCheckState(Qt.CheckState.Unchecked)
            save(form)

        self.submit(self.window.tasks_button.click, clear)
        self.window.nav_buttons[0].click()
        self.window.nav_buttons[1].click()
        self.assertEqual(self.window.selected_tasks, [])
        self.window.nav_buttons[0].click()
        self.window.day_picker.setDate(QDate(2026, 12, 2))
        self.window.tasks_table.selectRow(2)
        click(self.window.pages.currentWidget(), "开始专注")
        self.assertEqual(self.window.selected_tasks, [second])
        self.window.start_button.click()
        self.assertEqual(self.controller.task_ids, [second])
        for identity in (first, second, unestimated):
            self.store.complete_task(identity)
        self.window.refresh()
        self.assertIn("2 小时", self.window.task_estimate_total.text())
        self.assertEqual(self.controller.task_ids, [second])
        self.controller.stop()
        self.assertEqual(self.window.selected_tasks, [])
        self.window.nav_buttons[0].click()
        self.window.nav_buttons[1].click()
        self.assertEqual(self.window.selected_tasks, [])

    def test_long_plan_survives_edit_restore_and_restart(self):
        def add(form):
            form.findChild(QLineEdit).setText("背单词")
            form.findChild(QCheckBox).setChecked(True)
            form.findChild(QDateEdit).setDate(QDate(2026, 12, 1))
            form.findChild(QSpinBox).setValue(7)
            save(form)

        self.submit(lambda: click(self.window.pages.currentWidget(), "添加"), add)
        days = [f"2026-12-{day:02}" for day in range(1, 8)]
        instances = [self.store.tasks(day)[0] for day in days]
        self.assertTrue(all(item["title"] == "背单词" for item in instances))
        self.assertEqual(len({item["plan_id"] for item in instances}), 1)
        self.store.complete_task(instances[0]["id"])
        self.store.complete_task(instances[1]["id"])
        self.store.update("tasks", instances[2]["id"], deleted=1)
        for length in (4, 7, 7):
            self.store.save_task_plan(date(2026, 12, 1), length, "背单词", "复习", 900, "done", instances[1]["id"])
        backup = Path(self.data.name) / "v3.json"
        self.store.backup(backup)
        self.store.restore(backup)
        self.close_window()
        self.clock.advance(86400)
        self.open_window()
        by_day = [self.store.tasks(day) for day in days]
        self.assertEqual([len(items) for items in by_day], [1, 1, 0, 1, 1, 1, 1])
        self.assertEqual([items[0]["id"] for items in by_day if items],
                         [item["id"] for i, item in enumerate(instances) if i != 2])
        self.assertEqual([items[0]["status"] for items in by_day if items], ["done", "done", "todo", "todo", "todo", "todo"])
        self.assertEqual(by_day[-1][0]["estimate"], 900)
        self.assertEqual(self.store.tasks("2026-12-08"), [])

    def test_restore_v2_keeps_tasks_and_reminders(self):
        day = "2026-12-02"
        task = self.store.add_task(day, "旧版待办")
        reminder = self.controller.add_reminder("旧版提醒", self.clock.now() + timedelta(hours=1))
        path = Path(self.data.name) / "v2.json"
        self.store.backup(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["version"] = 2
        del data["tables"]["task_plans"], data["tables"]["deferred_items"]
        data["tables"]["tasks"][0].pop("plan_id")
        data["tables"]["reminders"][0].pop("segment_id")
        path.write_text(json.dumps(data), encoding="utf-8")
        self.store.restore(path)
        self.assertIsNone(self.store.one("tasks", task)["plan_id"])
        self.assertIsNone(self.store.one("reminders", reminder)["segment_id"])

    def test_review_reminder_locates_note_and_can_reschedule_then_complete(self):
        finish = self.clock.now() - timedelta(days=2)
        with patch("tomatotime.storage.now", self.clock.now):
            note = self.store.manual(finish - timedelta(minutes=30), finish, 1800, None, "旧笔记", "")

        def tomorrow(form):
            self.assertEqual(form.findChild(QDateTimeEdit).date(), QDate(2026, 12, 3))
            save(form)

        self.submit(lambda: self.window.review_form(note), tomorrow)
        self.close_window()
        self.clock.advance(86401)
        self.open_window()
        self.controller.poll_reminders()
        popup = self.window.notice_dialog
        self.assertIsNotNone(popup)
        click(popup, "打开原笔记")
        self.assertEqual(self.window.history_date.date(), QDate(2026, 11, 30))
        self.assertEqual(self.window.history_tree.currentItem().text(2), "旧笔记")

        def relative(form):
            mode = form.findChild(QComboBox)
            mode.setCurrentIndex(mode.findData("relative"))
            form.findChild(QSpinBox).setValue(2)
            self.assertEqual(form.findChild(QDateTimeEdit).date(), QDate(2026, 12, 5))
            save(form)

        self.submit(lambda: click(popup, "另约时间"), relative)
        self.assertEqual(self.store.one("occurrences", 1)["status"], "rescheduled")
        reminder = self.store.review_reminder(note)
        self.clock.advance((parse(reminder["due"]) - self.clock.now()).total_seconds() + 1)
        self.controller.poll_reminders()
        click(self.window.notice_dialog, "标为已复习")
        self.assertEqual(self.store.one("occurrences", 2)["status"], "reviewed")
        self.assertIsNone(self.window.notice_dialog)

    def test_deferred_ideas_keep_time_and_allow_three_actions_after_restart(self):
        self.window.navigate(1)
        self.controller.start(Config(focus=60, short=60, cycles=2))
        self.window.show_mini()

        def type_idea(text):
            def enter(form):
                self.assertIsInstance(form, QInputDialog)
                self.clock.advance(5)
                self.controller.tick()
                form.setTextValue(text)
                form.accept()
            return enter

        self.submit(lambda: click(self.window.mini, "稍后处理"), type_idea("转成任务"))
        self.submit(lambda: click(self.window.pages.currentWidget(), "稍后处理"), type_idea("设个提醒"))
        self.controller.defer_idea("直接处理")
        self.assertEqual(self.controller.timer.elapsed, 10)
        self.assertFalse(self.controller.timer.paused)
        for _ in range(2):
            self.clock.advance(25)
            self.controller.tick()
        self.app.processEvents()
        self.assertEqual(self.controller.timer.kind, "short")
        self.assertTrue(self.window.deferred_dialog.isVisible())
        self.close_window()
        self.open_window()
        self.window.show_deferred()
        dialog = self.window.deferred_dialog
        self.assertEqual(self.window.deferred_list.count(), 3)
        click(dialog, "转为今天的待办")
        self.submit(lambda: click(dialog, "设提醒"), save)
        click(dialog, "标为已处理")
        self.assertFalse(self.store.deferred_items())
        self.assertEqual(self.store.tasks("2026-12-02")[0]["title"], "转成任务")
        self.assertEqual(self.store.one("reminders", 1)["title"], "设个提醒")
        with self.assertRaises(ValueError):
            self.store.finish_deferred(1, "2026-12-02")


if __name__ == "__main__":
    unittest.main()
