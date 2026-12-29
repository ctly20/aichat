"""本地模型文件库：默认目录、玩家自选目录与 GGUF 扫描。"""
from pathlib import Path
from core.database import APP_DIR

SETTING_KEY = "local_model_directory"

def default_model_directory() -> Path:
    path = APP_DIR / "models"
    path.mkdir(parents=True, exist_ok=True)
    return path

def model_directory(db) -> Path:
    configured = (db.get_setting(SETTING_KEY, "") or "").strip()
    path = Path(configured).expanduser() if configured else default_model_directory()
    path.mkdir(parents=True, exist_ok=True)
    return path

def set_model_directory(db, path: str) -> Path:
    selected = Path(path).expanduser().resolve()
    if not selected.exists() or not selected.is_dir():
        raise ValueError("请选择一个存在的文件夹。")
    db.set_setting(SETTING_KEY, str(selected))
    return selected

def scan_gguf_models(directory: str | Path) -> list[dict]:
    root = Path(directory).expanduser()
    if not root.exists() or not root.is_dir():
        return []
    models = []
    for path in root.rglob("*"):
        stem_lower = path.stem.lower()
        if stem_lower.startswith("mmproj"):
            continue
        if "-of-" in stem_lower and not stem_lower.split("-of-")[0].endswith("00001"):
            continue
        if path.is_file() and path.suffix.lower() == ".gguf":
            try:
                stat = path.stat()
                models.append({
                    "name": path.stem,
                    "path": str(path.resolve()),
                    "size": stat.st_size,
                    "size_text": _format_size(stat.st_size),
                })
            except OSError:
                continue
    return sorted(models, key=lambda item: item["name"].casefold())

def _format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} TB"
