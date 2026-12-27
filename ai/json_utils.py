import json

def parse_json_object(text: str):
    raw=(text or "").strip()
    if raw.startswith("```"):
        raw=raw.split("\n",1)[-1]
        if raw.endswith("```"): raw=raw[:-3].strip()
    try:
        value=json.loads(raw)
    except json.JSONDecodeError:
        start=raw.find("{"); end=raw.rfind("}")
        if start<0 or end<=start: raise ValueError("模型没有返回有效 JSON 对象")
        value=json.loads(raw[start:end+1])
    if not isinstance(value,dict): raise ValueError("模型返回的 JSON 顶层必须是对象")
    return value
