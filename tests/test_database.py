import tempfile
import sqlite3
import json
import unittest
from pathlib import Path
from core.database import Database
from characters.character_manager import CharacterManager
from world_lore.lore_manager import LoreManager
from core.world_manager import WorldStateManager
from core.backup_manager import BackupManager
from memory.memory_manager import MemoryManager
from ai.world_analyzer import WorldAnalyzer
from core.context_builder import ContextBuilder
from memory.memory_manager import ManualCompressor
from plugins.plugin_manager import PluginManager
from ai.api_client import OpenAICompatibleClient
from ai.prompt_manager import build_messages, SYSTEM_PROMPT

class DatabaseIsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "test.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_world_messages_are_isolated(self):
        worlds = self.db.list_worlds()
        first = worlds[0]["world_id"]
        second = self.db.create_world("第二世界", activate=True)
        self.db.add_message(first, "user", "只属于第一世界")
        self.db.add_message(second, "user", "只属于第二世界")
        self.assertEqual([m["content"] for m in self.db.get_messages(first)], ["只属于第一世界"])
        self.assertEqual([m["content"] for m in self.db.get_messages(second)], ["只属于第二世界"])

    def test_character_core_is_world_scoped(self):
        first=self.db.list_worlds()[0]["world_id"]
        second=self.db.create_world("另一个世界",activate=True)
        manager=CharacterManager(self.db)
        a=manager.create(first,"艾琳",{"name":"艾琳","age":"18"},{"affection":10})
        b=manager.create(second,"艾琳",{"name":"艾琳","age":"未知"},{"affection":-10})
        manager.update_core(first,a,{"name":"艾琳","age":"20","source_priority":"manual"})
        self.assertEqual(manager.list_world(first)[0]["core"]["age"],"20")
        self.assertEqual(manager.list_world(second)[0]["core"]["age"],"未知")

    def test_lore_is_world_scoped_and_learning_limited(self):
        first=self.db.list_worlds()[0]["world_id"]
        second=self.db.create_world("另一个世界",activate=True)
        manager=LoreManager(self.db,learned_char_limit=5)
        lid=manager.add(first,"规则","六个字符内容","hard")
        self.assertEqual(len(manager.list(second)),0)
        with self.assertRaises(ValueError): manager.learn(first,lid)

    def test_event_and_world_state_are_isolated(self):
        first=self.db.list_worlds()[0]["world_id"]
        second=self.db.create_world("另一个世界",activate=True)
        state=WorldStateManager(self.db)
        state.save_state(first,{"current_location":"城堡"})
        state.create_event(first,{"summary":"第一次见面","participants":[]})
        self.assertEqual(state.get_state(second)["current_location"],"未知")
        self.assertEqual(state.list_events(second),[])

    def test_new_world_clones_rules_and_core_but_resets_dynamics(self):
        first=self.db.list_worlds()[0]["world_id"]
        lore=LoreManager(self.db); lore.add(first,"世界硬规则","魔法不可逆转死亡","hard")
        cm=CharacterManager(self.db); cm.create(first,"艾琳",{"name":"艾琳","age":"18"},{"affection":80,"opinion_of_player":"深爱"})
        second=self.db.create_world("新对话世界",activate=True,source_world_id=first)
        self.assertEqual(len(lore.list(second)),1)
        copied=cm.list_world(second)[0]
        self.assertEqual(copied["core"]["age"],"18")
        self.assertEqual(copied["dynamic"]["affection"],0)
        self.assertEqual(copied["dynamic"]["opinion_of_player"],"未知")
        self.assertEqual(self.db.world_message_count(second),0)

    def test_context_builder_never_includes_other_world_data(self):
        first=self.db.list_worlds()[0]["world_id"]
        second=self.db.create_world("隔离世界",activate=True)
        self.db.add_message(first,"user","第一世界秘密")
        self.db.add_message(second,"user","第二世界秘密")
        packet=ContextBuilder(self.db).build(first,32768,2048)
        combined=json.dumps(packet["sections"],ensure_ascii=False)
        self.assertIn("第一世界秘密",combined)
        self.assertNotIn("第二世界秘密",combined)

    def test_long_term_summary_compaction_is_reversible(self):
        wid=self.db.list_worlds()[0]["world_id"]
        with self.db.connect() as c:
            for i in range(21):
                c.execute("INSERT INTO memory_summaries(summary_id,world_id,summary_json,source_event_ids,version,created_at) VALUES(?,?,?,?,1,?)",
                          (f"sum_{i}",wid,json.dumps({"timeline":[f"旧摘要{i}"]}),"[]",f"2026-01-{i+1:02d}"))
        class FakeAPI:
            def chat(self,*args,**kwargs):
                return json.dumps({"world_state":{},"timeline":["合并摘要"],"characters":[],"events":[],"unresolved_hooks":[],"protected_hard_rules":[],"recent_important_quotes":[],"unknowns":[]})
        manager=MemoryManager(self.db)
        result=manager.compact_old_summaries(wid,FakeAPI(),{"model_id":"fake","max_output_tokens":2048})
        with self.db.connect() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) n FROM memory_summaries WHERE world_id=?",(wid,)).fetchone()["n"],12)
        manager.restore_snapshot(wid,result["rollback_snapshot_id"])
        with self.db.connect() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) n FROM memory_summaries WHERE world_id=?",(wid,)).fetchone()["n"],21)

    def test_manual_compressor_protects_recent_events_and_can_undo(self):
        wid=self.db.list_worlds()[0]["world_id"]
        state=WorldStateManager(self.db)
        ids=[state.create_event(wid,{"summary":f"事件{i}","participants":[]}) for i in range(4)]
        class FakeAPI:
            def chat(self,*args,**kwargs):
                import json
                return json.dumps({"world_state":{},"timeline":[],"characters":[],"events":[],"unresolved_hooks":[],"protected_hard_rules":[],"recent_important_quotes":[],"unknowns":[]})
        compressor=ManualCompressor(self.db,FakeAPI(),{"model_id":"fake"},state)
        with self.assertRaises(ValueError): compressor.preview(wid,[ids[-1]])
        preview=compressor.preview(wid,[ids[0]])
        result=compressor.confirm(preview)
        with self.db.connect() as c:
            self.assertEqual(c.execute("SELECT compressed FROM world_events WHERE event_id=?",(ids[0],)).fetchone()["compressed"],1)
        MemoryManager(self.db).restore_snapshot(wid,result["rollback_snapshot_id"])
        with self.db.connect() as c:
            self.assertEqual(c.execute("SELECT compressed FROM world_events WHERE event_id=?",(ids[0],)).fetchone()["compressed"],0)


    def test_backup_and_export_reject_live_database_as_destination(self):
        wid=self.db.active_world()["world_id"]
        manager=BackupManager(self.db)
        original=self.db.path.read_bytes()
        with self.assertRaisesRegex(ValueError,"备份目标"):
            manager.backup_database(self.db.path)
        with self.assertRaisesRegex(ValueError,"导出目标"):
            manager.export_world(wid,self.db.path)
        self.assertEqual(self.db.path.read_bytes(),original)
        self.assertEqual(self.db.active_world()["world_id"],wid)

    def test_failed_world_import_rolls_back_new_world_and_active_world(self):
        wid=self.db.active_world()["world_id"]
        before_worlds={row["world_id"] for row in self.db.list_worlds()}
        payload={
            "format":"WorldSystemWorldExport",
            "version":1,
            "world":{"name":"损坏导入"},
            "tables":{
                # Missing required chat-session fields forces an insert failure
                # after the destination world has been created.
                "chat_sessions":[{"session_id":"broken_session"}]
            },
        }
        path=Path(self.tmp.name)/"broken_world.json"
        path.write_text(json.dumps(payload,ensure_ascii=False),encoding="utf-8")
        with self.assertRaises((KeyError,TypeError)):
            BackupManager(self.db).import_world(path)
        after_worlds={row["world_id"] for row in self.db.list_worlds()}
        self.assertEqual(after_worlds,before_worlds)
        self.assertEqual(self.db.active_world()["world_id"],wid)

    def test_plugin_card_and_instance_export_import(self):
        wid=self.db.list_worlds()[0]["world_id"]
        manager=PluginManager(self.db)
        pid=manager.create_character_card("测试角色",{"character_name":"测试角色","personality_profiles":["中好感","低好感"]})
        cid=manager.install_to_world(wid,pid)
        path=Path(self.tmp.name)/"plugin_world.json"
        backup=BackupManager(self.db); backup.export_world(wid,path)
        imported=backup.import_world(path,"插件导入世界")
        with self.db.connect() as c:
            row=c.execute("SELECT COUNT(*) n FROM world_plugin_instances WHERE world_id=?",(imported,)).fetchone()
            self.assertEqual(row["n"],1)
            role=c.execute("SELECT COUNT(*) n FROM world_characters WHERE world_id=?",(imported,)).fetchone()
            self.assertEqual(role["n"],1)

    def test_snapshot_can_undo_compression(self):
        wid=self.db.list_worlds()[0]["world_id"]
        event=WorldStateManager(self.db).create_event(wid,{"summary":"旧事件","participants":[]})
        summary_id="sum_test"
        with self.db.connect() as c:
            c.execute("UPDATE world_events SET compressed=1 WHERE world_id=? AND event_id=?",(wid,event))
            c.execute("INSERT INTO memory_summaries(summary_id,world_id,summary_json,source_event_ids,version,created_at) VALUES(?,?,?,?,1,'now')",(summary_id,wid,'{}','[]'))
        snap=MemoryManager(self.db).create_snapshot(wid,"manual_compression_rollback",{"restore_compressed_event_ids":[event],"delete_summary_id":summary_id})
        MemoryManager(self.db).restore_snapshot(wid,snap)
        with self.db.connect() as c:
            self.assertEqual(c.execute("SELECT compressed FROM world_events WHERE event_id=?",(event,)).fetchone()["compressed"],0)
            self.assertIsNone(c.execute("SELECT 1 FROM memory_summaries WHERE summary_id=?",(summary_id,)).fetchone())

    def test_malformed_rollback_snapshot_is_rejected_without_partial_restore(self):
        wid = self.db.active_world()["world_id"]
        event_id = WorldStateManager(self.db).create_event(
            wid, {"summary": "待恢复事件", "participants": []}
        )
        with self.db.connect() as connection:
            connection.execute(
                "UPDATE world_events SET compressed=1 WHERE world_id=? AND event_id=?",
                (wid, event_id),
            )
        snapshot_id = MemoryManager(self.db).create_snapshot(
            wid, "manual_compression_rollback",
            {"restore_compressed_event_ids": event_id},
        )
        with self.assertRaisesRegex(ValueError, "事件 ID 列表无效"):
            MemoryManager(self.db).restore_snapshot(wid, snapshot_id)
        with self.db.connect() as connection:
            compressed = connection.execute(
                "SELECT compressed FROM world_events WHERE world_id=? AND event_id=?",
                (wid, event_id),
            ).fetchone()["compressed"]
        self.assertEqual(compressed, 1)

    def test_world_analyzer_respects_manual_priority_and_isolation(self):
        first=self.db.list_worlds()[0]["world_id"]
        second=self.db.create_world("第二世界",activate=True)
        manager=CharacterManager(self.db)
        cid=manager.create(first,"艾琳",{"name":"艾琳","age":"19","source_priority":"manual"},{"affection":50,"_manual_fields":["affection"]})
        class FakeAPI:
            def chat(self,*args,**kwargs):
                import json
                return json.dumps({
                    "characters":[{"name":"艾琳","confidence":0.99,"core":{"name":"艾琳","age":"20"},"dynamic":{"affection":99}}],
                    "world_state_patch":{"current_time":"第二日","current_location":"城堡","unresolved_hooks":["地下室的秘密"]},
                    "events":[{"time":"第二日","location":"城堡","participants":["艾琳"],"summary":"艾琳与主角交谈","result":"关系略有变化","state_changes":[],"unresolved_hooks":[]}],
                    "character_updates":[{"name":"艾琳","affection_delta":8,"opinion_of_player":"开始信任主角"}]
                },ensure_ascii=False)
        WorldAnalyzer(self.db,FakeAPI(),{"model_id":"fake"}).analyze(first,"user: hello\nassistant: hi")
        character=manager.list_world(first)[0]
        self.assertEqual(character["core"]["age"],"19")
        self.assertEqual(character["dynamic"]["affection"],50)
        self.assertEqual(len(WorldStateManager(self.db).list_events(first)),1)
        self.assertEqual(manager.list_world(second),[])

    def test_database_backup_restore(self):
        first=self.db.list_worlds()[0]["world_id"]
        self.db.add_message(first,"user","备份前数据")
        backup_path=Path(self.tmp.name)/"backup.db"
        manager=BackupManager(self.db); manager.backup_database(backup_path)
        self.db.add_message(first,"user","恢复前新增数据")
        manager.restore_database(backup_path)
        self.assertEqual(self.db.world_message_count(first),1)

    def test_failed_database_backup_keeps_existing_destination_intact(self):
        from unittest.mock import patch

        destination = Path(self.tmp.name) / "existing-backup.db"
        destination.write_bytes(b"previous valid backup")
        with patch("core.backup_manager.os.replace", side_effect=OSError("simulated replace failure")):
            with self.assertRaises(OSError):
                BackupManager(self.db).backup_database(destination)
        self.assertEqual(destination.read_bytes(), b"previous valid backup")
        self.assertEqual(
            list(destination.parent.glob(destination.name + ".*.tmp")), []
        )

    def test_failed_database_restore_keeps_current_database_intact(self):
        wid=self.db.active_world()["world_id"]
        self.db.add_message(wid,"user","当前数据库必须保留")
        broken=Path(self.tmp.name)/"broken_restore.db"
        conn=sqlite3.connect(broken)
        try:
            # A valid SQLite file with an incompatible worlds table passes the
            # initial integrity check but fails current schema migration.
            conn.execute("CREATE TABLE worlds (unexpected TEXT)")
            conn.commit()
        finally:
            conn.close()

        with self.assertRaises((sqlite3.DatabaseError, ValueError)):
            BackupManager(self.db).restore_database(broken)

        self.assertEqual(self.db.active_world()["world_id"],wid)
        self.assertEqual(
            [row["content"] for row in self.db.get_messages(wid)],
            ["当前数据库必须保留"],
        )
        self.assertFalse(list(Path(self.tmp.name).glob("test.db.restore_*.tmp")))

    def test_failed_world_export_keeps_existing_destination_intact(self):
        from unittest.mock import patch
        first=self.db.list_worlds()[0]["world_id"]
        destination=Path(self.tmp.name)/"existing_world.json"
        destination.write_text("previous complete export",encoding="utf-8")
        with patch("core.backup_manager.os.replace",side_effect=OSError("simulated replace failure")):
            with self.assertRaises(OSError):
                BackupManager(self.db).export_world(first,destination)
        self.assertEqual(destination.read_text(encoding="utf-8"),"previous complete export")
        self.assertEqual(list(Path(self.tmp.name).glob("existing_world.json.*.tmp")),[])

    def test_imported_unknown_lore_rule_type_is_safely_treated_as_soft(self):
        wid=self.db.active_world()["world_id"]
        lore_manager=LoreManager(self.db,learned_char_limit=1000)
        lore_id=lore_manager.add(wid,"异常类型规则","这条规则应作为普通背景处理。","soft")
        lore_manager.learn(wid,lore_id)
        path=Path(self.tmp.name)/"invalid_lore_type.json"
        manager=BackupManager(self.db)
        manager.export_world(wid,path)
        payload=json.loads(path.read_text(encoding="utf-8"))
        lore_row=next(row for row in payload["tables"]["world_lore"] if row["title"]=="异常类型规则")
        lore_row["rule_type"]="unexpected"
        path.write_text(json.dumps(payload,ensure_ascii=False),encoding="utf-8")
        imported=manager.import_world(path,"异常规则导入")
        with self.db.connect() as c:
            row=c.execute(
                "SELECT rule_type FROM world_lore WHERE world_id=? AND title=?",
                (imported,"异常类型规则"),
            ).fetchone()
        self.assertEqual(row["rule_type"],"soft")
        packet=ContextBuilder(self.db).build(imported,8192,1024,memory_query="异常类型规则")
        self.assertIn("异常类型规则",packet["sections"]["soft_lore"])
    def test_world_import_rejects_malformed_character_and_memory_json_atomically(self):
        from memory.long_term_memory import LongTermMemory

        wid = self.db.active_world()["world_id"]
        CharacterManager(self.db).create(
            wid, "导入校验角色", {"name": "导入校验角色"}, {"current_state": "正常"}
        )
        LongTermMemory(self.db).add(
            wid, "导入校验记忆", "记忆内容", tags=["测试"]
        )
        path = Path(self.tmp.name) / "malformed_json_world.json"
        manager = BackupManager(self.db)
        manager.export_world(wid, path)
        original_world_ids = {row["world_id"] for row in self.db.list_worlds()}

        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["tables"]["world_characters"][0]["dynamic_json"] = "{broken"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "dynamic_json"):
            manager.import_world(path, "损坏角色数据")
        self.assertEqual(
            {row["world_id"] for row in self.db.list_worlds()}, original_world_ids
        )

        manager.export_world(wid, path)
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["tables"]["memory_entries"][0]["tags_json"] = "not-json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "tags_json"):
            manager.import_world(path, "损坏记忆数据")
        self.assertEqual(
            {row["world_id"] for row in self.db.list_worlds()}, original_world_ids
        )

    def test_world_import_rejects_invalid_nested_character_types_atomically(self):
        wid = self.db.active_world()["world_id"]
        CharacterManager(self.db).create(
            wid, "异常好感度角色", {"name": "异常好感度角色"},
            {"affection": 20, "goals": ["正常目标"]},
        )
        path = Path(self.tmp.name) / "invalid_character_types.json"
        manager = BackupManager(self.db)
        manager.export_world(wid, path)
        original_world_ids = {row["world_id"] for row in self.db.list_worlds()}
        payload = json.loads(path.read_text(encoding="utf-8"))
        row = payload["tables"]["world_characters"][0]
        dynamic = json.loads(row["dynamic_json"])
        dynamic["affection"] = "very-high"
        row["dynamic_json"] = json.dumps(dynamic, ensure_ascii=False)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "dynamic.affection"):
            manager.import_world(path, "错误角色字段")
        self.assertEqual(
            {row["world_id"] for row in self.db.list_worlds()}, original_world_ids
        )

    def test_world_import_remaps_rollback_snapshot_event_and_character_ids(self):
        wid = self.db.active_world()["world_id"]
        character_id = CharacterManager(self.db).create(
            wid, "快照角色", {"name": "快照角色"}, {"current_location": "大厅"}
        )
        event_id = WorldStateManager(self.db).create_event(
            wid, {"summary": "快照来源事件", "participants": [character_id]}
        )
        summary_id = "sum_snapshot_target"
        restore_summary_id = "sum_snapshot_restore"
        with self.db.connect() as connection:
            connection.execute(
                "UPDATE world_events SET compressed=1 WHERE world_id=? AND event_id=?",
                (wid, event_id),
            )
            connection.execute(
                "INSERT INTO memory_summaries(summary_id,world_id,summary_json,source_event_ids,version,created_at) "
                "VALUES(?,?,?,?,1,?)",
                (summary_id, wid, "{}", json.dumps([event_id]), "now"),
            )
            connection.execute(
                "INSERT INTO memory_summaries(summary_id,world_id,summary_json,source_event_ids,version,created_at) "
                "VALUES(?,?,?,?,1,?)",
                (restore_summary_id, wid, "{}", json.dumps([event_id]), "now"),
            )
        snapshot_data = {
            "restore_compressed_event_ids": [event_id],
            "delete_summary_id": summary_id,
            "restore_summaries": [{
                "summary_id": restore_summary_id, "summary_json": "{}",
                "source_event_ids": json.dumps([event_id]), "version": 1,
                "created_at": "now",
            }],
            "world_state": {
                "active_events": [event_id],
                "scene_participant_ids": [character_id],
            },
        }
        snapshot_id = MemoryManager(self.db).create_snapshot(
            wid, "manual_compression_rollback", snapshot_data
        )
        path = Path(self.tmp.name) / "snapshot_world.json"
        manager = BackupManager(self.db)
        manager.export_world(wid, path)
        imported = manager.import_world(path, "快照导入世界")
        with self.db.connect() as connection:
            imported_event = connection.execute(
                "SELECT event_id FROM world_events WHERE world_id=? AND event_json LIKE '%快照来源事件%'",
                (imported,),
            ).fetchone()["event_id"]
            imported_character = connection.execute(
                "SELECT wc.character_id FROM world_characters wc JOIN characters ch ON ch.character_id=wc.character_id WHERE wc.world_id=? AND ch.canonical_name='快照角色'",
                (imported,),
            ).fetchone()["character_id"]
            imported_snapshot = connection.execute(
                "SELECT snapshot_id,snapshot_json FROM memory_snapshots WHERE world_id=? AND source='manual_compression_rollback'",
                (imported,),
            ).fetchone()
        saved = json.loads(imported_snapshot["snapshot_json"])
        self.assertEqual(saved["restore_compressed_event_ids"], [imported_event])
        self.assertEqual(saved["world_state"]["active_events"], [imported_event])
        self.assertEqual(saved["world_state"]["scene_participant_ids"], [imported_character])
        self.assertNotEqual(imported_event, event_id)
        self.assertNotEqual(imported_character, character_id)
        MemoryManager(self.db).restore_snapshot(imported, imported_snapshot["snapshot_id"])
        with self.db.connect() as connection:
            compressed = connection.execute(
                "SELECT compressed FROM world_events WHERE world_id=? AND event_id=?",
                (imported, imported_event),
            ).fetchone()["compressed"]
        self.assertEqual(compressed, 0)
        restored_state = WorldStateManager(self.db).get_state(imported)
        self.assertEqual(restored_state["active_events"], [imported_event])
        self.assertEqual(restored_state["scene_participant_ids"], [imported_character])

    def test_world_import_rejects_nonfinite_relationship_and_cognition_values(self):
        wid = self.db.active_world()["world_id"]
        manager = CharacterManager(self.db)
        a = manager.create(wid, "关系角色A", {"name": "关系角色A"})
        b = manager.create(wid, "关系角色B", {"name": "关系角色B"})
        manager.set_relationship(wid, a, b, "朋友", "正常关系", 20)
        manager.update_character_cognition(wid, a, b, awareness="met", confidence=0.5)
        path = Path(self.tmp.name) / "invalid_relationship.json"
        backup = BackupManager(self.db)
        backup.export_world(wid, path)
        original_world_ids = {row["world_id"] for row in self.db.list_worlds()}
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["tables"]["character_relationships"][0]["strength"] = float("inf")
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "strength"):
            backup.import_world(path, "异常关系强度")
        self.assertEqual(
            {row["world_id"] for row in self.db.list_worlds()}, original_world_ids
        )
        backup.export_world(wid, path)
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["tables"]["character_cognition"][0]["confidence"] = float("inf")
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "confidence"):
            backup.import_world(path, "异常认知置信度")
        self.assertEqual(
            {row["world_id"] for row in self.db.list_worlds()}, original_world_ids
        )

    def test_world_import_rejects_overflowing_nested_json_numbers(self):
        wid = self.db.active_world()["world_id"]
        path = Path(self.tmp.name) / "overflow_world_state.json"
        manager = BackupManager(self.db)
        WorldStateManager(self.db).save_state(wid, {"current_location": "大厅"})
        manager.export_world(wid, path)
        original_world_ids = {row["world_id"] for row in self.db.list_worlds()}
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["tables"]["world_states"][0]["state_json"] = (
            '{"world_clock":{"day":1e999,"minute_of_day":480}}'
        )
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "超出范围"):
            manager.import_world(path, "异常世界时钟")
        self.assertEqual(
            {row["world_id"] for row in self.db.list_worlds()}, original_world_ids
        )

    def test_world_import_rejects_malformed_event_participant_ids(self):
        wid = self.db.active_world()["world_id"]
        WorldStateManager(self.db).create_event(
            wid, {"summary": "参与者校验事件", "participants": []}
        )
        path = Path(self.tmp.name) / "invalid_event_participants.json"
        manager = BackupManager(self.db)
        manager.export_world(wid, path)
        original_world_ids = {row["world_id"] for row in self.db.list_worlds()}
        payload = json.loads(path.read_text(encoding="utf-8"))
        event = json.loads(payload["tables"]["world_events"][0]["event_json"])
        event["participants"] = [{"not": "an id"}]
        payload["tables"]["world_events"][0]["event_json"] = json.dumps(event, ensure_ascii=False)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "participants"):
            manager.import_world(path, "异常参与者数据")
        self.assertEqual(
            {row["world_id"] for row in self.db.list_worlds()}, original_world_ids
        )

    def test_world_export_import(self):
        first=self.db.list_worlds()[0]["world_id"]
        self.db.add_message(first,"user","导出测试")
        path=Path(self.tmp.name)/"world.json"
        manager=BackupManager(self.db); manager.export_world(first,path)
        imported=manager.import_world(path,"导入副本")
        self.assertEqual(self.db.world_message_count(imported),1)

    def test_world_export_import_remaps_memory_provenance_ids(self):
        first=self.db.list_worlds()[0]["world_id"]
        self.db.add_message(first,"user","这条消息用于记忆来源追溯")
        with self.db.connect() as c:
            message_id=c.execute(
                "SELECT message_id FROM chat_messages WHERE world_id=? ORDER BY created_at DESC LIMIT 1",(first,)
            ).fetchone()["message_id"]
        event_id=WorldStateManager(self.db).create_event(
            first,{"summary":"记忆来源事件","participants":[]}
        )
        with self.db.connect() as c:
            c.execute("""INSERT INTO memory_entries(
                memory_id,world_id,category,title,content,importance,pinned,tags_json,
                source_message_ids,source_event_ids,active,created_at,updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",(
                "mem_provenance_test",first,"important_event","来源追溯测试","记忆内容",8,0,"[]",
                json.dumps([message_id]),json.dumps([event_id]),1,"now","now"
            ))
        path=Path(self.tmp.name)/"world_provenance.json"
        manager=BackupManager(self.db)
        manager.export_world(first,path)
        imported=manager.import_world(path,"来源追溯导入副本")
        with self.db.connect() as c:
            memory=c.execute(
                "SELECT source_message_ids,source_event_ids FROM memory_entries WHERE world_id=?",(imported,)
            ).fetchone()
            imported_message_ids={r["message_id"] for r in c.execute(
                "SELECT message_id FROM chat_messages WHERE world_id=?",(imported,)
            ).fetchall()}
            imported_event_ids={r["event_id"] for r in c.execute(
                "SELECT event_id FROM world_events WHERE world_id=?",(imported,)
            ).fetchall()}
        saved_message_ids=json.loads(memory["source_message_ids"])
        saved_event_ids=json.loads(memory["source_event_ids"])
        self.assertEqual(len(saved_message_ids),1)
        self.assertEqual(len(saved_event_ids),1)
        self.assertNotEqual(saved_message_ids[0],message_id)
        self.assertNotEqual(saved_event_ids[0],event_id)
        self.assertIn(saved_message_ids[0],imported_message_ids)
        self.assertIn(saved_event_ids[0],imported_event_ids)

    def test_openai_compatible_client_formats_request(self):
        from unittest.mock import patch
        import io
        captured={}
        class Response:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def read(self): return b'{"choices":[{"message":{"content":"ok"}}]}'
        def fake_urlopen(req,timeout):
            captured["url"]=req.full_url; captured["payload"]=json.loads(req.data.decode("utf-8")); captured["auth"]=req.headers.get("Authorization")
            return Response()
        with patch("urllib.request.urlopen",fake_urlopen):
            result=OpenAICompatibleClient("https://example.test/v1/","secret").chat("demo",[{"role":"user","content":"hi"}],0.4,128)
        self.assertEqual(result,"ok")
        self.assertEqual(captured["url"],"https://example.test/v1/chat/completions")
        self.assertEqual(captured["payload"]["max_tokens"],128)
        self.assertEqual(captured["auth"],"Bearer secret")

    def test_local_api_root_is_normalized_and_lists_models(self):
        from unittest.mock import patch
        class Response:
            def __init__(self, body): self.body=body
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def read(self): return self.body
        captured={}
        def fake_urlopen(req,timeout):
            captured["url"]=req.full_url
            return Response(b'{"data":[{"id":"Qwen-local"},{"id":"another-model"}]}')
        with patch("urllib.request.urlopen",fake_urlopen):
            models=OpenAICompatibleClient("http://127.0.0.1:9931","",timeout=5).list_models()
        self.assertEqual(captured["url"],"http://127.0.0.1:9931/v1/models")
        self.assertEqual(models,["Qwen-local","another-model"])

    def test_local_api_root_chat_uses_v1_when_omitted(self):
        from unittest.mock import patch
        class Response:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def read(self): return b'{"choices":[{"message":{"content":"ok"}}]}'
        captured={}
        def fake_urlopen(req,timeout):
            captured["url"]=req.full_url
            return Response()
        with patch("urllib.request.urlopen",fake_urlopen):
            result=OpenAICompatibleClient("http://localhost:9931","").chat("local-model",[{"role":"user","content":"hi"}])
        self.assertEqual(result,"ok")
        self.assertEqual(captured["url"],"http://localhost:9931/v1/chat/completions")

    def test_manual_character_description_is_persistent_and_protected(self):
        wid=self.db.list_worlds()[0]["world_id"]
        manager=CharacterManager(self.db)
        cid=manager.create(wid,"简介测试角色",{"name":"简介测试角色","description":"手动写入的人物简介","source_priority":"manual"},{"affection":0})
        class FakeAPI:
            def chat(self,*args,**kwargs):
                import json
                return json.dumps({
                    "characters":[{"name":"简介测试角色","confidence":0.99,
                        "core":{"description":"AI试图覆盖的简介","age":"20"},"dynamic":{}}],
                    "world_state_patch":{},"events":[],"character_updates":[]
                },ensure_ascii=False)
        WorldAnalyzer(self.db,FakeAPI(),{"model_id":"fake"}).analyze(wid,"user: test")
        saved=next(x for x in manager.list_world(wid) if x["character_id"]==cid)
        self.assertEqual(saved["core"]["description"],"手动写入的人物简介")
        self.assertNotIn("age",saved["core"])

    def test_fixed_system_prompt_is_last_and_world_data_is_injected(self):
        messages=build_messages("WORLD_ID=only-this-world",[{"role":"user","content":"hello"}],"模型补充")
        system=messages[0]["content"]
        self.assertLess(system.index("模型补充"),system.index("你不是普通AI助手"))
        self.assertIn("WORLD_ID=only-this-world",system)
        self.assertEqual(messages[-1]["role"],"user")

    def test_model_config_crud(self):
        mid = self.db.save_model_config({
            "display_name": "测试模型", "base_url": "https://example.com/v1/",
            "model_id": "test-model", "is_default": True
        })
        cfg = self.db.get_model_config(mid)
        self.assertEqual(cfg["base_url"], "https://example.com/v1")
        self.assertTrue(cfg["is_default"])
        self.db.delete_model_config(mid)
        self.assertIsNone(self.db.get_model_config(mid))


    def test_world_import_drops_unmapped_cross_world_references(self):
        wid=self.db.active_world()["world_id"]
        character_id=CharacterManager(self.db).create(
            wid,"导入角色",{"name":"导入角色"},{"affection":0}
        )
        event_id=WorldStateManager(self.db).create_event(
            wid,{"summary":"导入事件","participants":[character_id]}
        )
        with self.db.connect() as c:
            c.execute(
                "INSERT INTO world_states(world_id,state_json,version,updated_at) VALUES(?,?,1,?)",
                (wid, json.dumps({}), "now"),
            )
            c.execute(
                "UPDATE world_events SET event_json=? WHERE world_id=? AND event_id=?",
                (json.dumps({"event_id":event_id,"participants":[character_id,"ghost_character"],
                    "state_changes":[{"character_id":"ghost_character","field":"affection","value":99}]}),
                 wid,event_id),
            )
            c.execute(
                "UPDATE world_states SET state_json=? WHERE world_id=?",
                (json.dumps({"active_events":[event_id,"ghost_event"],
                    "scene_participant_ids":[character_id,"ghost_character"]}),wid),
            )
            c.execute(
                """INSERT INTO character_relationship_history(
                    history_id,world_id,character_id,relationship_id,related_character_id,
                    field_name,old_value_json,new_value_json,source,created_at,source_event_ids_json
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                ("history_cross_world",wid,character_id,"ghost_relationship","ghost_character",
                 "strength","0","1","test","now",json.dumps([event_id,"ghost_event"])),
            )
        path=Path(self.tmp.name)/"world_cross_refs.json"
        manager=BackupManager(self.db)
        manager.export_world(wid,path)
        imported=manager.import_world(path,"跨世界引用测试")
        with self.db.connect() as c:
            imported_character=c.execute(
                "SELECT character_id FROM world_characters WHERE world_id=?",(imported,)
            ).fetchone()["character_id"]
            imported_event=c.execute(
                "SELECT event_id,event_json FROM world_events WHERE world_id=?",(imported,)
            ).fetchone()
            imported_state=json.loads(c.execute(
                "SELECT state_json FROM world_states WHERE world_id=?",(imported,)
            ).fetchone()["state_json"])
            history=c.execute(
                "SELECT relationship_id,related_character_id,source_event_ids_json "
                "FROM character_relationship_history WHERE world_id=?",(imported,)
            ).fetchone()
        event=json.loads(imported_event["event_json"])
        self.assertEqual(event["participants"],[imported_character])
        self.assertNotIn("character_id",event["state_changes"][0])
        self.assertEqual(imported_state["active_events"],[imported_event["event_id"]])
        self.assertEqual(imported_state["scene_participant_ids"],[imported_character])
        self.assertIsNone(history["relationship_id"])
        self.assertIsNone(history["related_character_id"])
        self.assertEqual(json.loads(history["source_event_ids_json"]),[imported_event["event_id"]])

if __name__ == "__main__":
    unittest.main()
