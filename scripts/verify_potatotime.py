"""品牌、正计时、长时暂停、主题/划分布局和异步一言回归。"""

import argparse
from contextlib import ExitStack
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading

parser = argparse.ArgumentParser()
parser.add_argument("--native", action="store_true")
args = parser.parse_args()
if not args.native:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.stdout.reconfigure(encoding="utf-8")
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "src"))
sys.path.insert(0, str(root / "tests"))

from PySide6.QtCore import QDate, QEventLoop, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QDateTimeEdit, QPushButton, QTableWidget
from shiboken6 import delete
from tomatotime.app import load_fonts
from tomatotime.audio import Audio
from tomatotime.branding import APP_TITLE
from tomatotime.controller import Controller
from tomatotime.core import now, stamp
from tomatotime.quotes import QuoteClient
from tomatotime.storage import Store
from tomatotime.themes import THEMES
from tomatotime.window import MainWindow
from test_business import FakeClock

app = QApplication([])
app.setQuitOnLastWindowClosed(False)
load_fonts()
output = root / "artifacts" / "potatotime" / ("native" if args.native else "offscreen") / os.environ.get("QT_SCALE_FACTOR", "system")
output.mkdir(parents=True, exist_ok=True)


def modal(open_dialog, action):
    errors = []
    def run():
        dialog = QApplication.activeModalWidget()
        try:
            assert dialog
            action(dialog)
        except BaseException as error:
            errors.append(error)
            if dialog:
                dialog.reject()
    QTimer.singleShot(60, run)
    open_dialog()
    if errors:
        raise errors[0]


def wait_until(predicate):
    loop = QEventLoop()
    timer = QTimer()
    timer.timeout.connect(lambda: loop.quit() if predicate() else None)
    timer.start(10)
    QTimer.singleShot(3000, loop.quit)
    loop.exec()
    timer.stop()
    assert predicate(), "异步操作超时"


with tempfile.TemporaryDirectory() as directory, ExitStack() as cleanup:
    store = Store(Path(directory))
    cleanup.callback(store.close)
    store.set("muted", True)
    clock = FakeClock(now() - timedelta(days=1))
    ctrl = Controller(store, clock)
    audio = Audio(store)
    cleanup.callback(delete, audio)
    cleanup.callback(audio.close)
    window = MainWindow(ctrl, audio, no_tray=True, auto_tick=False)
    cleanup.callback(delete, window)
    window.show()
    window.navigate(1)
    app.processEvents()
    assert window.windowTitle() == APP_TITLE
    day = clock.now().date().isoformat()
    window.day_picker.setDate(QDate.fromString(day, "yyyy-MM-dd"))
    a = store.add_task(day, "背新单词：学习新的词汇并整理容易混淆的用法")
    b = store.add_task(day, "复习昨天的单词")
    window.selected_tasks = [a, b]
    window.refresh()
    window.task_combo.setCurrentIndex(window.task_combo.findData(a))
    window.free_mode.setChecked(True)
    app.processEvents()
    assert not window.cycles.isVisible() and not window.short_minutes.isVisible()
    assert window.countup_settings.isVisible()
    window.rest_minutes.setValue(1)
    window.check_minutes.setValue(2)
    assert "自动暂停" in window.countup_warning.text()
    modal(window.start_focus, lambda dialog: dialog.reject())
    assert not ctrl.timer.active, "未确认开始前提示不得启动"
    def start_warning(dialog):
        assert dialog.objectName() == "countupStartWarning"
        dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()
    modal(window.start_focus, start_warning)
    start = clock.now()
    for _ in range(3):
        clock.advance(20)
        ctrl.tick()
    assert window.countup_dialog.objectName() == "countupRest"
    assert not ctrl.timer.paused
    window.countup_dialog.close()
    for _ in range(3):
        clock.advance(20)
        ctrl.tick()
    assert ctrl.timer.paused and ctrl.timer.check_pending
    assert window.countup_dialog.isVisible() and not window.countup_dialog.isModal()
    if args.native:
        assert window.countup_dialog.grab().save(str(output / "countup-confirm.png"))
    clock.advance(400)
    ctrl.tick()
    assert ctrl.timer.elapsed == 120
    button = next(item for item in window.countup_dialog.findChildren(QPushButton) if item.text() == "继续学习")
    button.click()
    assert not ctrl.timer.paused and not ctrl.timer.check_pending
    window.task_combo.setCurrentIndex(window.task_combo.findData(b))
    clock.advance(20)
    ctrl.tick()
    clock.advance(10)
    ctrl.tick()
    def end(dialog):
        field = dialog.findChild(QDateTimeEdit, "countupEnd")
        field.setDateTime(start + timedelta(days=1))
        dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()
        assert dialog.isVisible() and dialog.error_label.isVisible()
        field.setDateTime(start + timedelta(seconds=100))
        dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()
        assert not dialog.isVisible(), dialog.error_label.text()
    modal(window.end_countup_form, end)
    assert not ctrl.timer.active
    assert abs(store.stats(day)["focus"] - 100) < .01
    assert abs(store.stats(day)["task_seconds"][a] - 100) < .01
    assert store.stats(day)["task_seconds"].get(b, 0) == 0
    for dialog in window.dialogs:
        dialog.close()

    first = clock.now().replace(hour=13, minute=28, second=29, microsecond=0)
    finish = first + timedelta(minutes=88)
    record = store.add("segments", kind="free", task_id=a, task_name="背新词", tasks=json.dumps(store.task_references([a, b]), ensure_ascii=False),
                       start=stamp(first), end=stamp(finish), seconds=4284, status="complete",
                       intervals=json.dumps([dict(start=stamp(first), end=stamp(finish), seconds=4284)]))
    for key in THEMES:
        window.theme_combo.setCurrentIndex(window.theme_combo.findData(key))
        window.navigate(1)
        app.processEvents()
        window.pages.currentWidget().verticalScrollBar().setValue(0)
        assert window.grab().save(str(output / f"focus-{key}.png"))
        def split(dialog):
            table = dialog.findChild(QTableWidget, "allocationTable")
            app.processEvents()
            for row in range(table.rowCount()):
                for col in (1, 2):
                    widget = table.cellWidget(row, col)
                    assert widget.height() >= widget.sizeHint().height(), (key, row, col, widget.height(), widget.sizeHint().height())
                    assert table.rowHeight(row) >= widget.sizeHint().height() + 4
            assert table.columnWidth(1) >= table.cellWidget(0, 1).sizeHint().width()
            assert dialog.grab().save(str(output / f"split-{key}.png"))
            dialog.reject()
        modal(lambda: window.split_form(record), split)

    # 一言使用本地 HTTP 测试服务，检查异步缓存与错误回退，不调用公共服务。
    requests = []
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            body = json.dumps(dict(item=dict(content="循序而渐进，熟读而精思。", author="朱熹", source="读书之法")), ensure_ascii=False).encode()
            self.send_response(200 if len(requests) == 1 else 503)
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *_):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    quote = QuoteClient(store, endpoint=f"http://127.0.0.1:{server.server_port}/quote")
    quote.refreshed.connect(window.set_quote)
    quote.refresh()
    wait_until(lambda: quote.reply is None)
    assert len(requests) == 1 and "朱熹" in window.quote_label.text()
    quote.refresh()
    assert len(requests) == 1, "每日缓存不应再次请求"
    quote.last_request = -10
    quote.refresh(True)
    wait_until(lambda: quote.reply is None)
    assert len(requests) == 2 and "朱熹" in window.quote_label.text(), "失败时保留已有句子"
    store.set("quotes_enabled", False)
    quote.refresh(True)
    assert len(requests) == 2
    quote.close()
    delete(quote)
    server.shutdown()
    server.server_close()
    window.quitting = True
    window.quotes.close()
    window.tick_timer.stop()
    window.close()
    audio.close()

print("PotatoTime OK: branding, mode separation, start warning, long pause, corrected end, themes, readable split, cached/failed quotes")
print("Platform:", "Windows native" if args.native else "offscreen", "scale:", os.environ.get("QT_SCALE_FACTOR", "system"))
