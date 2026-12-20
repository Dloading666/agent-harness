from __future__ import annotations

import asyncio
import tempfile
import time
import unittest
from pathlib import Path

from textual.widgets import OptionList

from harness.runtime import AgentRuntime
from harness.cli import _Style, _display_width, _history_box_lines
from harness.tui import ConversationApp, HistoryPicker, _render_markdown, _truncate_result
from tests.test_agent import FakeClient, _message, _settings, _tool_then_answer


class StreamingFakeClient(FakeClient):
    def complete(self, **kwargs):
        on_event = kwargs.get("on_event")
        response = super().complete(**kwargs)
        if on_event is None:
            return response
        for item in response.output:
            if item.get("type") == "message":
                text = item["content"][0]["text"]
                on_event({"type": "response.output_text.delta", "delta": text})
            on_event({"type": "response.output_item.done", "item": item})
        return response


class TuiTests(unittest.TestCase):
    def test_input_box_shows_tool_progress_and_final_answer(self) -> None:
        asyncio.run(self._exercise())

    async def _exercise(self) -> None:
        root = Path(tempfile.mkdtemp())
        client = StreamingFakeClient(
            _tool_then_answer("weather", {"city": "杭州"}, "杭州今晚有小雨，记得带伞。")
        )
        runtime = AgentRuntime(_settings(root), client=client)
        session = runtime.open_session("window-1")
        app = ConversationApp(runtime, session)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.click("#prompt")
            await pilot.press(*"杭州天气怎么样")
            await pilot.press("enter")
            for _ in range(40):
                if not app.busy and any(block.get("kind") == "assistant" for block in app.blocks):
                    break
                await pilot.pause(0.05)
            transcript = app._render_blocks()
            activity_visible = app.query_one("#activity").display
        self.assertIn("杭州天气怎么样", transcript)
        self.assertIn("查询 杭州 的天气", transcript)
        self.assertNotIn("正在查询", transcript)
        self.assertIn("小雨", transcript)
        self.assertFalse(activity_visible)
        self.assertFalse(app.busy)

    def test_slash_commands_change_thinking_and_resume_history(self) -> None:
        asyncio.run(self._commands())

    async def _commands(self) -> None:
        root = Path(tempfile.mkdtemp())
        runtime = AgentRuntime(_settings(root), client=FakeClient([_message("旧回答")]))
        old = runtime.open_session("window-1")
        runtime.run(old, "以前的问题")
        fresh = runtime.open_session("window-new")
        app = ConversationApp(runtime, fresh)
        async with app.run_test(size=(110, 36)) as pilot:
            self.assertEqual(app._render_blocks(), "")
            self.assertTrue(app.query_one("#welcome").display)
            self.assertIn("我可以帮你", str(app.query_one("#welcome-title").content))
            self.assertIn("查天气", str(app.query_one("#welcome-caps").content))
            self.assertIn("试试这样问", str(app.query_one("#welcome-examples").content))
            self.assertEqual(str(app.query_one("#model").content), "deepseek-flash")
            self.assertIn("思考强度", str(app.query_one("#effort").content))
            self.assertIn("高", str(app.query_one("#effort").content))
            self.assertEqual(str(app.query_one("#effort-gauge").content), "▮▮▮▯")
            await pilot.click("#prompt")
            await pilot.press(*"/think", "space", *"max")
            await pilot.press("enter")
            await pilot.pause(0.05)
            self.assertEqual(runtime.settings.reasoning_effort, "max")
            self.assertIn("最高", str(app.query_one("#effort").content))
            self.assertEqual(str(app.query_one("#effort-gauge").content), "▮▮▮▮")
            await pilot.press(*"/resume", "space", *"1")
            await pilot.press("enter")
            await pilot.pause(0.05)
            transcript = app._render_blocks()
        self.assertEqual(app.session.session_id, "window-1")
        self.assertIn("以前的问题", transcript)

    def test_resume_picker_moves_with_arrows_and_enters_the_session(self) -> None:
        asyncio.run(self._picker())

    async def _picker(self) -> None:
        root = Path(tempfile.mkdtemp())
        runtime = AgentRuntime(_settings(root), client=FakeClient([_message("旧回答")]))
        older = runtime.open_session("window-1")
        runtime.run(older, "以前的问题")
        newer = runtime.open_session("window-2")
        newer.append({"role": "user", "content": "较新的问题"})
        runtime.store.save(newer)
        app = ConversationApp(runtime, newer)
        async with app.run_test(size=(110, 36)) as pilot:
            await pilot.click("#prompt")
            await pilot.press(*"/resume")
            await pilot.press("enter")
            await pilot.pause(0.1)
            picker = app.screen
            options = picker.query_one("#history-list", OptionList)
            self.assertEqual(options.option_count, 2)
            self.assertEqual(options.highlighted, 0)
            await pilot.press("down")
            await pilot.pause(0.05)
            self.assertEqual(options.highlighted, 1)
            await pilot.press("enter")
            await pilot.pause(0.1)
            self.assertNotIsInstance(app.screen, HistoryPicker)
            self.assertEqual(app.session.session_id, "window-1")
            self.assertIn("以前的问题", app._render_blocks())

    def test_busy_status_shows_activity_animation(self) -> None:
        asyncio.run(self._busy())

    async def _busy(self) -> None:
        root = Path(tempfile.mkdtemp())
        client = SlowClient([_message("算好了。")])
        runtime = AgentRuntime(_settings(root), client=client)
        app = ConversationApp(runtime, runtime.open_session("calc"))
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.click("#prompt")
            await pilot.press(*"算一下")
            await pilot.press("enter")
            seen_busy = False
            for _ in range(30):
                status = str(app.query_one("#status").content)
                spinner = app.query_one("#spinner")
                if app.busy and spinner.display and "正在思考" in status:
                    seen_busy = True
                    break
                await pilot.pause(0.05)
            for _ in range(40):
                if not app.busy:
                    break
                await pilot.pause(0.05)
        self.assertTrue(seen_busy)
        self.assertFalse(app.busy)


class SlowClient(FakeClient):
    def complete(self, **kwargs):
        time.sleep(0.35)
        return super().complete(**kwargs)


class EventTests(unittest.TestCase):
    def test_runtime_emits_thinking_tool_and_done_status(self) -> None:
        root = Path(tempfile.mkdtemp())
        client = FakeClient(_tool_then_answer("calculator", {"expression": "1+1"}, "结果是 2。"))
        runtime = AgentRuntime(_settings(root), client=client)
        events: list[dict] = []
        runtime.run(runtime.open_session("calc"), "算一下 1+1", on_event=events.append)
        kinds = [event.get("type") for event in events]
        self.assertIn("harness.status", kinds)
        self.assertIn("harness.tool_start", kinds)
        self.assertIn("harness.tool_end", kinds)
        start = next(event for event in events if event.get("type") == "harness.tool_start")
        self.assertEqual(start["text"], "正在计算 1+1")


class RenderTests(unittest.TestCase):
    def test_markdown_bold_code_bullet_and_heading(self) -> None:
        rendered = _render_markdown("## 结论\n今晚有**小雨**，记得带 `伞`。\n- 看雷达图")
        self.assertIn("[bold]小雨[/bold]", rendered)
        self.assertIn("伞", rendered)
        self.assertNotIn("**", rendered)
        self.assertNotIn("`", rendered)
        self.assertIn("•[/", rendered)
        self.assertIn("看雷达图", rendered)
        self.assertIn("结论", rendered)
        self.assertNotIn("##", rendered)

    def test_markdown_escapes_brackets_and_keeps_code_block(self) -> None:
        rendered = _render_markdown("列表 [1, 2] 不是链接\n```\nprint('[x]')\n```")
        self.assertIn("[1, 2]", rendered)
        self.assertIn("print", rendered)
        self.assertNotIn("```", rendered)

    def test_long_tool_result_is_truncated_with_hint(self) -> None:
        lines = _truncate_result("\n".join(f"第 {i} 行" for i in range(10)))
        self.assertEqual(len(lines), 5)
        self.assertIn("还有 6 行", lines[-1])

    def test_slash_hint_panel_lists_matching_commands(self) -> None:
        asyncio.run(self._hint())

    async def _hint(self) -> None:
        root = Path(tempfile.mkdtemp())
        runtime = AgentRuntime(_settings(root), client=FakeClient([_message("好")]))
        app = ConversationApp(runtime, runtime.open_session("window-1"))
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.click("#prompt")
            await pilot.press(*"/re")
            await pilot.pause(0.05)
            hint = app.query_one("#hint")
            self.assertTrue(hint.display)
            self.assertIn("/resume", str(hint.content))
            await pilot.press("space")
            await pilot.pause(0.05)
            self.assertFalse(app.query_one("#hint").display)


class PlainStyleTests(unittest.TestCase):
    def test_style_disabled_returns_plain_text(self) -> None:
        self.assertEqual(_Style(enabled=False).accent("◆"), "◆")
        self.assertIn("\x1b[", _Style(enabled=True).accent("◆"))

    def test_history_box_rows_share_display_width(self) -> None:
        rows = [
            {"preview": "杭州天气怎么样，并记一条待办", "session_id": "w1"},
            {"preview": "hi", "session_id": "w2"},
        ]
        lines = _history_box_lines(rows, 0)
        self.assertTrue(lines[0].startswith("╭"))
        self.assertTrue(lines[-1].startswith("╰"))
        self.assertEqual(len({_display_width(line) for line in lines}), 1)


if __name__ == "__main__":
    unittest.main()
