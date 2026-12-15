import json


def text_content(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(filter(None, (text_content(x) for x in value)))
    if isinstance(value, dict):
        if value.get("type") in ("image", "input_image", "output_image", "audio", "encrypted_content"):
            return "[Нетекстовое вложение]"
        if isinstance(value.get("text"), str):
            return value["text"]
        if "content" in value:
            return text_content(value["content"])
        return json.dumps(value, ensure_ascii=False)
    return "" if value is None else str(value)


def parse_record(record):
    """Return metadata and at most one canonical message; skip event mirrors."""
    payload = record.get("payload") or {}
    if not isinstance(payload, dict):
        return None, None
    record_type = record.get("type")
    timestamp = record.get("timestamp") or payload.get("timestamp") or ""
    if record_type == "session_meta":
        source=payload.get('source')
        sub=source.get('subagent') if isinstance(source,dict) else None
        parent=payload.get('parent_thread_id') or (sub.get('thread_spawn',{}).get('parent_thread_id') if isinstance(sub,dict) and isinstance(sub.get('thread_spawn'),dict) else '')
        return {"source_id": payload.get("id") or payload.get("session_id"),
                "project": payload.get("cwd") or "", "started_at": timestamp,
                "is_internal":int(payload.get('thread_source')=='guardian_review' or payload.get('source')=={'subagent':{'other':'guardian'}}),
                'is_subagent':int(bool(sub or parent or str(payload.get('thread_source','')).startswith('subagent'))),'parent_session_id':parent or ''}, None
    if record_type == "turn_context":
        return {"project": payload.get("cwd") or "", "turn_id": payload.get("turn_id") or ""}, None
    if record_type == "event_msg" and payload.get("type") == "task_started":
        return {"turn_id": payload.get("turn_id") or ""}, None
    if record_type == "event_msg" and payload.get("type") == "task_complete":
        return {"mark_final": True}, {"role":"system","kind":"turn_end","channel":"turn_end","call_id":"",
                                      "timestamp":timestamp,"text":"Конец хода"}
    if record_type == "event_msg" and payload.get("type") == "turn_aborted":
        return None, {"role":"system","kind":"turn_end","channel":"turn_end","call_id":"",
                      "timestamp":timestamp,"text":"Ход прерван"}
    if record_type != "response_item":
        return None, None
    kind = payload.get("type")
    common = {"timestamp": timestamp, "channel": payload.get("channel") or payload.get("phase") or "",
              "call_id": payload.get("call_id") or ""}
    if kind == "reasoning":
        text = text_content(payload.get("summary"))
        return (None, dict(common, role="assistant", kind="reasoning", channel="analysis", text=text)) if text else (None, None)
    if kind == "message" and payload.get("role") in ("user", "assistant"):
        text=text_content(payload.get('content'))
        if payload.get('role')=='user' and (text.lstrip().startswith('<environment_context>') or text.lstrip().startswith('# AGENTS.md instructions')):
            return None,dict(common,role='system',kind='session_context',text=text)
        message_kind = "reasoning" if payload.get("role") == "assistant" and common["channel"] == "analysis" else "text"
        return None, dict(common, role=payload["role"], kind=message_kind, text=text)
    if kind in ("function_call", "custom_tool_call"):
        text = (payload.get("name") or "инструмент") + "\n" + text_content(payload.get("arguments", payload.get("input")))
        return None, dict(common, role="tool", kind="tool_call", text=text)
    if kind in ("function_call_output", "custom_tool_call_output"):
        return None, dict(common, role="tool", kind="tool_output", text=text_content(payload.get("output")))
    return None, None


def chunk_text(text, size=6000, overlap=200):
    start = 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            boundary = text.rfind("\n", start + size // 2, end)
            if boundary > start:
                end = boundary + 1
        yield text[start:end]
        if end == len(text):
            break
        start = max(start + 1, end - overlap)
