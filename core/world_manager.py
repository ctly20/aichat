import json
import uuid
from core.database import now_iso

class WorldStateManager:
    def __init__(self, db): self.db=db

    def get_state(self, world_id):
        with self.db.connect() as c:
            row=c.execute("SELECT state_json,version FROM world_states WHERE world_id=?",(world_id,)).fetchone()
        if not row:
            return {
                "current_time":"未知", "current_location":"未知", "current_scene":"初始场景",
                "active_factions":[], "active_events":[], "unresolved_hooks":[]
            }
        try:
            state = json.loads(row["state_json"])
        except (TypeError, ValueError) as exc:
            raise ValueError("当前世界状态数据损坏，已阻止覆盖原始数据。") from exc
        if not isinstance(state, dict):
            raise ValueError("当前世界状态格式无效，已阻止覆盖原始数据。")
        return state

    def save_state(self, world_id, state):
        payload=json.dumps(state,ensure_ascii=False)
        with self.db.connect() as c:
            c.execute("""INSERT INTO world_states(world_id,state_json,version,updated_at)
                VALUES(?,?,1,?) ON CONFLICT(world_id) DO UPDATE SET
                state_json=excluded.state_json,version=world_states.version+1,updated_at=excluded.updated_at""",
                (world_id,payload,now_iso()))

    def create_event(self, world_id, event):
        if not isinstance(event, dict):
            raise ValueError("剧情事件必须是对象")
        event_id=event.get("event_id") or "event_"+uuid.uuid4().hex[:12]
        payload=dict(event); payload["event_id"]=event_id
        participants = payload.get("participants", [])
        if not isinstance(participants, (list, tuple, set)):
            participants = []
        participants = [cid for cid in participants if isinstance(cid, str) and cid]
        payload["participants"] = participants
        with self.db.connect() as c:
            c.execute("INSERT INTO world_events(event_id,world_id,event_json,compressed,created_at) VALUES(?,?,?,?,?)",
                      (event_id,world_id,json.dumps(payload,ensure_ascii=False),0,now_iso()))
            for cid in set(participants):
                exists=c.execute("SELECT 1 FROM world_characters WHERE world_id=? AND character_id=?",(world_id,cid)).fetchone()
                if exists:
                    c.execute("INSERT OR IGNORE INTO character_events(world_id,character_id,event_id) VALUES(?,?,?)",
                              (world_id,cid,event_id))
        return event_id

    def list_events(self, world_id, limit=200, include_compressed=True):
        sql="SELECT event_json FROM world_events WHERE world_id=?"
        args=[world_id]
        if not include_compressed: sql+=" AND compressed=0"
        sql+=" ORDER BY created_at DESC LIMIT ?"; args.append(max(1, min(1000, int(limit))))
        with self.db.connect() as c:
            rows=c.execute(sql,args).fetchall()
        events = []
        for row in reversed(rows):
            try:
                event = json.loads(row["event_json"])
            except (TypeError, ValueError):
                continue
            if isinstance(event, dict):
                events.append(event)
        return events
