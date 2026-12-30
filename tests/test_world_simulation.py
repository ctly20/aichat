import json
import tempfile
import unittest
from pathlib import Path

from core.database import Database
from core.world_simulation import WorldSimulation
from characters.character_manager import CharacterManager


class WorldSimulationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.temp.name) / "world.db")
        self.world_id = self.db.active_world()["world_id"]
        self.sim = WorldSimulation(self.db)

    def tearDown(self):
        self.temp.cleanup()

    def test_clock_advances_and_pause_is_respected(self):
        before = self.sim.get_snapshot(self.world_id)["clock"]
        after = self.sim.advance(self.world_id, 35)["clock"]
        self.assertEqual(after["minute_of_day"], before["minute_of_day"] + 35)
        self.sim.configure(self.world_id, paused=True)
        paused = self.sim.advance(self.world_id, 90)["clock"]
        self.assertEqual(paused["minute_of_day"], after["minute_of_day"])

    def test_midnight_rollover_and_weather_is_stable(self):
        self.sim.configure(self.world_id, minutes_per_turn=20)
        self.sim.advance(self.world_id, 16 * 60)
        snap = self.sim.get_snapshot(self.world_id)
        self.assertEqual(snap["clock"]["day"], 2)
        self.assertEqual(snap["clock"]["minute_of_day"], 0)
        weather = snap["weather"]
        same_day_weather = self.sim._weather_for_day(self.world_id, 2)
        self.assertEqual(weather["kind"], same_day_weather["kind"])

    def test_structured_npc_schedule_respects_manual_locks(self):
        cid = CharacterManager(self.db).create(
            self.world_id, "管家", dynamic={
                "schedule": [
                    {"time": "08:00", "location": "厨房", "activity": "准备早餐"},
                    {"time": "10:00", "location": "书房", "activity": "整理账本"}
                ]
            })
        self.sim.advance(self.world_id, 30)
        npc = next(x for x in CharacterManager(self.db).list_world(self.world_id) if x["character_id"] == cid)
        self.assertEqual(npc["dynamic"]["current_location"], "厨房")
        npc["dynamic"]["_manual_fields"] = ["current_location"]
        npc["dynamic"]["current_location"] = "地下室"
        CharacterManager(self.db).update_dynamic(self.world_id, cid, npc["dynamic"])
        self.sim.advance(self.world_id, 120)
        npc = next(x for x in CharacterManager(self.db).list_world(self.world_id) if x["character_id"] == cid)
        self.assertEqual(npc["dynamic"]["current_location"], "地下室")
        self.assertEqual(npc["dynamic"]["current_intention"], "整理账本")

    def test_causal_follow_up_is_scheduled_and_activated(self):
        parent = self.sim.schedule_event(self.world_id, {"summary": "信件送达"}, trigger_day=1)
        child = self.sim.resolve_event(self.world_id, parent, "信件被拆阅", [
            {"summary": "收件人开始调查", "type": "consequence"}
        ])
        self.assertEqual(len(child), 1)
        events = self.db.connect()
        try:
            row = events.execute("SELECT event_json FROM world_events WHERE event_id=?", (child[0],)).fetchone()
            import json
            payload = json.loads(row["event_json"])
            self.assertEqual(payload["parent_event_id"], parent)
            self.assertTrue(payload["scheduled"])
            self.assertFalse(payload.get("triggered", False))
        finally:
            events.close()
        self.sim.advance(self.world_id, 1)
        events = self.db.connect()
        try:
            row = events.execute("SELECT event_json FROM world_events WHERE event_id=?", (child[0],)).fetchone()
            self.assertTrue(__import__("json").loads(row["event_json"])["triggered"])
        finally:
            events.close()

    def test_resolved_events_are_removed_from_active_state_and_not_reactivated(self):
        event_id = self.sim.schedule_event(
            self.world_id, {"summary": "密室门被打开"}, trigger_day=1
        )
        self.sim.advance(self.world_id, 1)
        snapshot = self.sim.get_snapshot(self.world_id)
        self.assertIn(event_id, snapshot["active_events"])

        self.sim.resolve_event(self.world_id, event_id, "调查已经结束")
        snapshot = self.sim.get_snapshot(self.world_id)
        self.assertNotIn(event_id, snapshot["active_events"])

        # A resolved event scheduled for a future day must never become active later.
        future_id = self.sim.schedule_event(
            self.world_id, {"summary": "尚未发生的事件"}, trigger_day=3
        )
        self.sim.resolve_event(self.world_id, future_id, "提前取消")
        self.sim.advance(self.world_id, 2 * 1440)
        snapshot = self.sim.get_snapshot(self.world_id)
        self.assertNotIn(future_id, snapshot["active_events"])

    def test_event_listing_skips_malformed_records_without_crashing(self):
        event_id = self.sim._record_event(
            self.world_id, {"summary": "正常事件"}
        )
        with self.db.connect() as connection:
            connection.execute(
                "INSERT INTO world_events(event_id,world_id,event_json,compressed,created_at) "
                "VALUES(?,?,?,?,?)",
                ("broken-event", self.world_id, "{broken", 0, "2026-01-01T00:00:00+00:00"),
            )
        events = self.sim.states.list_events(self.world_id)
        self.assertTrue(any(event.get("event_id") == event_id for event in events))
        self.assertFalse(any(event.get("event_id") == "broken-event" for event in events))

    def test_event_creation_ignores_malformed_participant_collection(self):
        event_id = self.sim.states.create_event(
            self.world_id, {"summary": "无效参与者集合", "participants": None}
        )
        event = next(
            item for item in self.sim.states.list_events(self.world_id)
            if item.get("event_id") == event_id
        )
        self.assertEqual(event["participants"], [])

    def test_malformed_world_state_collections_are_safely_normalized(self):
        state = self.sim.states.get_state(self.world_id)
        state["active_events"] = {"unexpected": "mapping"}
        state["unresolved_hooks"] = None
        state["weather"] = "broken"
        self.sim.states.save_state(self.world_id, state)
        snapshot = self.sim.get_snapshot(self.world_id)
        self.assertEqual(snapshot["active_events"], [])
        self.assertEqual(snapshot["unresolved_hooks"], [])
        self.assertEqual(snapshot["weather"]["kind"], "晴")

    def test_invalid_clock_values_fall_back_to_safe_defaults(self):
        state = self.sim.states.get_state(self.world_id)
        state["world_clock"] = {
            "day": "not-a-day", "minute_of_day": None,
            "minutes_per_turn": "invalid", "paused": "false",
        }
        self.sim.states.save_state(self.world_id, state)
        snapshot = self.sim.get_snapshot(self.world_id)
        self.assertEqual(snapshot["clock"]["day"], 1)
        self.assertEqual(snapshot["clock"]["minute_of_day"], 480)
        self.assertEqual(snapshot["clock"]["minutes_per_turn"], 10)
        self.assertFalse(snapshot["clock"]["paused"])

    def test_resolve_event_rolls_back_if_world_state_is_corrupt(self):
        event_id = self.sim.schedule_event(
            self.world_id, {"summary": "待结算事件"}, trigger_day=1
        )
        state = self.sim.states.get_state(self.world_id)
        state["active_events"] = [event_id]
        self.sim.states.save_state(self.world_id, state)
        with self.db.connect() as connection:
            connection.execute(
                "UPDATE world_states SET state_json=? WHERE world_id=?",
                ("{broken", self.world_id),
            )
        with self.assertRaisesRegex(ValueError, "世界状态数据损坏"):
            self.sim.resolve_event(self.world_id, event_id, "完成")
        with self.db.connect() as connection:
            row = connection.execute(
                "SELECT event_json FROM world_events WHERE event_id=?", (event_id,)
            ).fetchone()
        self.assertFalse(json.loads(row["event_json"]).get("resolved", False))

    def test_world_simulation_ignores_out_of_range_npc_schedule_times(self):
        from characters.character_manager import CharacterManager
        manager = CharacterManager(self.db)
        character_id = manager.create(
            self.world_id, "女仆", {"name": "女仆"},
            {"current_location": "大厅", "schedule": [
                {"time": "-1:00", "location": "错误地点", "activity": "错误活动"},
                {"time": "99:99", "location": "另一个错误地点"},
            ]},
        )
        self.sim._apply_schedules(self.world_id, {"minute_of_day": 600})
        character = next(
            item for item in manager.list_world(self.world_id)
            if item["character_id"] == character_id
        )
        self.assertEqual(character["dynamic"]["current_location"], "大厅")

    def test_world_isolation(self):
        other = self.db.create_world("另一个世界", activate=False)
        self.sim.advance(self.world_id, 60)
        self.assertEqual(WorldSimulation(self.db).get_snapshot(other)["clock"]["minute_of_day"], 480)


if __name__ == "__main__":
    unittest.main()
