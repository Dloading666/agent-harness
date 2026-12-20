from __future__ import annotations

from harness.session import Session


def recall(session: Session) -> str:
    """Build the session snapshot recalled at the start of every model request.

    Timing: before each sampling request, after the latest user message is stored.
    Placement: a system message at the front of the model input, after the older
    summary and before the raw recent history.
    Scope: only the current session's todos and summary. Other windows stay out.
    """
    if session.todos:
        lines = []
        for item in session.todos:
            mark = "已完成" if item.get("done") else "未完成"
            lines.append(f"- [{mark}] {item.get('id')}. {item.get('text')}")
        todo_block = "\n".join(lines)
    else:
        todo_block = "（空）"
    summary = session.summary.strip() or "（无）"
    return (
        f"当前窗口: {session.session_id}\n"
        f"较早对话摘要:\n{summary}\n"
        f"当前待办:\n{todo_block}\n"
        "这些状态只属于这个窗口。不要读取或修改其他窗口。"
    )
