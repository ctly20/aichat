import os
import json
import sqlite3
import uuid
from pathlib import Path
from datetime import datetime, timezone

APP_DIR = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "WorldSystem"
DB_PATH = APP_DIR / "worldsystem.db"

def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

class ClosingConnection(sqlite3.Connection):
    """SQLite context manager that commits/rolls back and always closes the handle."""
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()

class Database:
    def __init__(self, path=None):
        self.path = Path(path) if path else DB_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def connect(self):
        conn = sqlite3.connect(self.path, factory=ClosingConnection)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_schema(self):
        with self.connect() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS worlds (
                world_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS chat_sessions (
                session_id TEXT PRIMARY KEY,
                world_id TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '主要对话',
                created_at TEXT NOT NULL,
                FOREIGN KEY(world_id) REFERENCES worlds(world_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS chat_messages (
                message_id TEXT PRIMARY KEY,
                world_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user','system')),
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(world_id) REFERENCES worlds(world_id) ON DELETE CASCADE,
                FOREIGN KEY(session_id) REFERENCES chat_sessions(session_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_messages_world_session
                ON chat_messages(world_id, session_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_sessions_world
                ON chat_sessions(world_id);
            CREATE TABLE IF NOT EXISTS model_configs (
                model_config_id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                provider TEXT NOT NULL DEFAULT 'openai_compatible',
                base_url TEXT NOT NULL,
                model_id TEXT NOT NULL,
                api_key_encrypted BLOB,
                enabled INTEGER NOT NULL DEFAULT 1,
                is_default INTEGER NOT NULL DEFAULT 0,
                temperature REAL NOT NULL DEFAULT 0.8,
                max_output_tokens INTEGER NOT NULL DEFAULT 2048,
                context_window INTEGER NOT NULL DEFAULT 8192,
                system_prompt TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS global_settings (
                setting_key TEXT PRIMARY KEY,
                setting_value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS characters (
                character_id TEXT PRIMARY KEY,
                canonical_name TEXT NOT NULL,
                core_json TEXT NOT NULL DEFAULT '{}',
                core_version INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS world_characters (
                world_id TEXT NOT NULL,
                character_id TEXT NOT NULL,
                core_json TEXT NOT NULL DEFAULT '{}',
                dynamic_json TEXT NOT NULL DEFAULT '{}',
                active INTEGER NOT NULL DEFAULT 1,
                ignored INTEGER NOT NULL DEFAULT 0,
                confidence REAL NOT NULL DEFAULT 1.0,
                last_seen TEXT,
                PRIMARY KEY(world_id, character_id),
                FOREIGN KEY(world_id) REFERENCES worlds(world_id) ON DELETE CASCADE,
                FOREIGN KEY(character_id) REFERENCES characters(character_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS character_relationships (
                relationship_id TEXT PRIMARY KEY,
                world_id TEXT NOT NULL,
                from_character_id TEXT NOT NULL,
                to_character_id TEXT NOT NULL,
                relation_type TEXT NOT NULL DEFAULT '认识',
                description TEXT NOT NULL DEFAULT '',
                strength INTEGER NOT NULL DEFAULT 0 CHECK(strength BETWEEN -100 AND 100),
                status TEXT NOT NULL DEFAULT 'active',
                source TEXT NOT NULL DEFAULT 'manual',
                updated_at TEXT NOT NULL,
                UNIQUE(world_id,from_character_id,to_character_id,relation_type),
                FOREIGN KEY(world_id) REFERENCES worlds(world_id) ON DELETE CASCADE,
                FOREIGN KEY(world_id,from_character_id) REFERENCES world_characters(world_id,character_id) ON DELETE CASCADE,
                FOREIGN KEY(world_id,to_character_id) REFERENCES world_characters(world_id,character_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_character_relationships_world
                ON character_relationships(world_id,from_character_id,to_character_id);
            CREATE TABLE IF NOT EXISTS character_relationship_history (
                history_id TEXT PRIMARY KEY,
                world_id TEXT NOT NULL,
                character_id TEXT,
                relationship_id TEXT,
                related_character_id TEXT,
                field_name TEXT NOT NULL,
                old_value_json TEXT NOT NULL DEFAULT 'null',
                new_value_json TEXT NOT NULL DEFAULT 'null',
                source TEXT NOT NULL DEFAULT 'auto',
                created_at TEXT NOT NULL,
                FOREIGN KEY(world_id) REFERENCES worlds(world_id) ON DELETE CASCADE,
                FOREIGN KEY(world_id,character_id) REFERENCES world_characters(world_id,character_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_character_relationship_history_world
                ON character_relationship_history(world_id,character_id,created_at);
            CREATE TABLE IF NOT EXISTS character_cognition (
                world_id TEXT NOT NULL,
                observer_character_id TEXT NOT NULL,
                target_character_id TEXT NOT NULL,
                awareness TEXT NOT NULL DEFAULT 'unknown'
                    CHECK(awareness IN ('unknown','heard_of','met','acquainted')),
                impression TEXT NOT NULL DEFAULT '',
                facts_json TEXT NOT NULL DEFAULT '[]',
                beliefs_json TEXT NOT NULL DEFAULT '[]',
                source TEXT NOT NULL DEFAULT 'auto',
                confidence REAL NOT NULL DEFAULT 0.0 CHECK(confidence BETWEEN 0 AND 1),
                source_event_ids_json TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL,
                PRIMARY KEY(world_id,observer_character_id,target_character_id),
                FOREIGN KEY(world_id) REFERENCES worlds(world_id) ON DELETE CASCADE,
                FOREIGN KEY(world_id,observer_character_id) REFERENCES world_characters(world_id,character_id) ON DELETE CASCADE,
                FOREIGN KEY(world_id,target_character_id) REFERENCES world_characters(world_id,character_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_character_cognition_observer
                ON character_cognition(world_id,observer_character_id,target_character_id);
            CREATE TABLE IF NOT EXISTS world_lore (
                lore_id TEXT PRIMARY KEY,
                world_id TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                rule_type TEXT NOT NULL CHECK(rule_type IN ('hard','soft')),
                learning_status TEXT NOT NULL DEFAULT 'pending',
                word_count INTEGER NOT NULL DEFAULT 0,
                priority INTEGER NOT NULL DEFAULT 50,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(world_id) REFERENCES worlds(world_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_lore_world_status ON world_lore(world_id,learning_status);
            CREATE TABLE IF NOT EXISTS world_states (
                world_id TEXT PRIMARY KEY,
                state_json TEXT NOT NULL DEFAULT '{}',
                version INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(world_id) REFERENCES worlds(world_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS world_events (
                event_id TEXT PRIMARY KEY,
                world_id TEXT NOT NULL,
                event_json TEXT NOT NULL,
                compressed INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY(world_id) REFERENCES worlds(world_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_events_world ON world_events(world_id,created_at);
            CREATE TABLE IF NOT EXISTS character_events (
                world_id TEXT NOT NULL,
                character_id TEXT NOT NULL,
                event_id TEXT NOT NULL,
                PRIMARY KEY(world_id,character_id,event_id),
                FOREIGN KEY(world_id,character_id) REFERENCES world_characters(world_id,character_id) ON DELETE CASCADE,
                FOREIGN KEY(event_id) REFERENCES world_events(event_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS plugins (
                plugin_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                plugin_type TEXT NOT NULL,
                definition_json TEXT NOT NULL DEFAULT '{}',
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS plugin_profiles (
                profile_id TEXT PRIMARY KEY,
                plugin_id TEXT NOT NULL,
                character_name TEXT NOT NULL,
                profile_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(plugin_id) REFERENCES plugins(plugin_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS world_plugin_instances (
                world_id TEXT NOT NULL,
                plugin_id TEXT NOT NULL,
                character_id TEXT NOT NULL,
                active_profile TEXT NOT NULL DEFAULT '',
                state_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(world_id,plugin_id,character_id),
                FOREIGN KEY(world_id) REFERENCES worlds(world_id) ON DELETE CASCADE,
                FOREIGN KEY(plugin_id) REFERENCES plugins(plugin_id) ON DELETE CASCADE,
                FOREIGN KEY(character_id) REFERENCES characters(character_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS memory_snapshots (
                snapshot_id TEXT PRIMARY KEY,
                world_id TEXT NOT NULL,
                snapshot_json TEXT NOT NULL,
                source TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(world_id) REFERENCES worlds(world_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS memory_summaries (
                summary_id TEXT PRIMARY KEY,
                world_id TEXT NOT NULL,
                summary_json TEXT NOT NULL,
                source_event_ids TEXT NOT NULL DEFAULT '[]',
                version INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                FOREIGN KEY(world_id) REFERENCES worlds(world_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS memory_entries (
                memory_id TEXT PRIMARY KEY,
                world_id TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'event',
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                importance INTEGER NOT NULL DEFAULT 5 CHECK(importance BETWEEN 1 AND 10),
                pinned INTEGER NOT NULL DEFAULT 0,
                tags_json TEXT NOT NULL DEFAULT '[]',
                source_message_ids TEXT NOT NULL DEFAULT '[]',
                source_event_ids TEXT NOT NULL DEFAULT '[]',
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(world_id) REFERENCES worlds(world_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_memory_entries_world_active
                ON memory_entries(world_id, active, pinned, importance, updated_at);
            CREATE TABLE IF NOT EXISTS compression_jobs (
                job_id TEXT PRIMARY KEY,
                world_id TEXT NOT NULL,
                status TEXT NOT NULL,
                preview_json TEXT,
                before_snapshot_id TEXT,
                after_snapshot_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(world_id) REFERENCES worlds(world_id) ON DELETE CASCADE
            );
            """)
            history_columns = {r["name"] for r in c.execute("PRAGMA table_info(character_relationship_history)").fetchall()}
            if "source_event_ids_json" not in history_columns:
                c.execute("ALTER TABLE character_relationship_history ADD COLUMN source_event_ids_json TEXT NOT NULL DEFAULT '[]'")
            if "related_character_id" not in history_columns:
                c.execute("ALTER TABLE character_relationship_history ADD COLUMN related_character_id TEXT")
            # Backfill the opposite endpoint for historical entries whose relationship still exists.
            c.execute("""UPDATE character_relationship_history
                SET related_character_id=(
                    SELECT r.to_character_id FROM character_relationships r
                    WHERE r.world_id=character_relationship_history.world_id
                      AND r.relationship_id=character_relationship_history.relationship_id
                )
                WHERE related_character_id IS NULL AND relationship_id IS NOT NULL""")
            c.execute("CREATE INDEX IF NOT EXISTS idx_relationship_history_related ON character_relationship_history(world_id,related_character_id,created_at)")
            wc_columns = {r["name"] for r in c.execute("PRAGMA table_info(world_characters)").fetchall()}
            if "core_json" not in wc_columns:
                c.execute("ALTER TABLE world_characters ADD COLUMN core_json TEXT NOT NULL DEFAULT '{}'")
                # Migrate any legacy core profile into each world's own profile snapshot.
                c.execute("UPDATE world_characters SET core_json=(SELECT core_json FROM characters WHERE characters.character_id=world_characters.character_id)")
            row = c.execute("SELECT COUNT(*) AS n FROM worlds").fetchone()
            if row["n"] == 0:
                self.create_world("世界一", conn=c, activate=True)
            else:
                active = c.execute("SELECT world_id FROM worlds WHERE is_active=1 LIMIT 1").fetchone()
                if not active:
                    first = c.execute("SELECT world_id FROM worlds ORDER BY created_at LIMIT 1").fetchone()
                    c.execute("UPDATE worlds SET is_active=1 WHERE world_id=?", (first["world_id"],))

    def create_world(self, name, conn=None, activate=True, source_world_id=None):
        own = conn is None
        c = conn or self.connect()
        try:
            wid = "world_" + uuid.uuid4().hex[:12]
            now = now_iso()
            if activate:
                c.execute("UPDATE worlds SET is_active=0")
            c.execute(
                "INSERT INTO worlds(world_id,name,created_at,updated_at,is_active) VALUES(?,?,?,?,?)",
                (wid, name, now, now, 1 if activate else 0)
            )
            sid = "session_" + uuid.uuid4().hex[:12]
            c.execute(
                "INSERT INTO chat_sessions(session_id,world_id,title,created_at) VALUES(?,?,?,?)",
                (sid, wid, "主要对话", now)
            )
            if source_world_id:
                source_exists=c.execute("SELECT 1 FROM worlds WHERE world_id=?",(source_world_id,)).fetchone()
                if not source_exists: raise ValueError("复制来源世界不存在")
                # 新世界继承已学习世界规则，但不复制聊天、事件、世界状态或人物动态。
                lore_rows=c.execute("SELECT lore_id,title,content,rule_type,learning_status,word_count,priority,created_at,updated_at FROM world_lore WHERE world_id=?",(source_world_id,)).fetchall()
                for lore in lore_rows:
                    c.execute("INSERT INTO world_lore(lore_id,world_id,title,content,rule_type,learning_status,word_count,priority,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                              ("lore_"+uuid.uuid4().hex[:12],wid,lore["title"],lore["content"],lore["rule_type"],lore["learning_status"],lore["word_count"],lore["priority"],now,now))
                char_rows=c.execute("SELECT character_id,core_json FROM world_characters WHERE world_id=? AND ignored=0",(source_world_id,)).fetchall()
                for char in char_rows:
                    reset={"affection":0,"opinion_of_player":"未知","relationship_progress":"未建立","current_state":"正常","injuries":[],"inventory":[],"recent_experiences":[]}
                    c.execute("INSERT INTO world_characters(world_id,character_id,core_json,dynamic_json,active,ignored,confidence,last_seen) VALUES(?,?,?,?,0,0,1.0,?)",
                              (wid,char["character_id"],char["core_json"],json.dumps(reset,ensure_ascii=False),now))
                plugin_rows=c.execute("SELECT wpi.plugin_id,wpi.character_id,p.definition_json FROM world_plugin_instances wpi JOIN plugins p ON p.plugin_id=wpi.plugin_id WHERE wpi.world_id=?",(source_world_id,)).fetchall()
                for plugin in plugin_rows:
                    definition=json.loads(plugin["definition_json"]); profiles=definition.get("personality_profiles",[])
                    default_profile="中好感" if "中好感" in profiles else (profiles[0] if profiles else "默认")
                    state={"active_profile":default_profile,"affection":0,"opinion_of_player":"未知","relationship_progress":"未建立"}
                    c.execute("INSERT INTO world_plugin_instances(world_id,plugin_id,character_id,active_profile,state_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                              (wid,plugin["plugin_id"],plugin["character_id"],default_profile,json.dumps(state,ensure_ascii=False),now,now))
                    dyn_row=c.execute("SELECT dynamic_json FROM world_characters WHERE world_id=? AND character_id=?",(wid,plugin["character_id"])).fetchone()
                    if dyn_row:
                        dynamic=json.loads(dyn_row["dynamic_json"]); dynamic["current_personality_stage"]=default_profile
                        c.execute("UPDATE world_characters SET dynamic_json=? WHERE world_id=? AND character_id=?",(json.dumps(dynamic,ensure_ascii=False),wid,plugin["character_id"]))
            if own:
                c.commit()
            return wid
        finally:
            if own:
                c.close()

    def list_worlds(self):
        with self.connect() as c:
            return c.execute(
                "SELECT world_id,name,created_at,is_active FROM worlds ORDER BY created_at"
            ).fetchall()

    def active_world(self):
        with self.connect() as c:
            row = c.execute(
                "SELECT world_id,name FROM worlds WHERE is_active=1 LIMIT 1"
            ).fetchone()
            return dict(row) if row else None

    def switch_world(self, world_id):
        with self.connect() as c:
            exists = c.execute("SELECT 1 FROM worlds WHERE world_id=?", (world_id,)).fetchone()
            if not exists:
                raise ValueError("目标世界不存在")
            c.execute("UPDATE worlds SET is_active=0")
            c.execute("UPDATE worlds SET is_active=1, updated_at=? WHERE world_id=?",
                      (now_iso(), world_id))

    def rename_world(self, world_id, name):
        name = name.strip()
        if not name:
            raise ValueError("世界名称不能为空")
        with self.connect() as c:
            cur = c.execute("UPDATE worlds SET name=?,updated_at=? WHERE world_id=?",
                            (name, now_iso(), world_id))
            if cur.rowcount != 1:
                raise ValueError("世界不存在")

    def active_session_id(self, world_id):
        # The world_id predicate is mandatory; never select a session globally.
        with self.connect() as c:
            row = c.execute(
                "SELECT session_id FROM chat_sessions WHERE world_id=? ORDER BY created_at LIMIT 1",
                (world_id,)
            ).fetchone()
            return row["session_id"] if row else None

    def add_message(self, world_id, role, content):
        session_id = self.active_session_id(world_id)
        if not session_id:
            raise ValueError("当前世界没有可用对话")
        mid = "msg_" + uuid.uuid4().hex[:12]
        with self.connect() as c:
            # Verify the session belongs to the same world before writing.
            valid = c.execute(
                "SELECT 1 FROM chat_sessions WHERE session_id=? AND world_id=?",
                (session_id, world_id)
            ).fetchone()
            if not valid:
                raise ValueError("世界与会话不匹配，已阻止写入")
            c.execute(
                "INSERT INTO chat_messages(message_id,world_id,session_id,role,content,created_at) VALUES(?,?,?,?,?,?)",
                (mid, world_id, session_id, role, content, now_iso())
            )

    def get_messages(self, world_id, limit=500):
        with self.connect() as c:
            rows = c.execute(
                """SELECT role,content,created_at FROM chat_messages
                   WHERE world_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?""",
                (world_id, limit)
            ).fetchall()
            return list(reversed(rows))

    def save_model_config(self, config):
        """保存 OpenAI 兼容模型配置。密钥由上层 SecretStore 存入系统凭据库。"""
        if not config.get("display_name") or not config.get("base_url") or not config.get("model_id"):
            raise ValueError("显示名称、Base URL 和模型 ID 均为必填项")
        context_window=int(config.get("context_window",8192)); max_output=int(config.get("max_output_tokens",2048))
        temperature=float(config.get("temperature",0.8))
        if context_window<1024 or max_output<1 or max_output>=context_window: raise ValueError("模型上下文窗口或最大输出长度不合理")
        if not 0<=temperature<=2: raise ValueError("温度必须在 0 到 2 之间")
        mid = config.get("model_config_id") or ("model_" + uuid.uuid4().hex[:12])
        now = now_iso()
        with self.connect() as c:
            if config.get("is_default"):
                c.execute("UPDATE model_configs SET is_default=0")
            c.execute("""INSERT INTO model_configs(
                model_config_id,display_name,provider,base_url,model_id,api_key_encrypted,
                enabled,is_default,temperature,max_output_tokens,context_window,system_prompt,
                created_at,updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(model_config_id) DO UPDATE SET
                display_name=excluded.display_name, provider=excluded.provider,
                base_url=excluded.base_url, model_id=excluded.model_id,
                api_key_encrypted=COALESCE(excluded.api_key_encrypted, model_configs.api_key_encrypted),
                enabled=excluded.enabled, is_default=excluded.is_default,
                temperature=excluded.temperature, max_output_tokens=excluded.max_output_tokens,
                context_window=excluded.context_window, system_prompt=excluded.system_prompt,
                updated_at=excluded.updated_at""",
                (mid, config["display_name"], config.get("provider", "openai_compatible"),
                 config["base_url"].rstrip("/"), config["model_id"], config.get("api_key_encrypted"),
                 int(config.get("enabled", True)), int(config.get("is_default", False)),
                 float(config.get("temperature", 0.8)), int(config.get("max_output_tokens", 2048)),
                 int(config.get("context_window", 8192)), config.get("system_prompt", ""),
                 config.get("created_at", now), now))
        return mid

    def list_model_configs(self, include_secrets=False):
        with self.connect() as c:
            rows = c.execute("SELECT * FROM model_configs ORDER BY is_default DESC, display_name").fetchall()
            result = [dict(r) for r in rows]
        if not include_secrets:
            for item in result:
                item.pop("api_key_encrypted", None)
        return result

    def get_model_config(self, model_config_id, include_secret=False):
        with self.connect() as c:
            row = c.execute("SELECT * FROM model_configs WHERE model_config_id=?", (model_config_id,)).fetchone()
            if not row:
                return None
            item = dict(row)
        if not include_secret:
            item.pop("api_key_encrypted", None)
        return item

    def delete_model_config(self, model_config_id):
        with self.connect() as c:
            c.execute("DELETE FROM model_configs WHERE model_config_id=?", (model_config_id,))

    def set_default_model(self, model_config_id):
        with self.connect() as c:
            valid = c.execute("SELECT enabled FROM model_configs WHERE model_config_id=?", (model_config_id,)).fetchone()
            if not valid or not valid["enabled"]:
                raise ValueError("模型不存在或尚未启用")
            c.execute("UPDATE model_configs SET is_default=0")
            c.execute("UPDATE model_configs SET is_default=1,updated_at=? WHERE model_config_id=?",
                      (now_iso(), model_config_id))

    def set_setting(self, key, value):
        with self.connect() as c:
            c.execute("""INSERT INTO global_settings(setting_key,setting_value,updated_at)
                VALUES(?,?,?) ON CONFLICT(setting_key) DO UPDATE SET
                setting_value=excluded.setting_value,updated_at=excluded.updated_at""",
                (key, str(value), now_iso()))

    def get_setting(self, key, default=None):
        with self.connect() as c:
            row = c.execute("SELECT setting_value FROM global_settings WHERE setting_key=?", (key,)).fetchone()
            return row["setting_value"] if row else default

    def world_message_count(self, world_id):
        with self.connect() as c:
            row = c.execute(
                "SELECT COUNT(*) AS n FROM chat_messages WHERE world_id=?",
                (world_id,)
            ).fetchone()
            return row["n"]
