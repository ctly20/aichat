"""上下文预算估算。无对应 tokenizer 时采用字符估算并明确标注为估算值。"""

def estimate_tokens(text: str) -> int:
    cjk=sum(1 for ch in text if '\u3400'<=ch<='\u9fff' or '\u3040'<=ch<='\u30ff' or '\uac00'<=ch<='\ud7af')
    other=len(text)-cjk
    return max(1,cjk+(other+3)//4)

def usage_report(sections: dict[str,str],context_window: int,output_reserve: int=2048):
    tokens={name:estimate_tokens(value or "") for name,value in sections.items()}
    chars={name:len(value or "") for name,value in sections.items()}
    used=sum(tokens.values()); budget=max(1,context_window-output_reserve)
    return {"estimated":True,"sections":tokens,"character_counts":chars,"total_characters":sum(chars.values()),
        "used":used,"budget":budget,"remaining":max(0,budget-used),"ratio":used/budget,
        "should_compress":used/budget>=0.75,"must_compress":used/budget>=0.85}
