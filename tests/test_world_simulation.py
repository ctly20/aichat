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
        self.sim.advance(self.world_id, 1440)
        same_day_weather = self.sim.get_snapshot(self.world_id)["weather"]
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

    def test_world_isolation(self):
        other = self.db.create_world("另一个世界", activate=False)
        self.sim.advance(self.world_id, 60)
        self.assertEqual(WorldSimulation(self.db).get_snapshot(other)["clock"]["minute_of_day"], 480)


if __name__ == "__main__":
    unittest.main()
