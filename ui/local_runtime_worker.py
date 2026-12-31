from PySide6.QtCore import QThread, Signal
from ai.local_runtime import LocalRuntimeManager

class LocalRuntimeWorker(QThread):
    ready = Signal(str, str)
    failed = Signal(str)

    def __init__(self, manager, model_path, model_alias, context_window, port=9931, runtime_mode="managed", executable_path="", compute_settings=None):
        super().__init__()
        self.manager = manager
        self.model_path = model_path
        self.model_alias = model_alias
        self.context_window = context_window
        self.port = port
        self.runtime_mode = runtime_mode
        self.executable_path = executable_path\n        self.compute_settings = compute_settings or {}

    def run(self):
        try:
            url, mode = self.manager.start_server(
                self.model_path, self.model_alias, self.context_window, self.port,
                self.runtime_mode, self.executable_path, self.compute_settings
            )
            self.ready.emit(url, mode)
        except Exception as exc:
            self.failed.emit(str(exc))
