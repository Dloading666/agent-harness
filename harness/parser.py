from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolRequest:
    call_id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: str
    parse_error: str | None = None


@dataclass
class ParsedOutput:
    thoughts: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)
    tool_calls: list[ToolRequest] = field(default_factory=list)
    input_items: list[dict[str, Any]] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(part for part in self.messages if part).strip()

    @property
    def wants_tools(self) -> bool:
        return bool(self.tool_calls)


def parse_output(output: list[dict[str, Any]]) -> ParsedOutput:
    """Turn a Responses API output list into thoughts, tool calls, and history items."""
    parsed = ParsedOutput()
    for item in output:
        kind = item.get("type")
        if kind == "reasoning":
            thought = _content_text(item.get("content"))
            if thought:
                parsed.thoughts.append(thought)
            parsed.input_items.append(
                {
                    "type": "reasoning",
                    "content": item.get("content") or [{"type": "reasoning_text", "text": thought}],
                }
            )
        elif kind == "function_call":
            request = _tool_request(item)
            parsed.tool_calls.append(request)
            parsed.input_items.append(
                {
                    "type": "function_call",
                    "call_id": request.call_id,
                    "name": request.name,
                    "arguments": request.raw_arguments,
                }
            )
        elif kind == "message":
            text = _content_text(item.get("content"))
            if text:
                parsed.messages.append(text)
                parsed.input_items.append({"role": "assistant", "content": text})
        elif kind == "tool_search_call":
            # This runtime advertises every tool up front and does not defer loading.
            parsed.input_items.append(
                {
                    "type": "tool_search_call",
                    "call_id": str(item.get("call_id") or ""),
                    "execution": "client",
                    "arguments": item.get("arguments") or {},
                }
            )
    return parsed


def _tool_request(item: dict[str, Any]) -> ToolRequest:
    raw = item.get("arguments", "{}")
    if isinstance(raw, dict):
        raw_text = json.dumps(raw, ensure_ascii=False)
        arguments = raw
        error = None
    else:
        raw_text = str(raw or "{}")
        try:
            loaded = json.loads(raw_text) if raw_text.strip() else {}
        except json.JSONDecodeError as exc:
            loaded = {}
            error = f"arguments 不是合法 JSON: {exc}"
        else:
            error = None
            if not isinstance(loaded, dict):
                loaded = {}
                error = "arguments 必须是 JSON 对象"
        arguments = loaded
    call_id = str(item.get("call_id") or "")
    name = str(item.get("name") or "")
    if not call_id:
        error = error or "缺少 call_id"
    if not name:
        error = error or "缺少工具名"
    return ToolRequest(
        call_id=call_id,
        name=name,
        arguments=arguments,
        raw_arguments=raw_text,
        parse_error=error,
    )


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for part in content:
        if isinstance(part, str):
            parts.append(part)
        elif isinstance(part, dict):
            text = part.get("text")
            if isinstance(text, str):
                parts.append(text)
    return "".join(parts).strip()
