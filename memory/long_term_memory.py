"""Structured, world-scoped long-term memories with safe extraction and retrieval."""
import json
import re
import uuid
from core.database import now_iso
from ai.json_utils import parse_json_object

MEMORY_EXTRACTION_PROMPT = """你是角色扮演世界的长期记忆整理器。只从本轮对话中提取已经明确发生、未来剧情可能需要记住的信息。
只记录有持续价值的内容：重大事件与因果、承诺/约定、秘密与已知线索、人物关系转折、玩家明确偏好、重要物品归属、长期目标和未完成事项。
不要记录普通寒暄、重复内容、短暂动作、推测或模型自己编造的内容。区分事实与未知；不要把角色猜测写成事实。
每条记忆应独立、简洁、可检索，避免把多个无关事实合并。importance 1-10；重要剧情转折/永久设定通常 8-10；普通但有后续价值的经历 4-7。
category 只能是 event, relationship, promise, secret, clue, preference, goal, item, world_fact。
最多输出 5 条；没有值得长期保存的内容时 memories 返回空数组。
严格输出 JSON：{"memories":[{"category":"event","title":"简短标题","content":"明确事实与必要背景","importance":8,"tags":["人物名","地点"],"pinned":false}]}
不得输出 JSON 以外内容。"""

def _tokens(value):
    text = str(value or "").casefold()
    words = re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]", text)
    return set(words)

class LongTermMemory:
    CATEGORIES = {"event", "relationship", "promise", "secret", "clue", "preference", "goal", "item", "world_fact"}

    def __init__(self, db):
        self.db = db

    def add(self, world_id, title, content, category="event", importance=5,
            pinned=False, tags=None, source_message_ids=None, source_event_ids=None):
        title = str(title or "").strip()
        content = str(content or "").strip()
        category = category if category in self.CATEGORIES else "event"
        if not title or not content:
            raise ValueError("记忆标题和内容不能为空")
        importance = max(1, min(10, int(importance)))
        tags = [str(x).strip() for x in (tags or []) if str(x).strip()]
        now = now_iso()
        with self.db.connect() as c:
            exists = c.execute(
                "SELECT memory_id FROM memory_entries WHERE world_id=? AND category=? AND title=? AND content=?",
                (world_id, category, title, content)
            ).fetchone()
            if exists:
                c.execute(
                    "UPDATE memory_entries SET importance=MAX(importance,?),pinned=MAX(pinned,?),active=1,updated_at=? WHERE memory_id=?",
                    (importance, int(bool(pinned)), now, exists["memory_id"])
                )
                return exists["memory_id"]
            memory_id = "mem_" + uuid.uuid4().hex[:12]
            c.execute("""INSERT INTO memory_entries
                (memory_id,world_id,category,title,content,importance,pinned,tags_json,
                 source_message_ids,source_event_ids,active,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,1,?,?)""",
                (memory_id, world_id, category, title, content, importance, int(bool(pinned)),
                 json.dumps(tags, ensure_ascii=False),
                 json.dumps(source_message_ids or [], ensure_ascii=False),
                 json.dumps(source_event_ids or [], ensure_ascii=False), now, now))
            return memory_id

    def update(self, world_id, memory_id, **changes):
        allowed = {"category", "title", "content", "importance", "pinned", "tags", "active"}
        values = {k: v for k, v in changes.items() if k in allowed}
        if not values:
            return False
        if "category" in values and values["category"] not in self.CATEGORIES:
            values["category"] = "event"
        if "title" in values: values["title"] = str(values["title"]).strip()
        if "content" in values: values["content"] = str(values["content"]).strip()
        if "importance" in values: values["importance"] = max(1, min(10, int(values["importance"])))
        if "pinned" in values or "active" in values:
            for key in ("pinned", "active"):
                if key in values: values[key] = int(bool(values[key]))
        if "tags" in values:
            values["tags_json"] = json.dumps(values.pop("tags"), ensure_ascii=False)
        values["updated_at"] = now_iso()
        assignments = ",".join(f"{k}=?" for k in values)
        with self.db.connect() as c:
            cur = c.execute(f"UPDATE memory_entries SET {assignments} WHERE world_id=? AND memory_id=?",
                            [*values.values(), world_id, memory_id])
            return cur.rowcount > 0

    def delete(self, world_id, memory_id):
        with self.db.connect() as c:
            cur = c.execute("DELETE FROM memory_entries WHERE world_id=? AND memory_id=?", (world_id, memory_id))
            return cur.rowcount > 0

    def list(self, world_id, include_archived=False, query=""):
        sql = "SELECT * FROM memory_entries WHERE world_id=?"
        args = [world_id]
        if not include_archived:
            sql += " AND active=1"
        if query.strip():
            sql += " AND (title LIKE ? OR content LIKE ? OR tags_json LIKE ?)"
            term = "%" + query.strip() + "%"
            args.extend([term, term, term])
        sql += " ORDER BY pinned DESC, importance DESC, updated_at DESC"
        with self.db.connect() as c:
            rows = [dict(r) for r in c.execute(sql, args).fetchall()]
        for row in rows:
            row["tags"] = json.loads(row.pop("tags_json") or "[]")
            row["source_message_ids"] = json.loads(row.pop("source_message_ids") or "[]")
            row["source_event_ids"] = json.loads(row.pop("source_event_ids") or "[]")
            row["pinned"] = bool(row["pinned"])
            row["active"] = bool(row["active"])
        return rows

    def retrieve(self, world_id, query="", limit=12, max_chars=6000):
        memories = self.list(world_id)
        query_tokens = _tokens(query)
        scored = []
        for item in memories:
            text = " ".join([item["title"], item["content"], *item["tags"]])
            tokens = _tokens(text)
            overlap = len(query_tokens & tokens) / max(1, len(query_tokens))
            score = (100 if item["pinned"] else 0) + item["importance"] * 5 + overlap * 35
            scored.append((score, item))
        scored.sort(key=lambda pair: (-pair[0], pair[1]["created_at"]))
        selected = []
        used = 0
        # Pinned memories are always considered first; all other memories are relevance ranked.
        for _, item in scored:
            line = f"[{item['category']}|重要度{item['importance']}] {item['title']}：{item['content']}"
            if len(selected) >= limit or used + len(line) > max_chars:
                continue
            selected.append(line)
            used += len(line)
        return selected

    def extract_from_turn(self, api_client, model_config, world_id, dialogue):
        payload = json.dumps({"world_id": world_id, "current_turn_dialogue": dialogue}, ensure_ascii=False)
        raw = api_client.chat(model_config["model_id"], [
            {"role": "system", "content": MEMORY_EXTRACTION_PROMPT},
            {"role": "user", "content": payload}
        ], temperature=0, max_tokens=min(1200, model_config.get("max_output_tokens", 2048)))
        data = parse_json_object(raw)
        items = data.get("memories")
        if not isinstance(items, list):
            raise ValueError("长期记忆提取结果格式无效")
        saved = []
        for item in items[:5]:
            if not isinstance(item, dict):
                continue
            title, body = str(item.get("title") or "").strip(), str(item.get("content") or "").strip()
            if not title or not body:
                continue
            try:
                importance = int(item.get("importance", 5))
            except (TypeError, ValueError):
                importance = 5
            saved.append(self.add(world_id, title, body, item.get("category", "event"),
                                  importance, item.get("pinned", False), item.get("tags", [])))
        return saved
