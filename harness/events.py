from __future__ import annotations

from typing import Any


def status_event(phase: str, text: str) -> dict[str, Any]:
    return {"type": "harness.status", "phase": phase, "text": text}


def tool_start_event(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "harness.tool_start",
        "name": name,
        "arguments": arguments,
        "text": tool_narration(name, arguments),
    }


def tool_end_event(name: str, arguments: dict[str, Any], result: str) -> dict[str, Any]:
    return {
        "type": "harness.tool_end",
        "name": name,
        "arguments": arguments,
        "result": result,
        "text": f"{name} 已完成",
    }


def tool_narration(name: str, arguments: dict[str, Any]) -> str:
    if name == "calculator":
        expression = arguments.get("expression") or ""
        return f"正在计算 {expression}".strip()
    if name == "weather":
        city = arguments.get("city") or "目标城市"
        return f"正在查询 {city} 的天气"
    if name in {"web_search", "search"}:
        query = arguments.get("query") or ""
        return f"正在联网搜索 {query}".strip()
    if name == "read_docs":
        path = arguments.get("path") or "工作区文件"
        return f"正在阅读 {path}"
    if name == "todo":
        action = arguments.get("action")
        if action == "add":
            return f"正在记下待办：{arguments.get('text') or ''}".strip()
        if action == "list":
            return "正在查看当前窗口的待办"
        if action == "complete":
            return f"正在完成待办 {arguments.get('id')}"
        if action == "delete":
            return f"正在删除待办 {arguments.get('id')}"
        return "正在更新待办"
    return f"正在执行 {name}"
