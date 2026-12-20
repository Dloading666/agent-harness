"""对话窗口（TUI）。

布局参考主流命令行 Agent：顶部一条状态栏，中间是左对齐的对话流，
底部依次是活动状态、模型信息、输入框和快捷键提示。不套边框，
靠留白、字重和一两个强调色区分层级。
"""

from __future__ import annotations

import difflib
import re
import time
import unicodedata
from contextlib import suppress
from typing import Any

from rich.markup import escape
from textual import work
from textual.app import App, ComposeResult
from textual.events import Key, Resize
from textual.containers import Center, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from harness.commands import apply_command, history_label, matching_commands
from harness.runtime import REASONING_LEVELS, AgentRuntime
from harness.session import Session

# 调色板：深蓝灰打底，亮蓝作强调色，助手标记用青蓝区分，
# 成功/错误保留绿/红两个功能色。
BG = "#090d13"
SURFACE = "#0f141d"
SURFACE_2 = "#16202e"
BORDER = "#22314a"
TEXT = "#e6edf7"
MUTED = "#9db0c6"
FAINT = "#63768e"
ACCENT = "#5ea8ff"
TOOL = "#7dd8e6"
GREEN = "#7fd08c"
RED = "#f28b82"

FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
EFFORT_LABELS = {"none": "关闭", "low": "低", "high": "高", "max": "最高"}
EFFORT_GAUGE = {
    "none": "▯▯▯▯",
    "low": "▮▯▯▯",
    "high": "▮▮▮▯",
    "max": "▮▮▮▮",
}
WELCOME_CAPS = (
    f"[{ACCENT}]☀[/{ACCENT}]  查天气      "
    f"[{ACCENT}]∑[/{ACCENT}]  做计算      "
    f"[{ACCENT}]✓[/{ACCENT}]  记待办\n"
    f"[{ACCENT}]⌕[/{ACCENT}]  检索资料    "
    f"[{ACCENT}]▤[/{ACCENT}]  阅读工作区文件"
)
WELCOME_EXAMPLES = (
    f"[{FAINT}]试试这样问[/{FAINT}]\n"
    f"[{ACCENT}]❯[/{ACCENT}] [{MUTED}]杭州天气怎么样，并记一条待办：带伞[/{MUTED}]\n"
    f"[{ACCENT}]❯[/{ACCENT}] [{MUTED}]算一下 (128 + 64) * 3，再检索一下相关资料[/{MUTED}]\n"
    f"[{ACCENT}]❯[/{ACCENT}] [{MUTED}]读一下 README，告诉我这个项目怎么运行[/{MUTED}]"
)
FOOTER_HINT = "Enter 发送   / 命令   点击工具行展开输出   Ctrl+O 展开/收起全部   Ctrl+C 退出"
PROMPT_PLACEHOLDER = "输入任务，Enter 发送 · 输入 / 查看命令"


class PromptInput(Input):
    """命令菜单打开时，上下键选、Tab 补全、Enter 确认、Esc 关闭。"""

    def on_key(self, event: Key) -> None:
        app = self.app
        if isinstance(app, ConversationApp) and app.menu_key(event.key):
            event.prevent_default()
            event.stop()


class BlockView(Static):
    """对话流里的一块；工具块点击可展开/收起输出。"""

    def __init__(self, markup: str, block_index: int, clickable: bool) -> None:
        super().__init__(markup, classes="block tool-block" if clickable else "block")
        self.block_index = block_index
        self.clickable = clickable

    def on_click(self) -> None:
        if self.clickable:
            self.app.toggle_tool_block(self.block_index)


class HistoryPicker(ModalScreen[str | None]):
    BINDINGS = [("escape", "cancel", "关闭")]

    CSS = f"""
    HistoryPicker {{
        align: center middle;
        background: {BG} 70%;
    }}
    #history-box {{
        width: 68;
        max-width: 92%;
        height: auto;
        max-height: 22;
        background: {SURFACE};
        border: round {BORDER};
        padding: 1 2;
    }}
    #history-title {{
        height: 1;
        color: {TEXT};
        text-style: bold;
    }}
    #history-subtitle {{
        height: 1;
        color: {FAINT};
        margin-bottom: 1;
    }}
    #history-list {{
        height: auto;
        max-height: 12;
        background: {SURFACE};
        border: none;
        padding: 0;
        scrollbar-size: 1 1;
    }}
    #history-list > .option-list--option {{
        padding: 0 1;
        color: {MUTED};
    }}
    #history-list > .option-list--option-highlighted {{
        background: {SURFACE_2};
        color: {TEXT};
        text-style: bold;
    }}
    #history-help {{
        height: 1;
        color: {FAINT};
        margin-top: 1;
    }}
    """

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        super().__init__()
        self.rows = rows

    def compose(self) -> ComposeResult:
        options = [
            Option(_history_option_label(item), id=str(item["session_id"]))
            for item in self.rows
        ]
        with Vertical(id="history-box"):
            yield Static("历史对话", id="history-title")
            yield Static(f"共 {len(self.rows)} 个会话，最近的在最上面", id="history-subtitle")
            yield OptionList(*options, id="history-list", markup=False)
            yield Static("↑↓ 选择    Enter 进入    Esc 关闭", id="history-help")

    def on_resize(self, event: Resize) -> None:
        # 小终端里收起示例和提示，欢迎卡才不会被裁掉
        compact = event.size.height < 28 or event.size.width < 56
        for selector in ("#welcome-examples", "#welcome-hint"):
            with suppress(Exception):
                self.query_one(selector).display = not compact

    def on_mount(self) -> None:
        self.query_one("#history-list", OptionList).focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(None if event.option.id is None else str(event.option.id))

    def action_cancel(self) -> None:
        self.dismiss(None)


def _history_option_label(item: dict[str, Any]) -> str:
    preview = history_label(item)
    meta: list[str] = []
    turns = item.get("turns")
    if isinstance(turns, int) and turns:
        meta.append(f"{turns} 轮")
    todos = item.get("todos")
    if isinstance(todos, int) and todos:
        meta.append(f"待办 {todos}")
    updated = str(item.get("updated_at") or "")
    if len(updated) >= 16:
        meta.append(updated[5:16].replace("T", " "))
    return f"{preview}    {' · '.join(meta)}" if meta else preview


class ConversationApp(App[None]):
    TITLE = "harness"
    ENABLE_COMMAND_PALETTE = False
    CSS = f"""
    Screen {{
        background: {BG};
        color: {TEXT};
        align-horizontal: center;
    }}
    #topbar {{
        width: 1fr;
        max-width: 112;
        height: 2;
        padding: 0 2;
        background: {BG};
        border-bottom: solid {BORDER};
    }}
    #brand {{
        width: 1fr;
        height: 1;
        color: {TEXT};
        text-style: bold;
    }}
    #session-label {{
        width: auto;
        height: 1;
        color: {FAINT};
    }}
    #todo-panel {{
        width: 1fr;
        max-width: 112;
        height: auto;
        padding: 1 2 0 2;
        background: {BG};
    }}
    #todo-list {{
        width: 1fr;
        height: auto;
        padding: 0 1;
        background: {SURFACE};
        border: round {BORDER};
        color: {TEXT};
    }}
    #scroll {{
        width: 1fr;
        max-width: 112;
        height: 1fr;
        padding: 1 2 0 2;
        background: {BG};
        scrollbar-size: 1 1;
        scrollbar-color: {BORDER};
        scrollbar-color-hover: {FAINT};
        scrollbar-background: {BG};
    }}
    #welcome {{
        width: 1fr;
        height: 1fr;
        align: center middle;
    }}
    #welcome-card {{
        width: 60;
        max-width: 100%;
        height: auto;
        padding: 1 3;
        background: {SURFACE};
        border-left: solid {ACCENT};
    }}
    #welcome-logo {{
        width: 1fr;
        height: 1;
        color: {ACCENT};
        text-style: bold;
        margin-bottom: 1;
    }}
    #welcome-title {{
        width: 1fr;
        height: 1;
        color: {TEXT};
        text-style: bold;
        margin-bottom: 1;
    }}
    #welcome-caps {{
        width: 1fr;
        height: 2;
        color: {TEXT};
        margin-bottom: 1;
    }}
    #welcome-examples {{
        width: 1fr;
        height: 4;
        margin-bottom: 1;
    }}
    #welcome-hint {{
        width: 1fr;
        height: 1;
        color: {FAINT};
    }}
    #transcript {{
        width: 1fr;
        height: auto;
        color: {TEXT};
        padding: 0 0 1 0;
    }}
    .block {{
        width: 1fr;
        height: auto;
        margin-bottom: 1;
    }}
    .tool-block:hover {{
        background: {SURFACE};
    }}
    #dock {{
        width: 1fr;
        max-width: 112;
        height: auto;
        padding: 0 2 1 2;
        background: {BG};
    }}
    #activity {{
        height: 1;
        background: {BG};
    }}
    #spinner {{
        width: 2;
        height: 1;
        color: {ACCENT};
        background: {BG};
    }}
    #status {{
        width: 1fr;
        height: 1;
        color: {MUTED};
        background: {BG};
    }}
    #elapsed {{
        width: auto;
        height: 1;
        color: {FAINT};
        background: {BG};
    }}
    #meta {{
        height: 1;
        margin-top: 1;
        background: {BG};
    }}
    #model {{
        width: 1fr;
        height: 1;
        color: {ACCENT};
        text-style: bold;
        background: {BG};
    }}
    #effort {{
        width: 14;
        height: 1;
        color: {MUTED};
        background: {BG};
    }}
    #effort-gauge {{
        width: 5;
        height: 1;
        color: {ACCENT};
        background: {BG};
    }}
    #hint {{
        height: auto;
        margin-top: 1;
        padding: 0 1;
        background: {SURFACE};
        border: round {BORDER};
        color: {MUTED};
    }}
    #prompt {{
        margin-top: 1;
        border: round {BORDER};
        background: {SURFACE};
        color: {TEXT};
        padding: 0 1;
    }}
    #prompt:focus {{
        border: round {ACCENT};
        background: {SURFACE_2};
    }}
    #prompt:disabled {{
        border: round {BORDER};
        background: {BG};
        color: {FAINT};
    }}
    #prompt > .input--placeholder {{
        color: {FAINT};
    }}
    #prompt > .input--cursor {{
        background: {ACCENT};
        color: {BG};
    }}
    #footer {{
        height: 1;
        margin-top: 1;
        background: {BG};
    }}
    #footer-hint {{
        width: 1fr;
        height: 1;
        color: {FAINT};
        background: {BG};
    }}
    """

    BINDINGS = [("ctrl+c", "quit", "退出"), ("ctrl+o", "toggle_tools", "展开/收起工具输出")]

    def __init__(self, runtime: AgentRuntime, session: Session) -> None:
        super().__init__()
        self.runtime = runtime
        self.session = session
        self.blocks: list[dict[str, Any]] = []
        self.busy = False
        self._stream_kind = ""
        self._stream_text = ""
        self._activity = ""
        self._frame = 0
        self._turn_started = 0.0
        self._menu_mode = ""  # "" | "command" | "think"
        self._menu_items: list[tuple[str, str]] = []
        self._menu_index = 0

    def compose(self) -> ComposeResult:
        with Horizontal(id="topbar"):
            yield Static("◆ harness · 命令行 Agent", id="brand")
            yield Static(self._session_label(), id="session-label")
        with Vertical(id="todo-panel"):
            yield Static("", id="todo-list")
        with VerticalScroll(id="scroll"):
            with Center(id="welcome"):
                with Vertical(id="welcome-card"):
                    yield Static("◆ harness", id="welcome-logo")
                    yield Static("我可以帮你做什么？", id="welcome-title")
                    yield Static(WELCOME_CAPS, id="welcome-caps")
                    yield Static(WELCOME_EXAMPLES, id="welcome-examples")
                    yield Static(
                        "直接在下面输入任务 · 以前的对话用 /resume 回去",
                        id="welcome-hint",
                    )
            yield Vertical(id="transcript")
        with Vertical(id="dock"):
            with Horizontal(id="activity"):
                yield Static("", id="spinner")
                yield Static("", id="status")
                yield Static("", id="elapsed")
            with Horizontal(id="meta"):
                yield Static(self._model_label(), id="model")
                yield Static(self._effort_label(), id="effort")
                yield Static(self._effort_gauge(), id="effort-gauge")
            yield Static("", id="hint")
            yield PromptInput(placeholder=PROMPT_PLACEHOLDER, id="prompt")
            with Horizontal(id="footer"):
                yield Static(FOOTER_HINT, id="footer-hint")

    def on_mount(self) -> None:
        self.query_one("#activity").display = False
        self.query_one("#hint").display = False
        self._refresh_todos()
        self._restore_history()
        self.query_one("#prompt", Input).focus()
        self.set_interval(0.1, self._tick_activity)

    def on_input_changed(self, event: Input.Changed) -> None:
        self._refresh_hint(event.value)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        event.input.value = ""
        self._refresh_hint()
        if not text or self.busy:
            return
        if text.startswith("/"):
            self._handle_command(text)
            return
        self._start_turn(text)

    def _start_turn(self, text: str) -> None:
        self._append_block({"kind": "user", "text": text})
        self.busy = True
        self._turn_started = time.monotonic()
        prompt = self.query_one("#prompt", Input)
        prompt.disabled = True
        prompt.placeholder = "Agent 工作中，完成后可以继续输入…"
        self._set_status("正在思考")
        self._run_turn(text)

    @work(thread=True, exclusive=True)
    def _run_turn(self, text: str) -> None:
        result = self.runtime.run(
            self.session,
            text,
            on_event=lambda event: self.call_from_thread(self._handle_event, event),
        )
        self.call_from_thread(self._finish_turn, result.answer, result.stopped_reason)

    def _handle_event(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "harness.thought":
            text = str(event.get("text") or "").strip()
            if text and not any(
                block.get("kind") == "reasoning"
                and "".join(str(block.get("text") or "").split()) == "".join(text.split())
                for block in self.blocks[-6:]
            ):
                self._flush_stream()
                self.blocks.append({"kind": "reasoning", "text": text, "live": False})
                self._render()
            return
        if kind == "harness.status":
            if str(event.get("phase") or "") in {"thinking", "narrating"}:
                self._set_status(str(event.get("text") or "正在思考"))
            return
        if kind == "response.reasoning_text.delta":
            delta = str(event.get("delta") or "")
            if delta:
                if self._stream_kind != "reasoning":
                    self._flush_stream()
                    self._stream_kind = "reasoning"
                    self._stream_text = ""
                    self.blocks.append({"kind": "reasoning", "text": "", "live": True})
                self._stream_text += delta
                self.blocks[-1]["text"] = self._stream_text
                self._render()
            self._set_status("正在思考")
            return
        if kind == "response.output_text.delta":
            delta = str(event.get("delta") or "")
            if not delta:
                return
            if self._stream_kind != "assistant":
                self._flush_stream()
                self._stream_kind = "assistant"
                self._stream_text = ""
                self.blocks.append({"kind": "assistant", "text": "", "live": True})
            self._stream_text += delta
            self.blocks[-1]["text"] = self._stream_text
            self._set_status("正在回复")
            self._render()
            return
        if kind == "response.output_item.done":
            item = event.get("item") or {}
            if item.get("type") == "function_call":
                self._flush_stream()
            return
        if kind == "harness.tool_start":
            self._flush_stream()
            for block in reversed(self.blocks):
                if block.get("kind") == "reasoning":
                    continue
                if block.get("kind") == "assistant":
                    block["kind"] = "preamble"
                break
            self.blocks.append(
                {
                    "kind": "tool",
                    "name": event.get("name"),
                    "arguments": event.get("arguments") or {},
                    "text": event.get("text") or "",
                    "result": "",
                    "running": True,
                }
            )
            self._set_status(str(event.get("text") or "正在执行工具"))
            self._render()
            return
        if kind == "harness.tool_end":
            self._flush_stream()
            for block in reversed(self.blocks):
                if block.get("kind") == "tool" and block.get("running"):
                    block["running"] = False
                    block["result"] = str(event.get("result") or "")
                    break
            self._set_status("正在思考")
            self._refresh_todos()
            self._render()

    def _finish_turn(self, answer: str, reason: str) -> None:
        self._flush_stream()
        def _norm(value: str) -> str:
            return "".join(_strip_emoji(value).split())

        streamed = None
        for block in reversed(self.blocks[-6:]):
            if block.get("kind") == "assistant" and _norm(str(block.get("text") or "")):
                streamed = block
                break
        already = False
        if streamed is not None and answer.strip():
            ratio = difflib.SequenceMatcher(
                None, _norm(str(streamed.get("text") or "")), _norm(answer)
            ).ratio()
            already = ratio > 0.85
            if already:
                streamed["text"] = answer
        if reason == "model_error":
            self.blocks.append({"kind": "error", "text": answer})
        elif answer and not already:
            self.blocks.append({"kind": "assistant", "text": answer, "live": False})
        self.busy = False
        self._set_status("")
        prompt = self.query_one("#prompt", Input)
        prompt.disabled = False
        prompt.placeholder = PROMPT_PLACEHOLDER
        prompt.focus()
        self._refresh_meta()
        self._render()

    def _handle_command(self, text: str) -> None:
        result = apply_command(self.runtime, self.session, text)
        if result.exit:
            self.exit()
            return
        if result.open_history:
            self._open_history_picker()
            return
        if result.switched and result.session is not None:
            self.session = result.session
            self.blocks = []
            self._stream_kind = ""
            self._stream_text = ""
            self._restore_history()
            self._refresh_meta()
            return
        self._refresh_meta()
        if result.message:
            self._append_block({"kind": "system", "text": result.message})

    def _open_history_picker(self) -> None:
        rows = self.runtime.list_sessions()
        if not rows:
            self._append_block({"kind": "system", "text": "还没有历史对话。"})
            return
        self.push_screen(HistoryPicker(rows), self._resume_from_picker)

    def _resume_from_picker(self, session_id: str | None) -> None:
        prompt = self.query_one("#prompt", Input)
        if session_id:
            self._handle_command(f"/resume {session_id}")
        prompt.focus()

    def _restore_history(self) -> None:
        pending_tool: dict[str, Any] | None = None
        for item in self.session.history:
            if item.get("role") == "user":
                self.blocks.append({"kind": "user", "text": str(item.get("content") or "")})
            elif item.get("role") == "assistant":
                self.blocks.append({"kind": "assistant", "text": str(item.get("content") or ""), "live": False})
            elif item.get("type") == "function_call":
                pending_tool = {
                    "kind": "tool",
                    "name": item.get("name"),
                    "arguments": item.get("arguments") or {},
                    "text": "",
                    "result": "",
                    "running": False,
                }
                self.blocks.append(pending_tool)
            elif item.get("type") == "function_call_output" and pending_tool is not None:
                pending_tool["result"] = str(item.get("output") or "")
                pending_tool = None
        self._render()

    def _append_block(self, block: dict[str, Any]) -> None:
        self.blocks.append(block)
        self._render()

    def _flush_stream(self) -> None:
        if self.blocks and self.blocks[-1].get("live"):
            self.blocks[-1]["live"] = False
        self._stream_kind = ""
        self._stream_text = ""

    def _set_status(self, text: str) -> None:
        self._activity = text
        self._paint_status()

    def _tick_activity(self) -> None:
        if not self.busy:
            return
        self._frame = (self._frame + 1) % len(FRAMES)
        self._paint_status()
        # 只有正在跑的工具/流式回复需要跟着动画重绘，避免长对话每帧全量渲染。
        if any(block.get("running") or block.get("live") for block in self.blocks[-3:]):
            self._render()

    def _paint_status(self) -> None:
        activity = self.query_one("#activity")
        activity.display = self.busy
        if self.busy:
            self.query_one("#spinner", Static).update(
                f"[{ACCENT}]{FRAMES[self._frame]}[/{ACCENT}]"
            )
            self.query_one("#status", Static).update(self._activity)
            elapsed = max(0, int(time.monotonic() - self._turn_started))
            self.query_one("#elapsed", Static).update(_format_elapsed(elapsed))

    def _refresh_hint(self, typed: str = "") -> None:
        if typed.startswith("/think ") or typed == "/think":
            prefix = typed.removeprefix("/think").strip()
            levels = [lv for lv in REASONING_LEVELS if lv.startswith(prefix)]
            if levels and typed != "/think":
                self._menu_mode = "think"
                self._menu_items = [
                    (lv, f"思考强度 {EFFORT_LABELS[lv]}" + ("（当前）" if lv == self.runtime.settings.reasoning_effort else ""))
                    for lv in levels
                ]
                self._menu_index = min(self._menu_index, len(levels) - 1)
                self._paint_menu()
                return
        if typed.startswith("/") and " " not in typed:
            hints = matching_commands(typed)
            if hints:
                if self._menu_mode != "command" or [name for name, _ in self._menu_items] != [name for name, _ in hints]:
                    self._menu_index = 0
                self._menu_mode = "command"
                self._menu_items = list(hints)
                self._paint_menu()
                return
        self._close_menu()

    def _paint_menu(self) -> None:
        hint = self.query_one("#hint", Static)
        lines = []
        for index, (name, desc) in enumerate(self._menu_items[:8]):
            selected = index == self._menu_index
            marker = f"[{ACCENT}]❯[/{ACCENT}]" if selected else " "
            style = ACCENT if selected else MUTED
            label = name if self._menu_mode == "command" else f"{name}（{EFFORT_LABELS[name]}）"
            lines.append(
                f"{marker} [{style}]{escape(label):<16}[/{style}]"
                f"[{MUTED}]{escape(desc)}[/{MUTED}]"
            )
        lines.append(f"  [{FAINT}]↑↓ 选择 · Tab 补全 · Enter 确认 · Esc 关闭[/{FAINT}]")
        hint.display = True
        hint.update("\n".join(lines))

    def _close_menu(self) -> None:
        self._menu_mode = ""
        self._menu_items = []
        self._menu_index = 0
        hint = self.query_one("#hint", Static)
        hint.display = False
        hint.update("")

    def menu_key(self, key: str) -> bool:
        if not self._menu_mode or not self._menu_items:
            return False
        if key in {"up", "down"}:
            step = -1 if key == "up" else 1
            self._menu_index = (self._menu_index + step) % len(self._menu_items)
            self._paint_menu()
            return True
        if key == "escape":
            self._close_menu()
            return True
        if key == "tab":
            self._complete_menu()
            return True
        if key == "enter":
            return self._confirm_menu()
        return False

    def _complete_menu(self) -> None:
        name = self._menu_items[self._menu_index][0]
        prompt = self.query_one("#prompt", Input)
        if self._menu_mode == "think":
            prompt.value = f"/think {name}"
        elif name == "/think":
            prompt.value = "/think "
            self._open_think_menu()
            return
        else:
            prompt.value = name
        prompt.cursor_position = len(prompt.value)

    def _confirm_menu(self) -> bool:
        name = self._menu_items[self._menu_index][0]
        prompt = self.query_one("#prompt", Input)
        if self._menu_mode == "think":
            prompt.value = ""
            self._close_menu()
            self._handle_command(f"/think {name}")
            return True
        if name == "/think":
            prompt.value = "/think "
            prompt.cursor_position = len(prompt.value)
            self._open_think_menu()
            return True
        typed = prompt.value.strip()
        if typed == name:
            return False  # 已输入完整命令，交给正常提交
        prompt.value = ""
        self._close_menu()
        self._handle_command(name)
        return True

    def _open_think_menu(self) -> None:
        self._menu_mode = "think"
        current = self.runtime.settings.reasoning_effort
        self._menu_items = [
            (lv, f"思考强度 {EFFORT_LABELS[lv]}" + ("（当前）" if lv == current else ""))
            for lv in REASONING_LEVELS
        ]
        self._menu_index = REASONING_LEVELS.index(current) if current in REASONING_LEVELS else 0
        self._paint_menu()

    def _render(self) -> None:
        empty = not self.blocks
        scroll = self.query_one("#scroll", VerticalScroll)
        follow = scroll.scroll_y >= scroll.max_scroll_y - 2
        self.query_one("#welcome").display = empty
        transcript = self.query_one("#transcript", Vertical)
        transcript.display = not empty
        transcript.remove_children()
        transcript.mount_all(
            BlockView(
                self._render_block(block),
                index,
                clickable=block.get("kind") == "tool" and not block.get("running"),
            )
            for index, block in enumerate(self.blocks)
        )
        if follow:
            self.call_after_refresh(scroll.scroll_end, animate=False)

    def toggle_tool_block(self, index: int) -> None:
        if 0 <= index < len(self.blocks):
            block = self.blocks[index]
            block["expanded"] = not block.get("expanded")
            self._render()

    def action_toggle_tools(self) -> None:
        tools = [block for block in self.blocks if block.get("kind") == "tool"]
        if not tools:
            return
        expand = not all(block.get("expanded") for block in tools)
        for block in tools:
            block["expanded"] = expand
        self._render()

    def _render_blocks(self) -> str:
        if not self.blocks:
            return ""
        return "\n\n".join(self._render_block(block) for block in self.blocks)

    def _render_block(self, block: dict[str, Any]) -> str:
        kind = block.get("kind")
        text = str(block.get("text") or "")
        if kind == "user":
            body = _indent(escape(text.strip()), "  ")
            return f"[{ACCENT}]❯[/{ACCENT}] [bold]{body}[/bold]"
        if kind == "preamble":
            body = _indent(escape(_strip_emoji(text.strip())), "  ")
            return f"[{FAINT}]•[/{FAINT}] [{MUTED}]{body}[/{MUTED}]"
        if kind == "reasoning":
            lines = [line.strip() for line in _strip_emoji(text).splitlines() if line.strip()]
            shown = lines[-3:] if block.get("live") else lines[:3]
            body = "\n".join(f"  [{FAINT} italic]{escape(line)}[/{FAINT} italic]" for line in shown)
            if len(lines) > 3:
                body += f"\n  [{FAINT}]…[/{FAINT}]"
            return body
        if kind == "assistant":
            body = _indent(_render_markdown(_strip_emoji(text.strip())), "  ")
            cursor = ""
            if block.get("live"):
                blink = "▍" if self._frame % 2 == 0 else " "
                cursor = f" [{ACCENT}]{blink}[/{ACCENT}]"
            return f"{body}{cursor}"
        if kind == "tool":
            return self._render_tool(block)
        if kind == "error":
            body = _indent(escape(text.strip()), "  ")
            return f"[{RED}]✗[/{RED}] [{RED}]{body}[/{RED}]"
        body = _indent(escape(text.strip()), "  ")
        return f"[{FAINT}]ℹ {body}[/{FAINT}]"

    def _render_tool(self, block: dict[str, Any]) -> str:
        name = str(block.get("name") or "tool")
        narration = str(block.get("text") or "").strip() or _tool_fallback(name, block.get("arguments"))
        if block.get("running"):
            return (
                f"  [{ACCENT}]{FRAMES[self._frame]}[/{ACCENT}] "
                f"[{MUTED}]{escape(narration)}[/{MUTED}]  [{FAINT}]{escape(name)}[/{FAINT}]"
            )
        done = narration.removeprefix("正在") or narration
        result = str(block.get("result") or "").strip()
        failed = _looks_like_error(result)
        mark = f"[{RED}]✗[/{RED}]" if failed else f"[{GREEN}]✓[/{GREEN}]"
        head = f"  {mark} [{MUTED}]{escape(done)}[/{MUTED}]  [{FAINT}]{escape(name)}[/{FAINT}]"
        if not result:
            return head
        color = RED if failed else FAINT
        expanded = bool(block.get("expanded"))
        if name == "todo" and not failed and not expanded:
            result = result.splitlines()[0] if result else result
        max_lines = 40 if expanded else (3 if failed else (2 if name in {"web_search", "search"} else 1))
        body = "\n".join(
            f"    [{color}]└ {escape(line)}[/{color}]" if i == 0
            else f"      [{color}]{escape(line)}[/{color}]"
            for i, line in enumerate(
                _truncate_result(result, max_lines=max_lines, max_chars=4000 if expanded else 110)
            )
        )
        hint = "收起" if expanded else "展开"
        return f"{head}  [{FAINT}]· 点击{hint}[/{FAINT}]\n{body}"

    def _refresh_meta(self) -> None:
        self.query_one("#model", Static).update(self._model_label())
        self.query_one("#effort", Static).update(self._effort_label())
        self.query_one("#effort-gauge", Static).update(self._effort_gauge())
        self.query_one("#session-label", Static).update(self._session_label())
        self._refresh_todos()

    def _model_label(self) -> str:
        return self.runtime.settings.model

    def _effort_label(self) -> str:
        effort = self.runtime.settings.reasoning_effort
        return f"思考强度 {EFFORT_LABELS.get(effort, effort)}"

    def _effort_gauge(self) -> str:
        return EFFORT_GAUGE.get(self.runtime.settings.reasoning_effort, "")

    def _session_label(self) -> str:
        return f"会话 {self.session.session_id}"

    def _refresh_todos(self) -> None:
        panel = self.query_one("#todo-panel")
        todos = self.session.todos
        panel.display = bool(todos)
        if todos:
            self.query_one("#todo-list", Static).update(_render_todo_list(todos))


def _strip_emoji(text: str) -> str:
    """去掉终端字体显示不了的 emoji/符号，避免出现菱形乱码。"""
    return "".join(
        ch for ch in text
        if ch in "°℃·—…✓○●❯└"
        or unicodedata.category(ch) not in {"So", "Sk", "Cs", "Co"}
        and ch not in "\uFE0F\u200D"
    )


def _render_todo_list(todos: list[dict[str, Any]], max_items: int = 8) -> str:
    done = sum(1 for item in todos if item.get("done"))
    lines = [f"[bold]任务清单[/bold]  [{FAINT}]{done}/{len(todos)} 已完成[/{FAINT}]"]
    for index, item in enumerate(todos[:max_items], start=1):
        text = escape(str(item.get("text") or ""))
        if item.get("done"):
            lines.append(f"[{GREEN}]✓[/{GREEN}] [{FAINT}]{index}.[/{FAINT}] [{FAINT} strike]{text}[/{FAINT} strike]")
        else:
            lines.append(f"[{FAINT}]○[/{FAINT}] [{MUTED}]{index}.[/{MUTED}] {text}")
    if len(todos) > max_items:
        lines.append(f"[{FAINT}]… 还有 {len(todos) - max_items} 项，/todos 查看全部[/{FAINT}]")
    return "\n".join(lines)


def _tool_fallback(name: str, arguments: Any) -> str:
    args = arguments if isinstance(arguments, dict) else {}
    if name == "weather":
        return f"查询 {args.get('city') or '目标城市'} 的天气"
    if name == "calculator":
        return f"计算 {args.get('expression') or ''}".strip()
    if name in {"web_search", "search"}:
        return f"联网搜索 {args.get('query') or ''}".strip()
    if name == "read_docs":
        return f"阅读 {args.get('path') or '工作区文件'}"
    if name == "todo":
        return "更新待办"
    return f"执行 {name}"


def _looks_like_error(result: str) -> bool:
    head = result[:40]
    return any(word in head for word in ("错误", "失败", "不存在", "无法", "Error", "error"))


def _truncate_result(result: str, max_lines: int = 4, max_chars: int = 320) -> list[str]:
    lines = [line.rstrip() for line in result.splitlines() if line.strip()]
    if not lines:
        return []
    shown: list[str] = []
    used = 0
    for line in lines:
        if len(shown) >= max_lines or used >= max_chars:
            break
        room = max_chars - used
        shown.append(line if len(line) <= room else line[:room] + "…")
        used += len(shown[-1])
    hidden = len(lines) - len(shown)
    if hidden > 0:
        shown.append(f"… 还有 {hidden} 行，/trace 可看完整记录")
    return shown


def _format_elapsed(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}s"
    return f"{seconds // 60}m{seconds % 60:02d}s"


def _indent(text: str, prefix: str) -> str:
    """首行不缩进（前面有标记），后续行对齐到正文列。"""
    lines = text.split("\n")
    if len(lines) == 1:
        return text
    return "\n".join([lines[0], *(prefix + line if line else line for line in lines[1:])])


_BOLD = re.compile(r"\*\*(.+?)\*\*")
_CODE = re.compile(r"`([^`]+)`")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_BULLET = re.compile(r"^(\s*)[-*]\s+(.*)$")
_QUOTE = re.compile(r"^>\s?(.*)$")


def _render_markdown(text: str) -> str:
    """把模型常用的 Markdown 轻量渲染成 Rich markup。

    只处理标题、加粗、行内代码、列表、引用和代码块；其余原样转义显示，
    避免模型输出里的方括号被当成 markup 吃掉。
    """
    out: list[str] = []
    in_code = False
    for raw in text.split("\n"):
        line = raw.rstrip()
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            out.append(f"[{TOOL}]│[/{TOOL}] [{MUTED}]{escape(line)}[/{MUTED}]")
            continue
        if not line.strip():
            out.append("")
            continue
        if set(line.strip()) <= {"-", "*", "_"} and len(line.strip()) >= 3:
            out.append(f"[{FAINT}]{'─' * 32}[/{FAINT}]")
            continue
        heading = _HEADING.match(line)
        if heading:
            out.append(f"[bold {ACCENT}]{_inline(heading.group(2))}[/bold {ACCENT}]")
            continue
        quote = _QUOTE.match(line)
        if quote:
            out.append(f"[{FAINT}]│ {_inline(quote.group(1))}[/{FAINT}]")
            continue
        bullet = _BULLET.match(line)
        if bullet:
            depth = min(len(bullet.group(1)) // 2, 3)
            out.append(f"{'  ' * depth}[{ACCENT}]•[/{ACCENT}] {_inline(bullet.group(2))}")
            continue
        out.append(_inline(line))
    return "\n".join(out)


def _inline(text: str) -> str:
    rendered = escape(text)
    rendered = _LINK.sub(
        lambda m: f"{m.group(1)} [{FAINT}]({m.group(2)})[/{FAINT}]", rendered
    )
    rendered = _BOLD.sub(r"[bold]\1[/bold]", rendered)
    rendered = _CODE.sub(
        rf"[{ACCENT} on {SURFACE_2}] \1 [/{ACCENT} on {SURFACE_2}]", rendered
    )
    return rendered


def run_tui(runtime: AgentRuntime, session: Session) -> None:
    ConversationApp(runtime, session).run()
