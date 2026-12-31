"""Structured, world-scoped long-term memories with safe extraction and retrieval."""

import json
import re
import uuid
from datetime import datetime, timezone

from core.database import now_iso
from ai.json_utils import parse_json_object


MEMORY_EXTRACTION_PROMPT = """你是角色扮演世界的长期记忆整理器。只从本轮对话中提取已经明确发生、未来剧情可能需要记住的信息。
只记录有持续价值的内容：重大事件与因果、承诺/约定、秘密与已知线索、人物关系转折、玩家明确偏好、重要物品归属、长期目标和未完成事项。
不要记录普通寒暄、重复内容、短暂动作、推测或模型自己编造的内容。
必须区分三种状态：已确认事实、人物主观认知/传闻、尚未证实的推测。内容中明确标注“已确认”“某角色认为/声称”或“尚未证实”，不得把后两者升级成客观事实。
每条记忆应独立、简洁、可检索，避免把多个无关事实合并。importance 1-10；重要剧情转折/永久设定通常 8-10；普通但有后续价值的经历 4-7。
category 只能是 event, relationship, promise, secret, clue, preference, goal, item, world_fact。
最多输出 5 条；没有值得长期保存的内容时 memories 返回空数组。
严格输出 JSON：{"memories":[{"category":"event","title":"简短标题","content":"明确事实与必要背景，并标注事实状态","importance":8,"tags":["人物名","地点"],"pinned":false}]}
不得输出 JSON 以外内容。"""


def _tokens(value):
    text = str(value or "").casefold()
    words = set(re.findall(r"[a-z0-9_]+", text))
    cjk = re.findall(r"[\u3400-\u9fff]", text)
    words.update(cjk)
    words.update("".join(cjk[i:i + 2]) for i in range(max(0, len(cjk) - 1)))
    return words


def _recency_bonus(timestamp):
    try:
        value = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        age_days = max(0.0, (datetime.now(timezone.utc) - value).total_seconds() / 86400)
        return max(0.0, 10.0 - age_days / 30.0)
    except (TypeError, ValueError):
        return 0.0


class LongTermMemory:
    CATEGORIES = {
        "event", "relationship", "promise", "secret", "clue",
        "preference", "goal", "item", "world_fact",
    }

    def __init__(self, db):
        self.db = db

    @staticmethod
    def _normalize_string_list(value, field_name, max_items=100, max_length=200):
        if value is None:
            return []
        if not isinstance(value, (list, tuple, set)):
            raise ValueError(f"{field_name} 必须是字符串数组")
        result = []
        for item in list(value)[:max_items]:
            if not isinstance(item, str):
                raise ValueError(f"{field_name} 只能包含文本")
            clean = item.strip()[:max_length]
            if clean and clean not in result:
                result.append(clean)
        return result

    @staticmethod
    def _decode_string_list(raw):
        try:
            value = json.loads(raw or "[]")
        except (TypeError, ValueError):
            return []
        if not isinstance(value, list):
            return []
        return [item for item in value if isinstance(item, str)]


    def add(
        self, world_id, title, content, category="event", importance=5,
        pinned=False, tags=None, source_message_ids=None, source_event_ids=None,
    ):
        title = str(title or "").strip()
        content = str(content or "").strip()
        category = category if isinstance(category, str) and category in self.CATEGORIES else "event"
        if not title or not content:
            raise ValueError("记忆标题和内容不能为空")
        importance = max(1, min(10, int(importance)))
        tags = self._normalize_string_list(tags, "记忆标签", max_items=30, max_length=80)
        source_message_ids = self._normalize_string_list(source_message_ids, "来源消息", max_items=500, max_length=128)
        source_event_ids = self._normalize_string_list(source_event_ids, "来源事件", max_items=500, max_length=128)
        now = now_iso()
        with self.db.connect() as c:
            exists = c.execute(
                """SELECT memory_id FROM memory_entries
                WHERE world_id=? AND category=? AND title=? AND content=?""",
                (world_id, category, title, content),
            ).fetchone()
            if exists:
                existing_row = c.execute(
                    "SELECT tags_json,source_message_ids,source_event_ids FROM memory_entries WHERE memory_id=?",
                    (exists["memory_id"],),
                ).fetchone()
                merged_tags = list(dict.fromkeys(
                    self._decode_string_list(existing_row["tags_json"]) + tags
                ))[:30]
                merged_messages = list(dict.fromkeys(
                    self._decode_string_list(existing_row["source_message_ids"]) + source_message_ids
                ))[-500:]
                merged_events = list(dict.fromkeys(
                    self._decode_string_list(existing_row["source_event_ids"]) + source_event_ids
                ))[-500:]
                c.execute(
                    """UPDATE memory_entries
                    SET importance=MAX(importance,?),pinned=MAX(pinned,?),active=1,
                        tags_json=?,source_message_ids=?,source_event_ids=?,updated_at=?
                    WHERE memory_id=?""",
                    (
                        importance, int(bool(pinned)),
                        json.dumps(merged_tags, ensure_ascii=False),
                        json.dumps(merged_messages, ensure_ascii=False),
                        json.dumps(merged_events, ensure_ascii=False),
                        now, exists["memory_id"],
                    ),
                )
                return exists["memory_id"]
            memory_id = "mem_" + uuid.uuid4().hex[:12]
            c.execute(
                """INSERT INTO memory_entries
                (memory_id,world_id,category,title,content,importance,pinned,tags_json,
                 source_message_ids,source_event_ids,active,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,1,?,?)""",
                (
                    memory_id, world_id, category, title, content, importance,
                    int(bool(pinned)), json.dumps(tags, ensure_ascii=False),
                    json.dumps(source_message_ids or [], ensure_ascii=False),
                    json.dumps(source_event_ids or [], ensure_ascii=False), now, now,
                ),
            )
            return memory_id

    def update(self, world_id, memory_id, **changes):
        allowed = {"category", "title", "content", "importance", "pinned", "tags", "active"}
        values = {key: value for key, value in changes.items() if key in allowed}
        if not values:
            return False
        if "category" in values and (
            not isinstance(values["category"], str) or values["category"] not in self.CATEGORIES
        ):
            values["category"] = "event"
        if "title" in values:
            values["title"] = str(values["title"]).strip()
            if not values["title"]:
                raise ValueError("记忆标题不能为空")
        if "content" in values:
            values["content"] = str(values["content"]).strip()
            if not values["content"]:
                raise ValueError("记忆内容不能为空")
        if "importance" in values:
            values["importance"] = max(1, min(10, int(values["importance"])))
        for key in ("pinned", "active"):
            if key in values:
                values[key] = int(bool(values[key]))
        if "tags" in values:
            values["tags_json"] = json.dumps(
                self._normalize_string_list(values.pop("tags"), "记忆标签", max_items=30, max_length=80),
                ensure_ascii=False,
            )
        values["updated_at"] = now_iso()
        assignments = ",".join(f"{key}=?" for key in values)
        with self.db.connect() as c:
            cur = c.execute(
                f"UPDATE memory_entries SET {assignments} WHERE world_id=? AND memory_id=?",
                [*values.values(), world_id, memory_id],
            )
            return cur.rowcount > 0

    def delete(self, world_id, memory_id):
        with self.db.connect() as c:
            cur = c.execute(
                "DELETE FROM memory_entries WHERE world_id=? AND memory_id=?",
                (world_id, memory_id),
            )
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
            rows = [dict(row) for row in c.execute(sql, args).fetchall()]
        for row in rows:
            row["tags"] = self._decode_string_list(row.pop("tags_json"))
            row["source_message_ids"] = self._decode_string_list(row.pop("source_message_ids"))
            row["source_event_ids"] = self._decode_string_list(row.pop("source_event_ids"))
            row["pinned"] = bool(row["pinned"])
            row["active"] = bool(row["active"])
        return rows

    def retrieve(self, world_id, query="", limit=12, max_chars=6000):
        memories = self.list(world_id)
        query_tokens = _tokens(query)
        ranked = []
        for item in memories:
            title_tokens = _tokens(item["title"])
            content_tokens = _tokens(item["content"])
            tag_tokens = _tokens(" ".join(item["tags"]))
            if query_tokens:
                title_overlap = len(query_tokens & title_tokens) / max(1, len(query_tokens))
                content_overlap = len(query_tokens & content_tokens) / max(1, len(query_tokens))
                tag_overlap = len(query_tokens & tag_tokens) / max(1, len(query_tokens))
                phrase_bonus = 1.5 if str(query).strip().casefold() in item["title"].casefold() else 0
            else:
                title_overlap = content_overlap = tag_overlap = phrase_bonus = 0
            score = (
                (1000 if item["pinned"] else 0)
                + item["importance"] * 4
                + title_overlap * 55
                + tag_overlap * 45
                + content_overlap * 25
                + phrase_bonus
                + _recency_bonus(item["updated_at"])
            )
            line = (
                f"[{item['category']}|重要度{item['importance']}] "
                f"{item['title']}：{item['content']}"
            )
            ranked.append((score, item["updated_at"], line))
        # Stable sorting preserves list()'s newest-first order for equal scores.
        ranked.sort(key=lambda row: row[0], reverse=True)
        selected = []
        used = 0
        for _, _, line in ranked:
            if len(selected) >= max(0, int(limit)):
                break
            if used + len(line) > max(0, int(max_chars)):
                continue
            selected.append(line)
            used += len(line)
        return selected


    def find_potential_conflicts(
        self, world_id, title, content="", category="event", limit=8
    ):
        """Suggest related memories for review; never changes or archives them."""
        query = _tokens(str(title or "") + " " + str(content or ""))
        if not query:
            return []
        candidates = []
        for item in self.list(world_id, include_archived=True):
            if item["category"] != category:
                continue
            existing = _tokens(item["title"] + " " + item["content"])
            overlap = len(query & existing) / max(1, len(query | existing))
            title_overlap = len(_tokens(title) & _tokens(item["title"])) / max(
                1, len(_tokens(title) | _tokens(item["title"]))
            )
            score = overlap * 0.7 + title_overlap * 0.3
            if score >= 0.12:
                candidates.append((score, item))
        candidates.sort(key=lambda pair: (-pair[0], pair[1]["updated_at"]), reverse=False)
        return [
            {**item, "similarity": round(score, 3)}
            for score, item in candidates[:max(0, int(limit))]
        ]

    def supersede(
        self, world_id, old_memory_ids, title, content, category="event",
        importance=5, pinned=False, tags=None,
    ):
        """Archive explicitly superseded memories and add the replacement atomically.

        Old records remain available in the archive. This operation is explicit:
        semantic similarity alone never authorizes deletion or replacement.
        """
        old_ids = self._normalize_string_list(
            old_memory_ids, "待替换记忆 ID", max_items=500, max_length=128
        )
        title = str(title or "").strip()
        content = str(content or "").strip()
        if not title or not content:
            raise ValueError("新记忆标题和内容不能为空")
        if not isinstance(category, str) or category not in self.CATEGORIES:
            category = "event"
        try:
            importance = max(1, min(10, int(importance)))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("记忆重要度必须是 1 到 10 的整数") from exc
        clean_tags = self._normalize_string_list(
            tags, "记忆标签", max_items=30, max_length=80
        )
        now = now_iso()
        memory_id = "mem_" + uuid.uuid4().hex[:12]
        with self.db.connect() as c:
            if old_ids:
                placeholders = ",".join("?" for _ in old_ids)
                rows = c.execute(
                    f"SELECT memory_id FROM memory_entries WHERE world_id=? AND memory_id IN ({placeholders})",
                    [world_id, *old_ids],
                ).fetchall()
                found = {row["memory_id"] for row in rows}
                missing = set(old_ids) - found
                if missing:
                    raise ValueError("待替换记忆不存在或不属于当前世界")
                c.execute(
                    f"UPDATE memory_entries SET active=0,updated_at=? WHERE world_id=? AND memory_id IN ({placeholders})",
                    [now, world_id, *old_ids],
                )
            c.execute(
                """INSERT INTO memory_entries
                (memory_id,world_id,category,title,content,importance,pinned,tags_json,
                 source_message_ids,source_event_ids,active,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,1,?,?)""",
                (
                    memory_id, world_id, category, title, content, importance,
                    int(bool(pinned)), json.dumps(clean_tags, ensure_ascii=False),
                    "[]", "[]", now, now,
                ),
            )
        return memory_id

    def extract_from_turn(self, api_client, model_config, world_id, dialogue, source_event_ids=None):
        payload = json.dumps(
            {"world_id": world_id, "current_turn_dialogue": dialogue},
            ensure_ascii=False,
        )
        raw = api_client.chat(
            model_config["model_id"],
            [
                {"role": "system", "content": MEMORY_EXTRACTION_PROMPT},
                {"role": "user", "content": payload},
            ],
            temperature=0,
            max_tokens=min(1200, model_config.get("max_output_tokens", 2048)),
        )
        data = parse_json_object(raw)
        items = data.get("memories")
        if not isinstance(items, list):
            raise ValueError("长期记忆提取结果格式无效")
        saved = []
        for item in items[:5]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            body = str(item.get("content") or "").strip()
            if not title or not body:
                continue
            try:
                importance = int(item.get("importance", 5))
            except (TypeError, ValueError, OverflowError):
                importance = 5
            raw_tags = item.get("tags", [])
            tags = [value for value in raw_tags if isinstance(value, str)] if isinstance(raw_tags, list) else []
            pinned = item.get("pinned", False)
            if not isinstance(pinned, bool):
                pinned = False
            saved.append(
                self.add(
                    world_id, title, body, item.get("category", "event"),
                    importance, pinned, tags,
                    source_event_ids=source_event_ids or [],
                )
            )
        return saved
