import json
import math


def _reject_nonstandard_constant(value):
    raise ValueError(f"模型返回了非标准 JSON 数值：{value}")


def _parse_finite_float(value):
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError(f"模型返回了超出范围的 JSON 数值：{value}")
    return parsed


def parse_json_object(text: str):
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1]
        if raw.endswith("```"):
            raw = raw[:-3].strip()
    try:
        value = json.loads(raw, parse_constant=_reject_nonstandard_constant, parse_float=_parse_finite_float)
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("模型没有返回有效 JSON 对象")
        value = json.loads(
            raw[start:end + 1],
            parse_constant=_reject_nonstandard_constant,
            parse_float=_parse_finite_float,
        )
    if not isinstance(value, dict):
        raise ValueError("模型返回的 JSON 顶层必须是对象")
    return value
