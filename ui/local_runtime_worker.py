from PySide6.QtCore import QThread, Signal
from ai.local_runtime import LocalRuntimeManager

class LocalRuntimeWorker(QThread):
    ready = Signal(str, str)
    failed = Signal(str)

    def __init__(self, manager, model_path, model_alias, context_window, port=9931):
        super().__init__()
        self.manager = manager
        self.model_path = model_path
        self.model_alias = model_alias
        self.context_window = context_window
        self.port = port

    def run(self):
        try:
            url, mode = self.manager.start_server(
                self.model_path, self.model_alias, self.context_window, self.port
            )
            self.ready.emit(url, mode)
        except Exception as exc:
            self.failed.emit(str(exc))
