import uuid
from pathlib import Path
from core.database import now_iso

class LoreManager:
    def __init__(self, db, learned_char_limit=10000): self.db=db; self.learned_char_limit=learned_char_limit
    @staticmethod
    def read_text_file(path):
        p=Path(path)
        if p.suffix.lower() not in {".txt",".md"}: raise ValueError("仅支持 TXT 和 MD 文件")
        try: return p.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError: return p.read_text(encoding="gb18030")
    def add(self, world_id, title, content, rule_type="soft"):
        if not title.strip(): raise ValueError("世界观条目标题必填")
        if rule_type not in {"hard","soft"}: raise ValueError("规则类型无效")
        lid="lore_"+uuid.uuid4().hex[:12]; now=now_iso()
        with self.db.connect() as c: c.execute("INSERT INTO world_lore(lore_id,world_id,title,content,rule_type,learning_status,word_count,created_at,updated_at) VALUES(?,?,?,?,?,'pending',?,?,?)",(lid,world_id,title.strip(),content,rule_type,len(content),now,now))
        return lid
    def list(self, world_id, status=None):
        sql="SELECT * FROM world_lore WHERE world_id=?"; args=[world_id]
        if status: sql+=" AND learning_status=?"; args.append(status)
        sql+=" ORDER BY priority DESC,created_at"
        with self.db.connect() as c: return [dict(r) for r in c.execute(sql,args).fetchall()]
    def learned_char_count(self, world_id):
        with self.db.connect() as c: return c.execute("SELECT COALESCE(SUM(LENGTH(content)),0) n FROM world_lore WHERE world_id=? AND learning_status='learned'",(world_id,)).fetchone()["n"]
    def learn(self, world_id, lore_id):
        with self.db.connect() as c:
            row=c.execute("SELECT LENGTH(content) n FROM world_lore WHERE world_id=? AND lore_id=? AND learning_status='pending'",(world_id,lore_id)).fetchone()
            if not row: raise ValueError("待学习条目不存在")
            used=c.execute("SELECT COALESCE(SUM(LENGTH(content)),0) n FROM world_lore WHERE world_id=? AND learning_status='learned'",(world_id,)).fetchone()["n"]
            if used+row["n"]>self.learned_char_limit: raise ValueError(f"超过已学习字数上限（{self.learned_char_limit} 字）")
            c.execute("UPDATE world_lore SET learning_status='learned',updated_at=? WHERE world_id=? AND lore_id=?",(now_iso(),world_id,lore_id))
    def learn_all(self, world_id):
        learned=[]
        for item in self.list(world_id,"pending"):
            try: self.learn(world_id,item["lore_id"]); learned.append(item["lore_id"])
            except ValueError: break
        return learned
    def update(self, world_id, lore_id, title, content, rule_type):
        if not title.strip(): raise ValueError("世界观条目标题必填")
        if rule_type not in {"hard","soft"}: raise ValueError("规则类型无效")
        with self.db.connect() as c:
            existing=c.execute("SELECT learning_status,LENGTH(content) old_length FROM world_lore WHERE world_id=? AND lore_id=?",(world_id,lore_id)).fetchone()
            if not existing: raise ValueError("当前世界不存在该条目")
            if existing["learning_status"]=="learned":
                used=c.execute("SELECT COALESCE(SUM(LENGTH(content)),0) n FROM world_lore WHERE world_id=? AND learning_status='learned'",(world_id,)).fetchone()["n"]
                if used-existing["old_length"]+len(content)>self.learned_char_limit:
                    raise ValueError(f"修改后超过已学习字数上限（{self.learned_char_limit} 字）")
            c.execute("UPDATE world_lore SET title=?,content=?,rule_type=?,word_count=?,updated_at=? WHERE world_id=? AND lore_id=?",
                      (title.strip(),content,rule_type,len(content),now_iso(),world_id,lore_id))
    def remove(self, world_id, lore_id):
        with self.db.connect() as c: c.execute("DELETE FROM world_lore WHERE world_id=? AND lore_id=?",(world_id,lore_id))
