"""Deterministic world clock, daily schedule, weather and causal event simulation."""
import json
import uuid
from datetime import datetime, timedelta
from core.database import now_iso
from core.world_manager import WorldStateManager
from characters.character_manager import CharacterManager


DEFAULT_STATE = {
    "world_clock": {"day": 1, "minute_of_day": 8 * 60, "minutes_per_turn": 10,
                    "calendar": "通用历法", "paused": False},
    "weather": {"kind": "晴", "intensity": 0, "updated_day": 1},
    "current_location": "未知", "current_scene": "初始场景",
    "active_factions": [], "active_events": [], "unresolved_hooks": []
}


class WorldSimulation:
    """Advances only the selected world; state is deterministic and persisted in world_states."""

    def __init__(self, db):
        self.db = db
        self.states = WorldStateManager(db)

    @staticmethod
    def _clock(state):
        clock = state.get("world_clock")
        if not isinstance(clock, dict):
            clock = dict(DEFAULT_STATE["world_clock"])
        clock.setdefault("day", 1)
        clock.setdefault("minute_of_day", 480)
        clock.setdefault("minutes_per_turn", 10)
        clock.setdefault("calendar", "通用历法")
        clock.setdefault("paused", False)
        try:
            clock["day"] = max(1, int(clock["day"]))
        except (TypeError, ValueError, OverflowError):
            clock["day"] = 1
        try:
            clock["minute_of_day"] = max(0, min(1439, int(clock["minute_of_day"])))
        except (TypeError, ValueError, OverflowError):
            clock["minute_of_day"] = 8 * 60
        try:
            clock["minutes_per_turn"] = max(1, min(1440, int(clock["minutes_per_turn"])))
        except (TypeError, ValueError, OverflowError):
            clock["minutes_per_turn"] = 10
        if not isinstance(clock["paused"], bool):
            clock["paused"] = False
        return clock

    @staticmethod
    def _time_text(clock):
        return f"第{clock['day']}日 {clock['minute_of_day'] // 60:02d}:{clock['minute_of_day'] % 60:02d}"

    def get_snapshot(self, world_id):
        state = self.states.get_state(world_id)
        clock = self._clock(state)
        weather = state.get("weather", dict(DEFAULT_STATE["weather"]))
        if not isinstance(weather, dict):
            weather = dict(DEFAULT_STATE["weather"])
        active_events = state.get("active_events", [])
        unresolved_hooks = state.get("unresolved_hooks", [])
        return {
            "clock": {**clock, "display": self._time_text(clock)},
            "weather": weather,
            "current_location": str(state.get("current_location") or "未知"),
            "current_scene": str(state.get("current_scene") or "未知"),
            "active_events": active_events if isinstance(active_events, list) else [],
            "unresolved_hooks": unresolved_hooks if isinstance(unresolved_hooks, list) else [],
        }

    def configure(self, world_id, *, minutes_per_turn=None, paused=None, calendar=None):
        state = self.states.get_state(world_id)
        clock = self._clock(state)
        if minutes_per_turn is not None:
            clock["minutes_per_turn"] = max(1, min(1440, int(minutes_per_turn)))
        if paused is not None:
            clock["paused"] = bool(paused)
        if calendar is not None:
            clock["calendar"] = str(calendar).strip()[:80] or "通用历法"
        state["world_clock"] = clock
        self.states.save_state(world_id, state)
        return self.get_snapshot(world_id)

    def advance(self, world_id, minutes=None, reason="剧情回合"):
        state = self.states.get_state(world_id)
        clock = self._clock(state)
        if clock["paused"]:
            return self.get_snapshot(world_id)
        amount = clock["minutes_per_turn"] if minutes is None else max(0, min(10080, int(minutes)))
        old_day = clock["day"]
        absolute = (clock["day"] - 1) * 1440 + clock["minute_of_day"] + amount
        clock["day"] = absolute // 1440 + 1
        clock["minute_of_day"] = absolute % 1440
        state["world_clock"] = clock
        state["current_time"] = self._time_text(clock)
        state["world_phase"] = self._phase(clock["minute_of_day"])
        if clock["day"] != old_day:
            state["weather"] = self._weather_for_day(world_id, clock["day"])
        self._apply_schedules(world_id, clock)
        self.states.save_state(world_id, state)
        self._activate_due_events(world_id, clock["day"])
        self._record_event(world_id, {
            "type": "time_advance", "time": self._time_text(clock),
            "summary": f"世界时间推进 {amount} 分钟。", "result": reason,
            "participants": [], "cause": "player_turn"
        })
        return self.get_snapshot(world_id)

    @staticmethod
    def _phase(minute):
        if 5 * 60 <= minute < 7 * 60: return "黎明"
        if 7 * 60 <= minute < 11 * 60: return "上午"
        if 11 * 60 <= minute < 13 * 60: return "正午"
        if 13 * 60 <= minute < 17 * 60: return "下午"
        if 17 * 60 <= minute < 19 * 60: return "黄昏"
        if 19 * 60 <= minute < 23 * 60: return "夜晚"
        return "深夜"

    @staticmethod
    def _weather_for_day(world_id, day):
        # Stable pseudo-random weather: same world/day always yields the same result.
        choices = [("晴", 0), ("多云", 1), ("阴", 1), ("小雨", 2), ("雾", 2)]
        seed = sum((i + 1) * ord(ch) for i, ch in enumerate(world_id)) + day * 37
        kind, intensity = choices[seed % len(choices)]
        return {"kind": kind, "intensity": intensity, "updated_day": day}

    def set_weather(self, world_id, kind, intensity=1, reason="天气变化"):
        kind = str(kind).strip()
        if not kind or len(kind) > 40: raise ValueError("天气名称无效")
        state = self.states.get_state(world_id)
        clock = self._clock(state)
        state["weather"] = {"kind": kind, "intensity": max(0, min(5, int(intensity))), "updated_day": clock["day"]}
        self.states.save_state(world_id, state)
        return self._record_event(world_id, {"type": "weather_change", "time": self._time_text(clock),
            "summary": f"天气变为{kind}。", "result": reason, "participants": [], "cause": "world_system"})

    def schedule_event(self, world_id, event, *, parent_event_id=None, trigger_day=None):
        payload = dict(event)
        payload.setdefault("type", "scheduled_event")
        payload["scheduled"] = True
        payload["trigger_day"] = max(1, int(trigger_day or self._clock(self.states.get_state(world_id))["day"]))
        payload["parent_event_id"] = parent_event_id
        return self._record_event(world_id, payload)

    def resolve_event(self, world_id, event_id, result, follow_ups=None):
        with self.db.connect() as c:
            row = c.execute(
                "SELECT event_json FROM world_events WHERE event_id=? AND world_id=?",
                (event_id, world_id),
            ).fetchone()
            if not row:
                raise ValueError("事件不存在于当前世界")
            try:
                event = json.loads(row["event_json"])
            except (TypeError, ValueError) as exc:
                raise ValueError("事件数据损坏，无法安全结算") from exc
            if not isinstance(event, dict):
                raise ValueError("事件数据格式无效，无法安全结算")
            event["resolved"] = True
            event["resolution"] = str(result)[:2000]
            event["resolved_at"] = now_iso()
            c.execute(
                "UPDATE world_events SET event_json=? WHERE event_id=? AND world_id=?",
                (json.dumps(event, ensure_ascii=False), event_id, world_id),
            )

            # Persist event resolution and active-event removal in one transaction.
            state_row = c.execute(
                "SELECT state_json FROM world_states WHERE world_id=?", (world_id,)
            ).fetchone()
            if state_row:
                try:
                    state = json.loads(state_row["state_json"])
                except (TypeError, ValueError) as exc:
                    raise ValueError("世界状态数据损坏，无法安全结算事件") from exc
                if not isinstance(state, dict):
                    raise ValueError("世界状态格式无效，无法安全结算事件")
            else:
                state = dict(DEFAULT_STATE)
            active = state.get("active_events", [])
            if not isinstance(active, list):
                active = []
            state["active_events"] = [value for value in active if value != event_id]
            c.execute(
                """INSERT INTO world_states(world_id,state_json,version,updated_at)
                VALUES(?,?,1,?) ON CONFLICT(world_id) DO UPDATE SET
                state_json=excluded.state_json,version=world_states.version+1,
                updated_at=excluded.updated_at""",
                (world_id, json.dumps(state, ensure_ascii=False), now_iso()),
            )
        created = []
        for item in (follow_ups or [])[:10]:
            if isinstance(item, dict):
                created.append(self.schedule_event(world_id, item, parent_event_id=event_id))
        return created

    def _activate_due_events(self, world_id, day):
        due = []
        with self.db.connect() as c:
            rows = c.execute("SELECT event_id,event_json FROM world_events WHERE world_id=?", (world_id,)).fetchall()
            for row in rows:
                try:
                    event = json.loads(row["event_json"])
                except (TypeError, ValueError):
                    continue
                if not isinstance(event, dict):
                    continue
                try:
                    trigger_day = int(event.get("trigger_day", 999999))
                except (TypeError, ValueError, OverflowError):
                    continue
                if (event.get("scheduled") and not event.get("resolved")
                        and not event.get("triggered") and trigger_day <= day):
                    event["triggered"] = True
                    event["triggered_at"] = now_iso()
                    c.execute("UPDATE world_events SET event_json=? WHERE event_id=? AND world_id=?",
                              (json.dumps(event, ensure_ascii=False), row["event_id"], world_id))
                    due.append(row["event_id"])
        if due:
            state = self.states.get_state(world_id)
            active = state.get("active_events", [])
            if not isinstance(active, list):
                active = []
            for event_id in due:
                if event_id not in active: active.append(event_id)
            state["active_events"] = active[-50:]
            self.states.save_state(world_id, state)

    def _record_event(self, world_id, event):
        event.setdefault("event_id", "sim_" + uuid.uuid4().hex[:12])
        event.setdefault("created_at", now_iso())
        with self.db.connect() as c:
            c.execute("INSERT INTO world_events(event_id,world_id,event_json,compressed,created_at) VALUES(?,?,?,?,?)",
                      (event["event_id"], world_id, json.dumps(event, ensure_ascii=False), 0, event["created_at"]))
        return event["event_id"]

    def _apply_schedules(self, world_id, clock):
        """Apply only machine-readable schedule entries; free-form schedules remain narrative guidance."""
        roster = CharacterManager(self.db).list_world(world_id, include_ignored=False)
        minute = clock["minute_of_day"]
        for item in roster:
            schedule = item["dynamic"].get("schedule")
            if not isinstance(schedule, list): continue
            candidates = []
            for entry in schedule:
                if not isinstance(entry, dict): continue
                try:
                    hh, mm = str(entry.get("time", "")).split(":", 1)
                    hour, minute_value = int(hh), int(mm)
                except (ValueError, TypeError):
                    continue
                if not (0 <= hour <= 23 and 0 <= minute_value <= 59):
                    continue
                at = hour * 60 + minute_value
                if at <= minute and at <= 1439:
                    candidates.append((at, entry))
            if not candidates: continue
            _, selected = max(candidates, key=lambda pair: pair[0])
            dynamic = item["dynamic"]
            manual_values = []
            for field in ("_manual_fields", "_npc_manual_fields"):
                values = dynamic.get(field, [])
                if isinstance(values, (list, tuple, set)):
                    manual_values.extend(value for value in values if isinstance(value, str))
            manual = set(manual_values)
            if "current_location" not in manual and selected.get("location"):
                dynamic["current_location"] = str(selected["location"])[:200]
            if "current_intention" not in manual and selected.get("activity"):
                dynamic["current_intention"] = str(selected["activity"])[:500]
            CharacterManager(self.db).update_dynamic(world_id, item["character_id"], dynamic)

    def context(self, world_id):
        snap = self.get_snapshot(world_id)
        roster = CharacterManager(self.db).list_world(world_id, include_ignored=False)
        schedule_context = []
        clock = snap["clock"]
        for item in roster:
            schedule = item["dynamic"].get("schedule")
            if isinstance(schedule, list):
                schedule_context.append({"name": item["canonical_name"], "schedule": schedule})
        return {"clock": snap["clock"], "day_phase": self._phase(clock["minute_of_day"]),
                "weather": snap["weather"], "location": snap["current_location"],
                "scene": snap["current_scene"], "npc_schedules": schedule_context,
                "causal_rule": "事件后果必须承接已记录原因；未触发的计划事件不得提前当成已发生。"}
