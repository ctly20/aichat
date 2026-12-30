"""Context-window estimation with an explicit fallback for unknown local tokenizers."""

from __future__ import annotations


def _heuristic_tokens(text: str) -> int:
    """Conservative multilingual estimate; not a substitute for a model tokenizer."""
    value = str(text or "")
    cjk = sum(
        1 for ch in value
        if "\u3400" <= ch <= "\u9fff"
        or "\u3040" <= ch <= "\u30ff"
        or "\uac00" <= ch <= "\ud7af"
    )
    other = len(value) - cjk
    # CJK is commonly close to one token per character; other scripts average
    # fewer tokens per character. Round upward to avoid under-budgeting.
    return max(1, cjk + (other + 2) // 3)


def estimate_tokens(text: str, model_id: str = "", token_counter=None) -> int:
    """Use an injected or known tokenizer when available, otherwise report a heuristic.

    Local model names (Qwen/GGUF/llama.cpp) are intentionally not mapped to an
    unrelated tokenizer. Callers may inject the model's own tokenizer adapter.
    """
    value = str(text or "")
    if token_counter is not None:
        try:
            count = token_counter(value)
            if isinstance(count, int) and count >= 0:
                return max(1, count)
        except Exception:
            pass

    if model_id:
        try:
            import tiktoken
            encoding = tiktoken.encoding_for_model(model_id)
            return max(1, len(encoding.encode(value)))
        except Exception:
            pass
    return _heuristic_tokens(value)


def usage_report(
    sections: dict[str, str],
    context_window: int,
    output_reserve: int = 2048,
    model_id: str = "",
    token_counter=None,
):
    tokens = {
        name: estimate_tokens(value or "", model_id=model_id, token_counter=token_counter)
        for name, value in sections.items()
    }
    chars = {name: len(value or "") for name, value in sections.items()}
    used = sum(tokens.values())
    budget = max(1, int(context_window) - max(0, int(output_reserve)))
    method = "injected_tokenizer" if token_counter is not None else "heuristic"
    if model_id:
        try:
            import tiktoken
            tiktoken.encoding_for_model(model_id)
            method = "tiktoken"
        except Exception:
            pass
    return {
        "estimated": method == "heuristic",
        "method": method,
        "model_id": model_id or None,
        "sections": tokens,
        "character_counts": chars,
        "total_characters": sum(chars.values()),
        "used": used,
        "budget": budget,
        "remaining": max(0, budget - used),
        "ratio": used / budget,
        "should_compress": used / budget >= 0.75,
        "must_compress": used / budget >= 0.85,
    }
