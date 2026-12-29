"""Deterministic guardrails for player-facing world-system narration."""
import re


_INTERNAL_PATTERNS = (
    re.compile(r"(?is)<think>.*?</think>"),
    re.compile(r"(?im)^\s*(?:分析过程|思考过程|内部推理|chain of thought)\s*[:：].*$"),
    re.compile(r"(?im)^\s*(?:assistant|system)\s*[:：]\s*"),
)
_META_PREFIXES = (
    "作为一个ai", "作为ai", "作为人工智能", "作为语言模型",
    "我可以帮助你", "有什么我可以帮你", "希望这能帮到你",
)


def sanitize_narration(text: str) -> str:
    """Remove common non-player-facing artifacts without rewriting story facts."""
    value = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    for pattern in _INTERNAL_PATTERNS:
        value = pattern.sub("", value)
    value = re.sub(r"(?is)^\s*```(?:text|markdown)?\s*|\s*```\s*$", "", value).strip()
    lines = [line.rstrip() for line in value.split("\n")]
    value = "\n".join(line for line in lines if line.strip()).strip()
    if not value:
        return ""
    first = value.splitlines()[0].strip().lower()
    if any(first.startswith(prefix) for prefix in _META_PREFIXES):
        value = "\n".join(value.splitlines()[1:]).strip()
    if value and not value.startswith("【系统】"):
        value = "【系统】世界推进\n" + value
    return value


def output_warnings(text: str) -> list[str]:
    """Return observable format/agency warnings; never invent or silently alter plot state."""
    value = str(text or "")
    warnings = []
    if not value.strip():
        warnings.append("empty_output")
    if value.strip() and not value.lstrip().startswith("【系统】"):
        warnings.append("missing_system_prefix")
    lowered = value.lower()
    if any(token in lowered for token in ("作为ai语言模型", "作为一个ai", "我无法以系统身份")):
        warnings.append("assistant_identity_leak")
    if any(token in value for token in ("我替你决定", "你决定立刻", "你毫不犹豫地")):
        warnings.append("possible_player_agency_override")
    if any(token in value for token in ("<think>", "分析过程：", "内部推理：")):
        warnings.append("internal_reasoning_leak")
    return warnings


def enforce_output(text: str) -> tuple[str, list[str]]:
    cleaned = sanitize_narration(text)
    return cleaned, output_warnings(cleaned)
