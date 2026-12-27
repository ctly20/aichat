"""上下文接近预算时的保守自动压缩：只浓缩较旧事件，保留最近事件和原始日志。"""
from memory.memory_manager import ManualCompressor
from core.world_manager import WorldStateManager

class AutoCompressor:
    def __init__(self,db,api_client,model_config): self.db=db; self.api=api_client; self.model=model_config
    def run_if_needed(self,world_id,usage_ratio,force=False):
        if usage_ratio<0.75 and not force: return None
        events=WorldStateManager(self.db).list_events(world_id,limit=1000,include_compressed=False)
        # 保留最近三条事件，当前场景更有机会继续完整留在上下文中。
        old=events[:-3][:16]  # 每次最多处理 16 条最旧事件，避免一次触发大量 API 调用。
        if not old:
            try:
                from memory.memory_manager import MemoryManager
                return MemoryManager(self.db).compact_old_summaries(world_id,self.api,self.model)
            except Exception:
                return None
        compressor=ManualCompressor(self.db,self.api,self.model,WorldStateManager(self.db))
        results=[]
        for start in range(0,len(old),8):
            ids=[e['event_id'] for e in old[start:start+8]]
            try:
                preview=compressor.preview(world_id,ids)
                results.append(compressor.confirm(preview,source="auto"))
            except Exception:
                # 某一批失败不影响此前已完成批次；原始日志始终保留。
                break
        try:
            from memory.memory_manager import MemoryManager
            MemoryManager(self.db).compact_old_summaries(world_id,self.api,self.model)
        except Exception:
            pass
        return results
