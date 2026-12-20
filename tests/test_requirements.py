"""对照笔试题硬性要求的测试：联网搜索、失败重试、token 估算、多用户隔离。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness.commands import apply_command
from harness.context import compress, estimate_history_tokens, estimate_tokens
from harness.runtime import AgentRuntime
from harness.session import Session, SessionStore
from harness.tools import search as search_module
from harness.tools.registry import ToolContext, ToolRegistry, ToolSpec, object_schema
from tests.test_agent import FakeClient, _message, _settings

BING_RSS = """<?xml version="1.0" encoding="utf-8" ?>
<rss version="2.0"><channel><title>Bing: 测试</title>
<item><title>结果一</title><link>https://example.com/1</link>
<description>第一条摘要</description></item>
<item><title>结果二</title><link>https://example.com/2</link>
<description>第二条摘要</description></item>
</channel></rss>"""

DDG_HTML = """
<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fddg">DDG 结果</a>
<a class="result__snippet">DDG 摘要</a>
"""


def _context() -> ToolContext:
    return ToolContext(session_id="s", workspace=Path("."), todos=[])


class WebSearchTests(unittest.TestCase):
    def test_bing_rss_is_parsed_into_titles_snippets_and_links(self) -> None:
        with mock.patch.object(search_module, "_fetch", return_value=BING_RSS):
            result = search_module.web_search({"query": "测试", "max_results": 1}, _context())
        self.assertIn("结果一", result)
        self.assertIn("第一条摘要", result)
        self.assertIn("https://example.com/1", result)
        self.assertNotIn("结果二", result)

    def test_falls_back_to_duckduckgo_when_bing_fails(self) -> None:
        calls = []

        def fake_fetch(url: str) -> str:
            calls.append(url)
            if "bing.com" in url:
                raise OSError("network down")
            return DDG_HTML

        with mock.patch.object(search_module, "_fetch", side_effect=fake_fetch):
            result = search_module.web_search({"query": "测试"}, _context())
        self.assertEqual(len(calls), 2)
        self.assertIn("DDG 结果", result)
        self.assertIn("https://example.com/ddg", result)

    def test_all_channels_failing_raises_for_the_retry_mechanism(self) -> None:
        with mock.patch.object(search_module, "_fetch", side_effect=OSError("down")):
            with self.assertRaises(RuntimeError):
                search_module.web_search({"query": "测试"}, _context())


class RetryTests(unittest.TestCase):
    def _registry(self, handler, *, retryable: bool = True, max_retries: int = 2) -> ToolRegistry:
        registry = ToolRegistry(max_retries=max_retries, sleeper=lambda _: None)
        registry.register(
            ToolSpec(
                name="flaky",
                description="时好时坏的工具",
                parameters=object_schema(
                    {"q": {"type": "string", "description": "参数"}}, ["q"]
                ),
                handler=handler,
                retryable=retryable,
            )
        )
        return registry

    def test_retryable_tool_recovers_after_transient_failures(self) -> None:
        attempts = {"count": 0}
        retries = []

        def handler(arguments, _context):
            attempts["count"] += 1
            if attempts["count"] < 3:
                raise OSError("temporary")
            return "成功"

        registry = self._registry(handler)
        result = registry.execute(
            "flaky", {"q": "x"}, _context(),
            on_retry=lambda name, attempt, exc: retries.append((name, attempt)),
        )
        self.assertEqual(result, "成功")
        self.assertEqual(attempts["count"], 3)
        self.assertEqual(retries, [("flaky", 1), ("flaky", 2)])

    def test_retry_exhaustion_reports_how_many_retries_happened(self) -> None:
        def handler(arguments, _context):
            raise OSError("always down")

        result = self._registry(handler).execute("flaky", {"q": "x"}, _context())
        self.assertIn("已重试 2 次", result)
        self.assertIn("always down", result)

    def test_non_retryable_and_validation_failures_do_not_retry(self) -> None:
        attempts = {"count": 0}

        def handler(arguments, _context):
            attempts["count"] += 1
            raise ValueError("bad input")

        registry = self._registry(handler, retryable=False)
        registry.execute("flaky", {"q": "x"}, _context())
        self.assertEqual(attempts["count"], 1)
        # 缺必填参数在校验阶段就返回，根本不进 handler
        result = self._registry(handler).execute("flaky", {}, _context())
        self.assertIn("缺少必填参数", result)
        self.assertEqual(attempts["count"], 1)


class TokenBudgetTests(unittest.TestCase):
    def test_estimate_counts_chinese_and_english_differently(self) -> None:
        self.assertEqual(estimate_tokens(""), 0)
        self.assertEqual(estimate_tokens("杭州天气怎么样"), 7)
        self.assertGreater(estimate_tokens("hello world"), 0)
        self.assertLess(estimate_tokens("hello world"), len("hello world"))

    def test_compression_triggers_on_token_budget_not_only_turns(self) -> None:
        session = Session(session_id="x")
        for _ in range(6):
            session.append({"role": "user", "content": "问题" * 200})
            session.append({"role": "assistant", "content": "答复" * 200})
        self.assertGreater(estimate_history_tokens(session), 1500)
        summary = compress(session, max_turns=12, keep_turns=6, max_tokens=1500)
        self.assertIsNotNone(summary)
        self.assertLessEqual(estimate_history_tokens(session), 1500)
        self.assertEqual(len(session.history), 2)  # 只保留最近一轮原文

    def test_context_command_reports_estimate_and_budget(self) -> None:
        root = Path(tempfile.mkdtemp())
        runtime = AgentRuntime(_settings(root), client=FakeClient([_message("好")]))
        session = runtime.open_session("window-1")
        session.append({"role": "user", "content": "你好"})
        result = apply_command(runtime, session, "/context")
        self.assertIn("tokens", result.message)
        self.assertIn("预算 24000", result.message)


class MultiUserTests(unittest.TestCase):
    def test_same_session_id_is_isolated_per_user(self) -> None:
        root = Path(tempfile.mkdtemp())
        store = SessionStore(root)
        alice = store.load("window-1", "alice")
        alice.append({"role": "user", "content": "alice 的问题"})
        alice.todos.append({"id": 1, "text": "alice 的待办", "done": False})
        store.save(alice)

        bob = store.load("window-1", "bob")
        self.assertEqual(bob.history, [])
        self.assertEqual(bob.todos, [])
        self.assertEqual([row["preview"] for row in store.list_summaries("alice")],
                         ["alice 的问题"])
        self.assertEqual(store.list_summaries("bob"), [])
        # 重启后（新 store 实例）仍能读回，说明已持久化
        reloaded = SessionStore(root).load("window-1", "alice")
        self.assertEqual(reloaded.todos[0]["text"], "alice 的待办")

    def test_legacy_flat_session_file_still_loads_for_default_user(self) -> None:
        root = Path(tempfile.mkdtemp())
        (root / "old.json").write_text(
            json.dumps({
                "session_id": "old",
                "history": [{"role": "user", "content": "旧问题"}],
                "todos": [],
                "summary": "",
            }),
            encoding="utf-8",
        )
        store = SessionStore(root)
        self.assertEqual(store.load("old").history[0]["content"], "旧问题")
        self.assertEqual([row["session_id"] for row in store.list_summaries()], ["old"])


if __name__ == "__main__":
    unittest.main()


class TodoPanelAndWeatherTests(unittest.TestCase):
    def test_todo_list_numbers_and_checks_done_items(self) -> None:
        from harness.tui import _render_todo_list

        rendered = _render_todo_list(
            [
                {"id": 1, "text": "查天气", "done": True},
                {"id": 2, "text": "带伞", "done": False},
            ]
        )
        self.assertIn("任务清单", rendered)
        self.assertIn("1/2 已完成", rendered)
        self.assertIn("✓", rendered)
        self.assertIn("○", rendered)
        self.assertIn("查天气", rendered)
        self.assertIn("带伞", rendered)

    def test_parse_weather_to_chinese(self) -> None:
        from harness.tools.weather import parse_weather

        payload = {
            "current_condition": [
                {
                    "temp_C": "12",
                    "FeelsLikeC": "10",
                    "weatherCode": "116",
                    "winddir16Point": "NNW",
                    "windspeedKmph": "9",
                    "humidity": "63",
                }
            ],
            "weather": [{"mintempC": "6", "maxtempC": "13"}],
        }
        text = parse_weather(payload, "漳州东山")
        self.assertIn("漳州东山：多云", text)
        self.assertIn("当前 12°C", text)
        self.assertIn("今日 6°C 到 13°C", text)
