"""将纯 Python 规则与数据库连接起来，通过 Qt 信号通知界面。"""

from __future__ import annotations

from dataclasses import asdict
from datetime import timedelta
import json

from PySide6.QtCore import QObject, Signal

from .core import Clock, Config, Timer, next_due, parse, stamp
from .storage import Store
from .allocation import references


class Controller(QObject):
    changed = Signal()
    phase_changed = Signal()
    note_ready = Signal(int)
    session_finished = Signal(int)
    notices = Signal(list)
    message = Signal(str)
    sound = Signal(str, str)
    countup_notice = Signal(str)

    def __init__(self, store: Store, clock: Clock | None = None):
        super().__init__()
        self.store, self.clock = store, clock or Clock()
        self.timer = Timer(self.clock)
        self.session_id = self.segment_id = self.next_task = self.last_note = None
        self.task_ids = []
        self.last_saved = self.clock.monotonic()
        self.presented: set[int] = set()
        self.startup = True
        self.recovery = False
        state = store.get("active_state")
        if state and state["timer"]["active"]:
            if store.one("sessions", state["session"]) and store.one("segments", state["segment"]):
                self.timer.restore(state["timer"])
                self.session_id, self.segment_id = state["session"], state["segment"]
                self.next_task, self.last_note = state.get("next_task"), state.get("last_note")
                self.task_ids = state.get("task_ids", [self.next_task] if self.next_task else [])
                self.recovery = True

    def start(self, config: Config, task_id: int | None = None, automatic=False, task_ids=None):
        if self.timer.active:
            raise ValueError("已有计划正在进行，请先结束")
        config.validate()
        task = self.store.one("tasks", task_id) if task_id else None
        self.task_ids = list(dict.fromkeys(task_ids if task_ids is not None else [task_id] if task_id else []))
        tasks = self.store.task_references(self.task_ids)
        self.next_task = task_id if task_id in self.task_ids else self.task_ids[0] if len(self.task_ids) == 1 else None
        self.timer.start(config)
        self.session_id = self.store.add("sessions", task_id=self.next_task, task_name=task["title"] if task else "",
                                         start=stamp(self.clock.now()), status="running", config=json.dumps(asdict(config)), tasks=json.dumps(tasks, ensure_ascii=False))
        self.store.set("timer_defaults", asdict(config))
        self.store.set("countup_defaults" if config.free else "pomodoro_defaults", asdict(config))
        self.new_segment()
        self.save()
        self.changed.emit()
        self.phase_changed.emit()
        if automatic:
            self.sound.emit("auto_start", "default")

    def new_segment(self):
        tasks = self.store.task_references(self.task_ids)
        task = self.store.one("tasks", self.next_task) if self.next_task else None
        self.segment_id = self.store.add("segments", session_id=self.session_id, task_id=self.next_task,
                                         task_name="、".join(t["name"] for t in tasks), tasks=json.dumps(tasks, ensure_ascii=False), round=self.timer.round,
                                         kind=self.timer.kind, start=stamp(self.clock.now()), status="running",
                                         allocation_mode="tracked" if self.next_task and len(tasks) > 1 else "auto",
                                         allocations=json.dumps([{"task_id": self.next_task, "task_name": task["title"], "from": 0, "to": None}] if self.next_task and len(tasks) > 1 else []))
        if self.timer.kind in ("focus", "free"):
            self.store.save_day(self.clock.now().date().isoformat(), closed=0)
            if task and task["status"] == "todo":
                self.store.update("tasks", task["id"], status="doing")

    def save(self):
        if self.segment_id and self.timer.active:
            self.store.update("segments", self.segment_id, seconds=self.timer.elapsed,
                              intervals=json.dumps(self.timer.fragments()), status="paused" if self.timer.paused else "running")
        self.store.set("active_state", {"timer": self.timer.snapshot(), "session": self.session_id,
                                        "segment": self.segment_id, "next_task": self.next_task, "last_note": self.last_note, "task_ids": self.task_ids})
        self.last_saved = self.clock.monotonic()

    def finish_segment(self, status="complete"):
        fragments = self.timer.fragments()
        end = fragments[-1]["end"] if fragments else stamp(self.clock.now())
        self.store.update("segments", self.segment_id, seconds=self.timer.elapsed, intervals=json.dumps(fragments), end=end, status=status)
        record = self.store.one("segments", self.segment_id)
        allocations = json.loads(record["allocations"])
        if allocations and allocations[-1]["to"] is None:
            allocations[-1]["to"] = self.timer.elapsed
            self.store.update("segments", self.segment_id, allocations=json.dumps(allocations, ensure_ascii=False))
        if self.timer.kind in ("focus", "free"):
            self.last_note = self.segment_id
            self.note_ready.emit(self.segment_id)

    def switch_task(self, task_id, force=False):
        if self.timer.active:
            self.tick()
        if task_id:
            self.store.task_references([task_id])
            if task_id not in self.task_ids:
                self.task_ids.append(task_id)
        if self.timer.active and self.timer.kind in ("focus", "free") and (force or task_id != self.next_task):
            record = self.store.one("segments", self.segment_id)
            tasks = references(record)
            if task_id and all(task["id"] != task_id for task in tasks):
                tasks.extend(self.store.task_references([task_id]))
                self.store.update("segments", self.segment_id, tasks=json.dumps(tasks, ensure_ascii=False), task_name="、".join(t["name"] for t in tasks))
            allocations = json.loads(record["allocations"])
            if record["allocation_mode"] == "auto":
                old = references(record)
                allocations = [{"task_id": old[0]["id"] if len(old) == 1 else None,
                                "task_name": old[0]["name"] if len(old) == 1 else "未细分任务", "from": 0, "to": self.timer.elapsed}]
            elif allocations and allocations[-1]["to"] is None:
                allocations[-1]["to"] = self.timer.elapsed
            task = self.store.one("tasks", task_id) if task_id else None
            allocations.append({"task_id": task_id, "task_name": task["title"] if task else "未细分任务", "from": self.timer.elapsed, "to": None})
            self.store.update("segments", self.segment_id, allocations=json.dumps(allocations, ensure_ascii=False), allocation_mode="tracked")
        self.next_task = task_id
        if task_id:
            task = self.store.one("tasks", task_id)
            if task["status"] == "todo":
                self.store.update("tasks", task_id, status="doing")
        self.save()
        self.changed.emit()
        self.phase_changed.emit()

    def associate(self, ids):
        self.store.task_references(ids)
        if self.timer.active:
            self.tick()
            record = self.store.one("segments", self.segment_id)
            wanted = self.next_task if self.next_task in ids else ids[0] if len(ids) == 1 else None
            self.switch_task(wanted, force=record["allocation_mode"] == "auto")
            allocations = json.loads(self.store.one("segments", self.segment_id)["allocations"])
            past = [a["task_id"] for a in allocations if a["task_id"] and a["to"] is not None and a["to"] > a["from"]]
            tasks = self.store.task_references(list(dict.fromkeys([*ids, *past])))
            self.store.update("segments", self.segment_id, tasks=json.dumps(tasks, ensure_ascii=False), task_name="、".join(t["name"] for t in tasks),
                              task_id=tasks[0]["id"] if len(tasks) == 1 else None)
        self.task_ids = list(dict.fromkeys(ids))
        self.save()
        self.changed.emit()

    def complete_task(self, identity, completed=True):
        changed = self.store.complete_task(identity, completed)
        task = self.store.one("tasks", identity)
        message = ("已标记完成：" if changed else "原本已完成：") + task["title"] if completed else "已取消完成标记：" + task["title"]
        self.message.emit(message)
        self.changed.emit()
        return message

    def advance(self, skipped=False):
        self.finish_segment("skipped" if skipped else "complete")
        event = self.timer.transition()
        if event == "complete":
            self.store.update("sessions", self.session_id, end=stamp(self.clock.now()), status="complete")
            self.save()
            self.sound.emit("complete", "default")
            self.session_finished.emit(self.session_id)
        else:
            self.new_segment()
            self.save()
            self.sound.emit(event, "default")
        self.phase_changed.emit()
        self.changed.emit()

    def tick(self):
        event = self.timer.tick()
        if event == "boundary":
            self.advance()
        elif event == "interrupted":
            self.recovery = True
            self.save()
            self.phase_changed.emit()
            self.message.emit("检测到睡眠、时钟变化或较长中断，已暂停；中断时间未计入专注。确认后可继续。")
        elif event in ("countup_rest", "countup_check"):
            self.save()
            self.phase_changed.emit()
            self.changed.emit()
            self.sound.emit("reminder" if event == "countup_check" else "break_start", "default")
            self.countup_notice.emit(event)
        if self.timer.active and self.clock.monotonic() - self.last_saved >= 5:
            self.save()
            self.changed.emit()
        self.poll_reminders()

    def pause(self):
        self.tick()
        if self.timer.active:
            self.timer.pause(update=False)
            self.save()
            self.phase_changed.emit()

    def resume(self):
        self.recovery = False
        self.timer.resume()
        self.save()
        self.phase_changed.emit()

    def stop(self):
        self.tick()
        if not self.timer.active:
            return
        self.finish_segment("complete" if self.timer.kind == "free" else "stopped")
        self.timer.active = False
        self.store.update("sessions", self.session_id, end=stamp(self.clock.now()), status="stopped")
        self.save()
        self.changed.emit()
        self.phase_changed.emit()
        self.session_finished.emit(self.session_id)

    def stop_countup(self, end, content=None, reflection=None):
        self.tick()
        if not self.timer.active or self.timer.kind != "free":
            raise ValueError("当前没有运行中的正计时")
        record = self.store.one("segments", self.segment_id)
        fragments = self.timer.fragments()
        limit = parse(fragments[-1]["end"]) if fragments else parse(record["start"])
        if not parse(record["start"]) <= end <= limit:
            raise ValueError("最后专注时间需介于开始时间和最后计入时间之间")
        self.timer.pause(update=False)
        self.finish_segment()
        self.timer.active = False
        self.store.trim_countup(self.segment_id, end, content, reflection)
        corrected = self.store.one("segments", self.segment_id)
        self.timer.elapsed = corrected["seconds"]
        self.timer.intervals, self.timer.fragment = json.loads(corrected["intervals"]), None
        self.timer.check_pending = False
        self.store.update("sessions", self.session_id, end=stamp(end), status="complete")
        self.save()
        self.note_ready.emit(self.segment_id)
        self.sound.emit("complete", "default")
        self.phase_changed.emit()
        self.changed.emit()
        self.session_finished.emit(self.session_id)

    def skip_rest(self):
        self.tick()
        if self.timer.active and self.timer.kind in ("short", "long"):
            self.advance(skipped=True)

    def extend_rest(self, seconds=300):
        self.tick()
        if self.timer.active and self.timer.kind in ("short", "long"):
            self.timer.duration += seconds
            self.save()
            self.phase_changed.emit()

    def suspend(self):
        if self.timer.active and not self.timer.paused:
            self.pause()
            self.recovery = True
            self.message.emit("电脑进入睡眠，专注已暂停；唤醒后可继续。")

    def save_note(self, segment_id: int, content: str, reflection: str, next_step: str):
        record = self.store.one("segments", segment_id)
        if not record:
            return
        self.store.update("segments", segment_id, content=content, reflection=reflection, next_step=next_step)
        self.store.save_day(parse(record["start"]).astimezone().date().isoformat(), closed=0)
        self.changed.emit()

    def add_reminder(self, title, due, note="", task_id=None, repeat="once", weekdays=None,
                     kind="reminder", config=None, sound="default", reminder_id=None, *, segment_id=None, deferred_id=None):
        if not title.strip() or due <= self.clock.now():
            raise ValueError("请输入标题，并选择未来的提醒时间")
        weekdays = weekdays or []
        if repeat == "weekly" and not weekdays:
            raise ValueError("请选择至少一个星期")
        fields = dict(title=title.strip(), due=stamp(due), note=note, task_id=task_id, repeat=repeat,
                      weekdays=json.dumps(weekdays), enabled=1, kind=kind, config=json.dumps(config or {}),
                      sound=sound, segment_id=segment_id)
        identity = self.store.save_reminder(fields, reminder_id, deferred_id)
        self.changed.emit()
        return identity

    def schedule_review(self, segment_id, due):
        record = self.store.one("segments", segment_id)
        if not record:
            raise ValueError("原学习记录不存在")
        day = parse(record["start"]).astimezone().date()
        subject = record["task_name"] or day.isoformat() + " 的学习笔记"
        preview = (record["content"] or record["reflection"]).strip()
        return self.add_reminder(f"复习 · {subject}", due, preview[:180], kind="review", segment_id=segment_id)

    def defer_idea(self, text):
        text = text.strip()
        if not text:
            raise ValueError("请输入想法")
        identity = self.store.add("deferred_items", text=text, created=stamp(self.clock.now()))
        self.changed.emit()
        return identity

    def poll_reminders(self):
        current = self.clock.now()
        for reminder in self.store.rows("SELECT * FROM reminders WHERE enabled=1"):
            due = parse(reminder["due"])
            if due > current:
                continue
            missed = self.startup or (current - due).total_seconds() > 60
            existing = self.store.rows("SELECT id FROM occurrences WHERE reminder_id=? AND planned=?", (reminder["id"], reminder["due"]))
            if not existing:
                identity = self.store.add("occurrences", reminder_id=reminder["id"], planned=reminder["due"], fired=stamp(current),
                                          status="pending", missed=int(missed), title=reminder["title"], note=reminder["note"], task_id=reminder["task_id"])
                if reminder["kind"] == "schedule":
                    state = "skipped"
                    if not missed and not self.timer.active:
                        try:
                            configured = json.loads(reminder["config"])
                            task_ids = configured.pop("_task_ids", None)
                            acknowledged = configured.pop("_pause_acknowledged", False)
                            config = Config(**configured)
                            if config.free and not acknowledged:
                                raise ValueError("预约正计时已跳过：请先编辑预约，确认长时学习提醒会自动暂停计时。")
                            self.start(config, reminder["task_id"], automatic=True, task_ids=task_ids)
                            state = "started"
                        except ValueError as error:
                            self.message.emit(str(error))
                    else:
                        self.message.emit("预约已跳过：错过启动时间或已有计划正在运行。")
                    self.store.update("occurrences", identity, status=state)
                elif not missed:
                    self.sound.emit("reminder", reminder["sound"])
            following = next_due(due, reminder["repeat"], json.loads(reminder["weekdays"]), current)
            self.store.update("reminders", reminder["id"], due=stamp(following) if following else reminder["due"], enabled=int(following is not None))
            self.changed.emit()
        pending = []
        for occurrence in self.store.rows("""SELECT o.*, CASE WHEN r.kind='review' THEN r.segment_id END AS segment_id FROM occurrences o
            LEFT JOIN reminders r ON r.id=o.reminder_id WHERE o.status IN ('pending','snoozed') ORDER BY o.planned"""):
            if occurrence["id"] in self.presented:
                continue
            if occurrence["status"] == "snoozed" and parse(occurrence["snooze_due"]) > current:
                continue
            if self.startup:
                self.store.update("occurrences", occurrence["id"], missed=1)
                occurrence["missed"] = 1
            if occurrence["status"] == "snoozed":
                reminder = self.store.one("reminders", occurrence["reminder_id"])
                self.store.update("occurrences", occurrence["id"], status="pending", fired=stamp(current))
                if reminder and not self.startup:
                    self.sound.emit("reminder", reminder["sound"])
            self.presented.add(occurrence["id"])
            pending.append(occurrence)
        if pending:
            self.notices.emit(pending)
        self.startup = False

    def acknowledge(self, ids: list[int], status="seen", snooze_minutes=10):
        for identity in ids:
            self.store.update("occurrences", identity, status=status,
                              snooze_due=stamp(self.clock.now() + timedelta(minutes=snooze_minutes)) if status == "snoozed" else None)
            self.presented.discard(identity)
        self.changed.emit()
