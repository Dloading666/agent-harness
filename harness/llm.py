from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from harness.config import Settings


@dataclass
class ModelResponse:
    status: str
    output: list[dict[str, Any]]
    usage: dict[str, Any] | None = None
    error: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class ModelError(RuntimeError):
    pass


class ModelClient(Protocol):
    def complete(
        self,
        *,
        instructions: str,
        input_items: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> ModelResponse: ...


def build_client(settings: Settings, opener: Any | None = None) -> ModelClient:
    if settings.protocol == "chat_completions":
        return ChatCompletionsClient(settings, opener=opener)
    return ResponsesClient(settings, opener=opener)


class ResponsesClient:
    """DeepSeek / OpenAI-style Responses API client. The API is stateless."""

    def __init__(self, settings: Settings, opener: Any | None = None) -> None:
        self.settings = settings
        self._opener = opener or urllib.request.urlopen

    def complete(
        self,
        *,
        instructions: str,
        input_items: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> ModelResponse:
        payload = {
            "model": self.settings.model,
            "instructions": instructions,
            "input": input_items,
            "tools": tools,
            "tool_choice": "auto",
            "reasoning": {"effort": self.settings.reasoning_effort},
            "stream": bool(self.settings.stream and on_event is not None),
        }
        raw = _post_json(
            self._opener,
            f"{self.settings.base_url}/responses",
            payload,
            self.settings,
            stream=payload["stream"],
            on_event=on_event,
            stream_reader=_read_responses_stream,
        )
        return raw if isinstance(raw, ModelResponse) else _response_from_object(raw)


class ChatCompletionsClient:
    """OpenAI-compatible Chat Completions client."""

    def __init__(self, settings: Settings, opener: Any | None = None) -> None:
        self.settings = settings
        self._opener = opener or urllib.request.urlopen

    def complete(
        self,
        *,
        instructions: str,
        input_items: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> ModelResponse:
        stream = bool(self.settings.stream and on_event is not None)
        payload: dict[str, Any] = {
            "model": self.settings.model,
            "messages": items_to_chat_messages(instructions, input_items),
            "tools": [_chat_tool(tool) for tool in tools],
            "tool_choice": "auto",
            "stream": stream,
        }
        if self.settings.reasoning_effort and self.settings.reasoning_effort != "none":
            payload["reasoning_effort"] = self.settings.reasoning_effort
            payload["thinking"] = {"type": "enabled"}
        else:
            payload["thinking"] = {"type": "disabled"}
        raw = _post_json(
            self._opener,
            f"{self.settings.base_url}/chat/completions",
            payload,
            self.settings,
            stream=stream,
            on_event=on_event,
            stream_reader=_read_chat_stream,
        )
        if isinstance(raw, ModelResponse):
            return raw
        return _chat_response_from_object(raw)


def items_to_chat_messages(instructions: str, input_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": instructions}]
    pending_text = ""
    pending_reasoning = ""
    pending_tool_calls: list[dict[str, Any]] = []

    def flush_assistant() -> None:
        nonlocal pending_text, pending_reasoning, pending_tool_calls
        if not (pending_text or pending_reasoning or pending_tool_calls):
            return
        message: dict[str, Any] = {"role": "assistant", "content": pending_text}
        if pending_reasoning:
            message["reasoning_content"] = pending_reasoning
        if pending_tool_calls:
            message["tool_calls"] = pending_tool_calls
        messages.append(message)
        pending_text = ""
        pending_reasoning = ""
        pending_tool_calls = []

    for item in input_items:
        kind = item.get("type")
        role = item.get("role")
        if kind == "reasoning":
            pending_reasoning += _content_text(item.get("content"))
            continue
        if kind == "function_call":
            arguments = item.get("arguments") or "{}"
            if isinstance(arguments, dict):
                arguments = json.dumps(arguments, ensure_ascii=False)
            pending_tool_calls.append(
                {
                    "id": str(item.get("call_id") or ""),
                    "type": "function",
                    "function": {"name": str(item.get("name") or ""), "arguments": str(arguments)},
                }
            )
            continue
        if kind == "function_call_output":
            flush_assistant()
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": str(item.get("call_id") or ""),
                    "content": str(item.get("output") or ""),
                }
            )
            continue
        if role in {"user", "system", "assistant"}:
            if role == "assistant":
                pending_text += str(item.get("content") or "")
                continue
            flush_assistant()
            messages.append({"role": role, "content": str(item.get("content") or "")})
    flush_assistant()
    return messages


def _chat_tool(tool: dict[str, Any]) -> dict[str, Any]:
    if "function" in tool:
        return tool
    return {
        "type": "function",
        "function": {
            "name": tool.get("name"),
            "description": tool.get("description"),
            "parameters": tool.get("parameters") or {"type": "object", "properties": {}},
        },
    }


def _post_json(
    opener: Any,
    url: str,
    payload: dict[str, Any],
    settings: Settings,
    *,
    stream: bool,
    on_event: Callable[[dict[str, Any]], None] | None,
    stream_reader: Callable[..., ModelResponse],
) -> ModelResponse | dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {settings.require_api_key()}",
            "Content-Type": "application/json",
        },
    )
    try:
        response = opener(request, timeout=settings.request_timeout)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise ModelError(f"模型请求失败 HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise ModelError(f"无法连接模型服务: {exc.reason}") from exc

    with response:
        if stream:
            return stream_reader(response, on_event)
        return json.loads(response.read().decode("utf-8"))


def _response_from_object(raw: dict[str, Any]) -> ModelResponse:
    status = str(raw.get("status") or "")
    error = None
    if isinstance(raw.get("error"), dict):
        error = str(raw["error"].get("message") or raw["error"])
    elif status == "failed":
        error = "模型响应失败"
    return ModelResponse(
        status=status or "completed",
        output=list(raw.get("output") or []),
        usage=raw.get("usage"),
        error=error,
        raw=raw,
    )


def _chat_response_from_object(raw: dict[str, Any]) -> ModelResponse:
    if isinstance(raw.get("error"), dict):
        return ModelResponse(
            status="failed",
            output=[],
            usage=raw.get("usage"),
            error=str(raw["error"].get("message") or raw["error"]),
            raw=raw,
        )
    choices = raw.get("choices") or []
    message = (choices[0] or {}).get("message") if choices else {}
    return ModelResponse(
        status="completed",
        output=_chat_message_to_output(message or {}),
        usage=raw.get("usage"),
        raw=raw,
    )


def _chat_message_to_output(message: dict[str, Any]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    reasoning = message.get("reasoning_content") or message.get("reasoning")
    if isinstance(reasoning, str) and reasoning.strip():
        output.append({"type": "reasoning", "content": [{"type": "reasoning_text", "text": reasoning}]})
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        output.append(
            {
                "type": "function_call",
                "call_id": str(call.get("id") or ""),
                "name": str(function.get("name") or ""),
                "arguments": function.get("arguments") or "{}",
            }
        )
    content = message.get("content")
    if isinstance(content, str) and content.strip():
        output.append({"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": content}]})
    return output


def _read_stream(response: Any, on_event: Callable[[dict[str, Any]], None] | None) -> ModelResponse:
    return _read_responses_stream(response, on_event)


def _read_responses_stream(response: Any, on_event: Callable[[dict[str, Any]], None] | None) -> ModelResponse:
    final: dict[str, Any] | None = None
    buffer = ""
    while True:
        chunk = response.read(4096)
        if not chunk:
            break
        buffer += chunk.decode("utf-8", errors="replace")
        while "\n\n" in buffer:
            block, buffer = buffer.split("\n\n", 1)
            event = _parse_sse_block(block)
            if event is None:
                continue
            if on_event is not None:
                on_event(event)
            event_type = event.get("type")
            if event_type in {"response.completed", "response.incomplete", "response.failed"}:
                nested = event.get("response")
                if isinstance(nested, dict):
                    final = nested
    if buffer.strip():
        event = _parse_sse_block(buffer)
        if event and event.get("type") in {"response.completed", "response.incomplete", "response.failed"}:
            nested = event.get("response")
            if isinstance(nested, dict):
                final = nested
    if final is None:
        raise ModelError("流式响应在完成前关闭")
    return _response_from_object(final)


def _read_chat_stream(response: Any, on_event: Callable[[dict[str, Any]], None] | None) -> ModelResponse:
    reasoning = ""
    content = ""
    tool_calls: dict[int, dict[str, Any]] = {}
    usage = None
    buffer = ""
    while True:
        chunk = response.read(4096)
        if not chunk:
            break
        buffer += chunk.decode("utf-8", errors="replace")
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            event = _parse_chat_sse_line(line)
            if event is None:
                continue
            if event.get("usage"):
                usage = event.get("usage")
            choice = ((event.get("choices") or [{}])[0]) or {}
            delta = choice.get("delta") or {}
            reasoning_delta = delta.get("reasoning_content") or ""
            content_delta = delta.get("content") or ""
            if reasoning_delta:
                reasoning += reasoning_delta
                if on_event:
                    on_event({"type": "response.reasoning_text.delta", "delta": reasoning_delta})
            if content_delta:
                content += content_delta
                if on_event:
                    on_event({"type": "response.output_text.delta", "delta": content_delta})
            for call in delta.get("tool_calls") or []:
                index = int(call.get("index") or 0)
                current = tool_calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
                if call.get("id"):
                    current["id"] = call["id"]
                function = call.get("function") or {}
                if function.get("name"):
                    current["name"] += function["name"]
                if function.get("arguments"):
                    current["arguments"] += function["arguments"]
    message: dict[str, Any] = {"role": "assistant", "content": content, "reasoning_content": reasoning}
    if tool_calls:
        message["tool_calls"] = [
            {
                "id": item["id"],
                "type": "function",
                "function": {"name": item["name"], "arguments": item["arguments"] or "{}"},
            }
            for _, item in sorted(tool_calls.items())
        ]
        if on_event:
            for call in message["tool_calls"]:
                on_event(
                    {
                        "type": "response.output_item.done",
                        "item": {
                            "type": "function_call",
                            "call_id": call["id"],
                            "name": call["function"]["name"],
                            "arguments": call["function"]["arguments"],
                        },
                    }
                )
    return ModelResponse(status="completed", output=_chat_message_to_output(message), usage=usage, raw=message)


def _parse_sse_block(block: str) -> dict[str, Any] | None:
    data_lines = []
    for line in block.splitlines():
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    if not data_lines:
        return None
    payload = "\n".join(data_lines)
    if not payload or payload == "[DONE]":
        return None
    try:
        parsed = json.loads(payload)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _parse_chat_sse_line(line: str) -> dict[str, Any] | None:
    text = line.strip()
    if not text.startswith("data:"):
        return None
    payload = text[5:].strip()
    if not payload or payload == "[DONE]":
        return None
    try:
        parsed = json.loads(payload)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = []
    for part in content:
        if isinstance(part, dict) and isinstance(part.get("text"), str):
            parts.append(part["text"])
        elif isinstance(part, str):
            parts.append(part)
    return "".join(parts)
