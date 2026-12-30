from PySide6.QtCore import QThread, Signal
from ai.api_client import OpenAICompatibleClient
from ai.prompt_manager import build_messages
from core.context_builder import ContextBuilder
from ai.secret_store import SecretStore
from ai.output_control import enforce_output


class ChatWorker(QThread):
    succeeded = Signal(str, str)
    analysis_finished = Signal(str)
    analysis_warning = Signal(str)
    failed = Signal(str)

    def __init__(self, db, world_id, model_config, user_text):
        super().__init__()
        self.db = db
        self.world_id = world_id
        self.model_config = model_config
        self.user_text = user_text

    def _build_packet(self, recent_limit=24):
        return ContextBuilder(self.db).build(
            self.world_id,
            self.model_config.get("context_window", 8192),
            self.model_config.get("max_output_tokens", 2048),
            recent_limit=recent_limit,
            model_prompt=self.model_config.get("system_prompt", ""),
            memory_query=self.user_text,
            model_id=self.model_config.get("model_id", ""),
        )

    def run(self):
        try:
            secret = SecretStore().get_secret(self.model_config["model_config_id"]) or ""
            client = OpenAICompatibleClient(self.model_config["base_url"], secret)
            packet = self._build_packet()
            periodic_check = (
                self.db.world_message_count(self.world_id) > 0
                and self.db.world_message_count(self.world_id) % 40 == 0
            )
            if packet["usage"]["should_compress"] or periodic_check:
                try:
                    from memory.auto_compressor import AutoCompressor
                    AutoCompressor(
                        self.db, client, self.model_config
                    ).run_if_needed(
                        self.world_id, packet["usage"]["ratio"], force=periodic_check
                    )
                    packet = self._build_packet()
                except Exception:
                    # 自动压缩失败不能中断玩家当前回合；原始记录仍完整保留。
                    pass
            if packet["usage"]["must_compress"]:
                # 极端占用时减少近期原文；旧对话仍完整保存在数据库。
                packet = self._build_packet(recent_limit=12)
            if packet["usage"]["ratio"] >= 1:
                raise ValueError(
                    "当前世界的硬设定与必要记忆仍超过模型可用上下文。"
                    "请减少硬设定内容或更换更大上下文模型。"
                )

            world_sections = {
                key: value for key, value in packet["sections"].items()
                if key not in ("recent_dialogue", "system_prompt")
            }
            messages = build_messages(
                "\n".join(f"{key}: {value}" for key, value in world_sections.items()),
                packet["recent_messages"],
                self.model_config.get("system_prompt", ""),
            )
            answer = client.chat(
                self.model_config["model_id"],
                messages,
                self.model_config.get("temperature", 0.8),
                self.model_config.get("max_output_tokens", 2048),
            ).strip()
            answer, output_flags = enforce_output(answer)
            if not answer:
                raise ValueError("模型返回了空内容或仅包含不可展示的内部内容")
            if output_flags:
                self.analysis_warning.emit("输出格式检查：" + ", ".join(output_flags))
            self.succeeded.emit(self.world_id, answer)

            analyzer_result = {}
            try:
                from ai.world_analyzer import WorldAnalyzer
                dialogue = "user: " + self.user_text + "\nassistant: " + answer
                analyzer_result = WorldAnalyzer(self.db, client, self.model_config).analyze(
                    self.world_id, dialogue
                )
            except Exception as exc:
                self.analysis_warning.emit(str(exc)[:500])
            try:
                from memory.long_term_memory import LongTermMemory
                LongTermMemory(self.db).extract_from_turn(
                    client, self.model_config, self.world_id,
                    "主角：" + self.user_text + "\n系统：" + answer,
                    source_event_ids=analyzer_result.get("_persisted_event_ids", []),
                )
            except Exception as exc:
                self.analysis_warning.emit("长期记忆提取未完成：" + str(exc)[:400])
            finally:
                try:
                    from core.world_simulation import WorldSimulation
                    WorldSimulation(self.db).advance(
                        self.world_id, reason="完成一个剧情回合"
                    )
                except Exception as exc:
                    self.analysis_warning.emit("世界时间推进失败：" + str(exc)[:400])
                self.analysis_finished.emit(self.world_id)
        except Exception as exc:
            self.failed.emit(str(exc))
