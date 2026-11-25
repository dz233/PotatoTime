"""正计时长时暂停、精确截断、恢复和每日一言格式。"""

from datetime import timedelta
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from tomatotime.controller import Controller
from tomatotime.core import Config, Timer, now, parse
from tomatotime.quotes import quote_item
from tomatotime.storage import Store
from test_business import FakeClock


class CountupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name))
        self.clock = FakeClock(now() - timedelta(days=1))
        self.ctrl = Controller(self.store, self.clock)
        self.day = self.clock.now().date().isoformat()
        self.a = self.store.add_task(self.day, "背单词")
        self.b = self.store.add_task(self.day, "复习")

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_regular_reminder_continues_and_long_confirmation_pauses(self):
        notices, sounds = [], []
        self.ctrl.countup_notice.connect(notices.append)
        self.ctrl.sound.connect(lambda event, _: sounds.append(event))
        self.ctrl.start(Config(free=True, rest_reminder=4, check_every=10), self.a)
        self.clock.advance(4)
        self.ctrl.tick()
        self.assertFalse(self.ctrl.timer.paused)
        self.clock.advance(6)
        self.ctrl.tick()
        self.assertTrue(self.ctrl.timer.paused and self.ctrl.timer.check_pending)
        self.assertEqual(notices, ["countup_rest", "countup_check"])
        self.assertEqual(sounds, ["break_start", "reminder"])
        self.clock.advance(1000)
        self.ctrl.tick()
        self.assertEqual(self.ctrl.timer.elapsed, 10)
        self.assertEqual(notices, ["countup_rest", "countup_check"])
        self.ctrl.resume()
        self.assertEqual(self.ctrl.timer.next_check, 20)
        self.assertFalse(self.ctrl.timer.check_pending)

    def test_confirmation_state_survives_restart_and_wait_time_is_excluded(self):
        self.ctrl.start(Config(free=True, check_every=5))
        self.clock.advance(5)
        self.ctrl.tick()
        self.clock.advance(500)
        recovered = Controller(self.store, self.clock)
        self.assertTrue(recovered.timer.check_pending and recovered.timer.paused)
        recovered.resume()
        self.clock.advance(2)
        recovered.tick()
        self.assertEqual(recovered.timer.elapsed, 7)
        self.assertEqual(sum(f["seconds"] for f in recovered.timer.fragments()), 7)

    def tracked(self):
        start = self.clock.now()
        self.ctrl.start(Config(free=True, rest_reminder=0, check_every=30), self.a, task_ids=[self.a, self.b])
        self.clock.advance(10)
        self.ctrl.switch_task(self.b)
        self.clock.advance(8)
        self.ctrl.pause()
        self.clock.advance(20)
        self.ctrl.resume()
        self.clock.advance(12)
        self.ctrl.tick()
        return start

    def test_end_trims_pause_and_task_allocations_and_is_undoable(self):
        start = self.tracked()
        self.ctrl.stop_countup(start + timedelta(seconds=42), "背词与复习", "中途走神")
        self.assertFalse(self.ctrl.timer.active)
        stats = self.store.stats(self.day)
        self.assertEqual(stats["focus"], 22)
        self.assertEqual(stats["task_seconds"], {self.a: 10, self.b: 12})
        self.assertEqual(stats["completed"], 0)
        segment = self.store.one("segments", self.ctrl.segment_id)
        self.assertEqual(segment["reflection"], "中途走神")
        self.assertTrue(segment["original"])
        self.store.undo_segment(self.ctrl.segment_id)
        self.assertEqual(self.store.stats(self.day)["focus"], 30)
        self.assertEqual(parse(self.store.one("sessions", self.ctrl.session_id)["end"]), start + timedelta(seconds=50))

    def test_end_inside_pause_does_not_count_pause(self):
        start = self.tracked()
        self.ctrl.stop_countup(start + timedelta(seconds=25))
        self.assertEqual(self.store.stats(self.day)["focus"], 18)
        self.assertEqual(self.store.stats(self.day)["task_seconds"], {self.a: 10, self.b: 8})

    def test_invalid_end_does_not_close_or_rewrite_the_record(self):
        start = self.tracked()
        before = self.store.one("segments", self.ctrl.segment_id)
        for end in (start - timedelta(seconds=1), start + timedelta(seconds=51)):
            with self.assertRaises(ValueError):
                self.ctrl.stop_countup(end)
        self.assertTrue(self.ctrl.timer.active)
        self.assertEqual(before, self.store.one("segments", self.ctrl.segment_id))

    def test_old_free_snapshot_and_separate_defaults_are_compatible(self):
        self.ctrl.start(Config(focus=12, cycles=3))
        self.ctrl.stop()
        self.ctrl.start(Config(free=True, rest_reminder=0, check_every=60))
        self.assertEqual(self.store.get("pomodoro_defaults")["cycles"], 3)
        self.assertEqual(self.store.get("countup_defaults")["check_every"], 60)
        state = self.ctrl.timer.snapshot()
        for key in ("rest_reminder", "check_every"):
            state["config"].pop(key)
        for key in ("next_rest", "next_check", "check_pending"):
            state.pop(key)
        timer = Timer(self.clock)
        timer.restore(state)
        self.assertTrue(timer.paused)
        self.assertEqual(timer.config.check_every, 7200)

    def test_trim_across_midnight_updates_each_day(self):
        self.clock.wall = self.clock.now().replace(hour=23, minute=59, second=50, microsecond=0)
        start = self.clock.now()
        self.ctrl.start(Config(free=True, check_every=30), self.a)
        self.clock.advance(30)
        self.ctrl.tick()
        self.ctrl.stop_countup(start + timedelta(seconds=5))
        self.assertEqual(self.store.stats(start.date().isoformat())["focus"], 5)
        self.assertEqual(self.store.stats(self.clock.now().date().isoformat())["focus"], 0)

    def test_countup_schedule_requires_pause_rule_acknowledgement(self):
        self.ctrl.startup = False
        self.ctrl.add_reminder("旧预约", self.clock.now() + timedelta(seconds=2), kind="schedule", config=dict(free=True))
        self.clock.advance(2)
        self.ctrl.tick()
        self.assertFalse(self.ctrl.timer.active)
        self.assertEqual(self.store.rows("SELECT status FROM occurrences")[0]["status"], "skipped")
        self.ctrl.add_reminder("确认后的预约", self.clock.now() + timedelta(seconds=2), kind="schedule",
                               config=dict(free=True, _pause_acknowledged=True, _task_ids=[self.a]))
        self.clock.advance(2)
        self.ctrl.tick()
        self.assertTrue(self.ctrl.timer.active and self.ctrl.timer.config.free)
        self.assertEqual(self.ctrl.task_ids, [self.a])


class QuoteTests(unittest.TestCase):
    def test_daily_wrapper_and_random_payload_normalize_to_same_shape(self):
        data = dict(content="不积跬步，无以至千里。", author="荀子", source="劝学")
        self.assertEqual(quote_item(data), quote_item(dict(mode="daily", item=data)))

    def test_bad_responses_rejected_and_content_length_bounded(self):
        for data in (None, [], {}, dict(item=[]), dict(content="")):
            with self.assertRaises(ValueError):
                quote_item(data)
        self.assertEqual(len(quote_item(dict(content="字" * 10000))["content"]), 2000)
