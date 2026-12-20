from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from harness.runtime import REASONING_LEVELS, AgentRuntime
from harness.session import Session

HELP = """命令：
  /help                 显示帮助
  /think                查看当前思考程度
  /think none|low|high|max
                        调整模型思考程度
  /new                  新建会话
  /resume               打开历史对话，上下选择后回车进入
  /resume <id|编号>     直接回到指定历史对话
  /session <id>         切换到指定会话，不存在则新建
  /sessions             列出已保存的会话
  /todos                查看当前会话待办
  /context              查看上下文 token 估算与预算
  /trace                查看最近的工具调用记录
  /exit                 退出

直接输入文字就会发给当前会话。两个会话的历史和待办互不影响。
"""

COMMAND_HINTS = (
    ("/help", "显示帮助"),
    ("/think", "调整思考程度"),
    ("/new", "新建会话"),
    ("/resume", "选择历史对话"),
    ("/sessions", "列出已保存的会话"),
    ("/todos", "查看当前待办"),
    ("/context", "查看上下文用量"),
    ("/trace", "查看工具调用记录"),
    ("/exit", "退出"),
)


@dataclass
class CommandResult:
    handled: bool
    message: str = ""
    exit: bool = False
    session: Session | None = None
    switched: bool = False
    open_history: bool = False


def matching_commands(prefix: str) -> list[tuple[str, str]]:
    text = prefix.strip()
    if not text.startswith("/"):
        return []
    token = text.split(maxsplit=1)[0]
    return [item for item in COMMAND_HINTS if item[0].startswith(token)]


def format_history(runtime: AgentRuntime) -> str:
    rows = runtime.list_sessions()
    if not rows:
        return "还没有历史对话。"
    lines = []
    for index, item in enumerate(rows, start=1):
        lines.append(f"{index}. {history_label(item)}")
    return "\n".join(lines)


def history_label(item: dict) -> str:
    preview = str(item.get("preview") or item.get("session_id") or "")
    if len(preview) > 42:
        preview = preview[:42] + "…"
    return preview


def apply_command(runtime: AgentRuntime, session: Session | None, text: str) -> CommandResult:
    raw = text.strip()
    if not raw.startswith("/"):
        return CommandResult(handled=False)
    parts = raw.split(maxsplit=1)
    command = parts[0].lower()
    argument = parts[1].strip() if len(parts) == 2 else ""

    if command in {"/exit", "/quit"}:
        return CommandResult(handled=True, exit=True)
    if command == "/help":
        return CommandResult(handled=True, message=HELP)
    if command in {"/think", "/reasoning", "/effort"}:
        return _think(runtime, argument)
    if command == "/new":
        new_session = runtime.open_session(_new_session_id())
        return CommandResult(
            handled=True,
            message=f"已新建会话 {new_session.session_id}",
            session=new_session,
            switched=True,
        )
    if command == "/sessions":
        return CommandResult(handled=True, message=format_history(runtime))
    if command in {"/resume", "/session"}:
        if not argument:
            if command == "/resume":
                if not runtime.list_sessions():
                    return CommandResult(handled=True, message="还没有保存的历史对话。输入 /new 开始新会话。")
                return CommandResult(handled=True, open_history=True)
            return CommandResult(handled=True, message="用法: /session <id>")
        session_id = _resolve_session_id(runtime, argument, create_missing=command == "/session")
        if session_id is None:
            return CommandResult(handled=True, message=f"找不到历史对话 {argument}。输入 /resume 打开列表。")
        loaded = runtime.open_session(session_id)
        return CommandResult(
            handled=True,
            session=loaded,
            switched=True,
        )
    if command == "/todos":
        if session is None:
            return CommandResult(handled=True, message="还没有进入会话。先 /new 或 /resume。")
        if not session.todos:
            return CommandResult(handled=True, message="当前会话没有待办。")
        lines = []
        for item in session.todos:
            mark = "x" if item.get("done") else " "
            lines.append(f"[{mark}] {item.get('id')}. {item.get('text')}")
        return CommandResult(handled=True, message="\n".join(lines))
    if command == "/context":
        if session is None:
            return CommandResult(handled=True, message="还没有进入会话。先 /new 或 /resume。")
        from harness.context import estimate_history_tokens

        turns = sum(1 for item in session.history if item.get("role") == "user")
        return CommandResult(
            handled=True,
            message=(
                f"用户 {session.user_id} · 会话 {session.session_id}\n"
                f"历史 {turns} 轮，估算 {estimate_history_tokens(session)} tokens"
                f"（预算 {runtime.settings.max_context_tokens}，超限自动压缩）\n"
                f"摘要 {len(session.summary)} 字，待办 {len(session.todos)} 条"
            ),
        )
    if command == "/trace":
        if session is None:
            return CommandResult(handled=True, message="还没有进入会话。先 /new 或 /resume。")
        records = runtime.trace_log(session.session_id, session.user_id).tail(12)
        if not records:
            return CommandResult(handled=True, message="当前会话还没有记录。")
        body = "\n".join(
            f"{record.get('event')}  {record.get('tool') or record.get('text') or record.get('error') or ''}"
            for record in records
        )
        return CommandResult(handled=True, message=body)
    return CommandResult(handled=True, message="未知命令。输入 /help 查看可用命令。")


def _think(runtime: AgentRuntime, argument: str) -> CommandResult:
    current = runtime.settings.reasoning_effort
    levels = " / ".join(REASONING_LEVELS)
    if not argument:
        return CommandResult(handled=True, message=f"当前思考程度是 {current}。可选：{levels}")
    try:
        value = runtime.set_reasoning_effort(argument)
    except ValueError as exc:
        return CommandResult(handled=True, message=str(exc))
    return CommandResult(handled=True, message=f"思考程度已改为 {value}")


def _resolve_session_id(runtime: AgentRuntime, argument: str, *, create_missing: bool) -> str | None:
    rows = runtime.list_sessions()
    if argument.isdigit():
        index = int(argument)
        if 1 <= index <= len(rows):
            return str(rows[index - 1]["session_id"])
        if not create_missing:
            return None
    known = {str(item["session_id"]) for item in rows}
    if argument in known or create_missing:
        return argument
    return None


def _new_session_id() -> str:
    return "win-" + datetime.now().strftime("%m%d-%H%M%S")
