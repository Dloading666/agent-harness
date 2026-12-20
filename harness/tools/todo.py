from __future__ import annotations

from harness.tools.registry import ToolContext, ToolSpec, object_schema


def _next_id(todos: list[dict]) -> int:
    return max((int(item["id"]) for item in todos), default=0) + 1


def _render(todos: list[dict]) -> str:
    if not todos:
        return "当前窗口没有待办。"
    lines = []
    for item in todos:
        mark = "x" if item["done"] else " "
        lines.append(f"[{mark}] {item['id']}. {item['text']}")
    return "\n".join(lines)


def manage_todo(arguments: dict, context: ToolContext) -> str:
    action = str(arguments["action"])
    todos = context.todos
    if action == "list":
        return _render(todos)
    if action == "add":
        text = str(arguments.get("text") or "").strip()
        if not text:
            return "add 需要 text。"
        todos.append({"id": _next_id(todos), "text": text, "done": False})
        return f"已添加待办 {todos[-1]['id']}：{text}\n{_render(todos)}"
    if action in {"complete", "delete"}:
        raw_id = arguments.get("id")
        try:
            todo_id = int(raw_id)
        except (TypeError, ValueError):
            return f"{action} 需要整数 id。"
        match = next((item for item in todos if int(item["id"]) == todo_id), None)
        if match is None:
            return f"当前窗口没有 id={todo_id} 的待办。"
        if action == "complete":
            match["done"] = True
            return f"已完成待办 {todo_id}。\n{_render(todos)}"
        todos.remove(match)
        return f"已删除待办 {todo_id}。\n{_render(todos)}"
    return "action 只能是 add、list、complete、delete。"


def todo_tool() -> ToolSpec:
    return ToolSpec(
        name="todo",
        description=(
            "管理当前窗口的待办。action=add 时提供 text；list 列出全部；"
            "complete 或 delete 时提供 id。待办只属于当前 session，不会写到别的窗口。"
        ),
        parameters=object_schema(
            {
                "action": {
                    "type": "string",
                    "enum": ["add", "list", "complete", "delete"],
                    "description": "要执行的操作",
                },
                "text": {"type": "string", "description": "待办内容，add 时必填"},
                "id": {"type": "integer", "description": "待办编号，complete 和 delete 时必填"},
            },
            ["action"],
        ),
        retryable=False,
        handler=manage_todo,
    )
