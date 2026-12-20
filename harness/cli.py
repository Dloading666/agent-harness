from __future__ import annotations

import argparse
import os
import sys
import unicodedata

try:
    import select
    import termios
    import tty
except ImportError:  # Windows 没有 termios/tty，历史选择改走 msvcrt
    select = termios = tty = None  # type: ignore[assignment]
from datetime import datetime
from pathlib import Path

from harness import __version__
from harness.commands import apply_command, history_label
from harness.config import Settings
from harness.runtime import AgentRuntime, StepView
from harness.session import Session


class _Style:
    """逐行模式的配色。非终端、NO_COLOR 或 TERM=dumb 时自动关闭，
    保证管道/重定向拿到的是干净文本。"""

    def __init__(self, enabled: bool | None = None) -> None:
        if enabled is None:
            enabled = (
                sys.stdout.isatty()
                and "NO_COLOR" not in os.environ
                and os.environ.get("TERM") != "dumb"
            )
            if enabled and sys.platform == "win32":
                os.system("")  # 让 Windows 控制台处理 ANSI 转义序列
        self.enabled = enabled

    def _wrap(self, code: str, text: str) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if self.enabled else text

    def accent(self, text: str) -> str:
        return self._wrap("38;5;75", text)

    def tool(self, text: str) -> str:
        return self._wrap("38;5;80", text)

    def ok(self, text: str) -> str:
        return self._wrap("38;5;114", text)

    def error(self, text: str) -> str:
        return self._wrap("38;5;210", text)

    def dim(self, text: str) -> str:
        return self._wrap("38;5;245", text)

    def bold(self, text: str) -> str:
        return self._wrap("1", text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="harness",
        description="一个从零实现的命令行 Agent，按配置文件里的协议、地址和模型完成小任务。",
    )
    parser.add_argument("prompt", nargs="*", help="直接执行一次任务后退出；省略则进入对话窗口")
    parser.add_argument("-s", "--session", default="", help="会话 id，省略时自动生成")
    parser.add_argument("--user", default="", help="用户 id，多用户隔离；省略时用配置或 local")
    parser.add_argument("--no-stream", action="store_true", help="关闭流式输出")
    parser.add_argument("--plain", action="store_true", help="使用逐行交互，不打开对话窗口")
    parser.add_argument("--config", default="", help="配置文件路径，默认读取 harness.toml")
    parser.add_argument("--version", action="version", version=f"harness {__version__}")
    args = parser.parse_args(argv)

    try:
        settings = Settings.load(
            stream=not args.no_stream,
            config_path=Path(args.config) if args.config else None,
        )
        settings.require_api_key()
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    if args.user:
        from dataclasses import replace

        settings = replace(settings, user_id=args.user)
    runtime = AgentRuntime(settings)

    if args.prompt:
        session = runtime.open_session(args.session or _new_session_id())
        runtime.store.save(session)
        return _run_once(runtime, session, " ".join(args.prompt))

    session = runtime.open_session(args.session or _new_session_id())

    if not args.plain and sys.stdin.isatty() and sys.stdout.isatty():
        try:
            from harness.tui import run_tui
        except ImportError:
            print("对话窗口需要 textual。请先执行: .venv/bin/pip install textual", file=sys.stderr)
            return 1
        run_tui(runtime, session)
        return 0

    return _plain_loop(runtime, session)


def _plain_loop(runtime: AgentRuntime, session: Session) -> int:
    style = _Style()
    print(
        style.accent("◆ harness")
        + style.dim(f" · {runtime.settings.model} · 会话 {session.session_id}")
    )
    print(style.dim("输入任务开始，/help 查看命令，/exit 退出"))
    prompt = style.accent("❯") + " "
    if style.enabled:
        # 让 readline 知道颜色码不占宽度，光标才不会错位
        prompt = "\x01" + style.accent("❯") + "\x02 "
    while True:
        try:
            line = input(prompt).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line.startswith("/"):
            result = apply_command(runtime, session, line)
            if result.exit:
                return 0
            if result.open_history:
                chosen = _pick_history(runtime.list_sessions())
                if chosen:
                    result = apply_command(runtime, session, f"/resume {chosen}")
                else:
                    continue
            if result.switched and result.session is not None:
                session = result.session
            if result.message:
                print(style.dim(result.message))
            continue
        code = _run_once(runtime, session, line)
        if code != 0:
            return code
    return 0


def _run_once(runtime: AgentRuntime, session: Session, text: str) -> int:
    printer = _Printer(stream=runtime.settings.stream)
    result = runtime.run(session, text, on_step=printer.step, on_event=printer.event)
    printer.finish(result.answer, result.stopped_reason)
    return 0 if result.stopped_reason != "model_error" else 1


class _Printer:
    def __init__(self, stream: bool) -> None:
        self.stream = stream
        self.style = _Style()
        self._text_started = False
        self._thinking = False

    def event(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "harness.status":
            if event.get("phase") in {"thinking", "narrating"}:
                print(self.style.dim(f"… {event.get('text')}"), flush=True)
            return
        if kind == "harness.tool_start":
            print(
                "  " + self.style.accent("→") + " " + self.style.dim(str(event.get("text") or "")),
                flush=True,
            )
            return
        if kind == "harness.tool_end":
            result = str(event.get("result") or "")
            lines = result.splitlines() or [""]
            print("  " + self.style.ok("✓") + " " + self.style.dim(lines[0]), flush=True)
            for extra in lines[1:]:
                print("    " + self.style.dim(extra), flush=True)
            return
        if not self.stream:
            return
        if kind == "response.reasoning_text.delta":
            if not self._thinking:
                print(self.style.dim("思考 "), end="", flush=True)
                self._thinking = True
            print(event.get("delta") or "", end="", flush=True)
        elif kind == "response.output_text.delta":
            if self._thinking:
                print()
                self._thinking = False
            if not self._text_started:
                print(self.style.tool("●") + " ", end="", flush=True)
                self._text_started = True
            print(event.get("delta") or "", end="", flush=True)
        elif kind == "response.output_item.done":
            item = event.get("item") or {}
            if item.get("type") == "function_call" and (self._thinking or self._text_started):
                print()
                self._thinking = False
                self._text_started = False

    def step(self, view: StepView) -> None:
        if view.tool_name and not self.stream:
            if view.message:
                print(self.style.dim(view.message))
            return
        if not view.tool_name and not self.stream:
            for thought in view.thoughts:
                print(self.style.dim(f"思考 {thought}"))

    def finish(self, answer: str, reason: str) -> None:
        if self._thinking or self._text_started:
            print()
        if reason == "model_error":
            print(self.style.error("✗ " + answer))
        elif reason == "max_steps" or not self._text_started:
            print(self.style.tool("●") + " " + answer)


def _pick_history(rows: list[dict]) -> str | None:
    if not rows:
        print("还没有保存的历史对话。")
        return None
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print(format_history_lines(rows))
        return None
    if termios is None:  # Windows
        return _pick_history_windows(rows)
    index = 0
    fd = sys.stdin.fileno()
    previous = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        sys.stdout.write("\x1b[?25l")
        _draw_history_box(rows, index, redraw=False)
        while True:
            key = sys.stdin.read(1)
            if key == "\x1b":
                if not select.select([sys.stdin], [], [], 0.05)[0]:
                    return None
                sequence = sys.stdin.read(2)
                if sequence == "[A":
                    index = (index - 1) % len(rows)
                elif sequence == "[B":
                    index = (index + 1) % len(rows)
                else:
                    return None
            elif key in {"\r", "\n"}:
                return str(rows[index]["session_id"])
            elif key in {"q", "\x03"}:
                return None
            _draw_history_box(rows, index, redraw=True)
    finally:
        _clear_history_box(len(rows))
        sys.stdout.write("\x1b[?25h")
        sys.stdout.flush()
        termios.tcsetattr(fd, termios.TCSADRAIN, previous)


def _pick_history_windows(rows: list[dict]) -> str | None:
    import msvcrt

    index = 0
    sys.stdout.write("\x1b[?25l")
    try:
        _draw_history_box(rows, index, redraw=False)
        while True:
            key = msvcrt.getwch()
            if key in {"\x00", "\xe0"}:  # 方向键前导符
                code = msvcrt.getwch()
                if code == "H":  # ↑
                    index = (index - 1) % len(rows)
                elif code == "P":  # ↓
                    index = (index + 1) % len(rows)
                else:
                    continue
            elif key in {"\r", "\n"}:
                return str(rows[index]["session_id"])
            elif key in {"q", "\x1b", "\x03"}:
                return None
            else:
                continue
            _draw_history_box(rows, index, redraw=True)
    finally:
        _clear_history_box(len(rows))
        sys.stdout.write("\x1b[?25h")
        sys.stdout.flush()


def format_history_lines(rows: list[dict]) -> str:
    lines = ["历史对话："]
    for index, item in enumerate(rows, start=1):
        lines.append(f"  {index}. {history_label(item)}")
    return "\n".join(lines)


def _display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _fit(text: str, width: int) -> str:
    """按终端显示宽度截断并补齐（中文占两列）。"""
    out = ""
    used = 0
    for ch in text:
        step = 2 if unicodedata.east_asian_width(ch) in "WF" else 1
        if used + step > width:
            break
        out += ch
        used += step
    return out + " " * (width - used)


def _history_box_lines(rows: list[dict], index: int) -> list[str]:
    inner = min(max(_display_width(history_label(item)) for item in rows) + 4, 76)
    inner = max(inner, _display_width(" ↑↓ 选择   Enter 进入   Esc 关闭 "))
    title = " 历史对话 "
    top = "╭" + title + "─" * max(0, inner - _display_width(title)) + "╮"
    body = []
    for position, item in enumerate(rows):
        mark = "▸" if position == index else " "
        body.append("│" + _fit(f" {mark} {history_label(item)}", inner) + "│")
    help_line = "│" + _fit(" ↑↓ 选择   Enter 进入   Esc 关闭 ", inner) + "│"
    bottom = "╰" + "─" * inner + "╯"
    return [top, *body, help_line, bottom]


def _draw_history_box(rows: list[dict], index: int, *, redraw: bool) -> None:
    lines = _history_box_lines(rows, index)
    style = _Style()
    if style.enabled:
        lines = [
            style.accent(line) if position == index + 1 else style.dim(line)
            for position, line in enumerate(lines)
        ]
    if redraw:
        sys.stdout.write(f"\x1b[{len(lines)}A")
    sys.stdout.write("\n".join(lines) + "\n")
    sys.stdout.flush()


def _clear_history_box(row_count: int) -> None:
    height = row_count + 3
    sys.stdout.write(f"\x1b[{height}A\x1b[J")


def _new_session_id() -> str:
    return "win-" + datetime.now().strftime("%m%d-%H%M%S")


if __name__ == "__main__":
    sys.exit(main())
