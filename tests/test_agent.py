from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path

from harness.config import Settings
from harness.context import compress
from harness.llm import ModelError, ModelResponse, _read_stream
from harness.parser import parse_output
from harness.runtime import AgentRuntime
from harness.session import Session
from harness.tools import build_registry
from harness.tools.registry import ToolContext


class FakeClient:
    def __init__(self, responses: list[ModelResponse]) -> None:
        self.responses = list(responses)
        self.calls: list[dict] = []

    def complete(self, **kwargs):
        self.calls.append(kwargs)
        if not self.responses:
            raise ModelError("scripted model exhausted")
        return self.responses.pop(0)


def _settings(root: Path, **overrides) -> Settings:
    values = dict(
        api_key="test-key",
        protocol="responses",
        base_url="https://example.invalid",
        model="deepseek-flash",
        reasoning_effort="high",
        max_steps=4,
        max_history_turns=3,
        keep_history_turns=1,
        data_dir=root,
        workspace=root,
        stream=False,
        request_timeout=5,
    )
    values.update(overrides)
    return Settings(**values)


def _message(text: str) -> ModelResponse:
    return ModelResponse(
        status="completed",
        output=[{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}],
    )


def _tool_then_answer(name: str, arguments: dict, answer: str, call_id: str = "call-1") -> list[ModelResponse]:
    return [
        ModelResponse(
            status="completed",
            output=[
                {
                    "type": "reasoning",
                    "content": [{"type": "reasoning_text", "text": "需要调用工具"}],
                },
                {
                    "type": "function_call",
                    "call_id": call_id,
                    "name": name,
                    "arguments": json.dumps(arguments),
                },
            ],
        ),
        _message(answer),
    ]


class ParserTests(unittest.TestCase):
    def test_splits_thought_tool_and_answer(self) -> None:
        parsed = parse_output(
            [
                {"type": "reasoning", "content": [{"type": "reasoning_text", "text": "先算一下"}]},
                {"type": "function_call", "call_id": "c1", "name": "calculator", "arguments": '{"expression":"1+1"}'},
                {"type": "message", "content": [{"type": "output_text", "text": "我来算。"}]},
            ]
        )
        self.assertEqual(parsed.thoughts, ["先算一下"])
        self.assertEqual(parsed.tool_calls[0].arguments, {"expression": "1+1"})
        self.assertEqual(parsed.text, "我来算。")
        self.assertTrue(parsed.wants_tools)

    def test_invalid_arguments_become_an_error_the_model_can_see(self) -> None:
        parsed = parse_output(
            [{"type": "function_call", "call_id": "c1", "name": "calculator", "arguments": "{"}]
        )
        self.assertIsNotNone(parsed.tool_calls[0].parse_error)


class ToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = build_registry()
        self.workspace = Path(tempfile.mkdtemp())
        self.todos: list[dict] = []
        self.context = ToolContext("window-1", self.workspace, self.todos)

    def test_calculator_rejects_non_arithmetic_code(self) -> None:
        result = self.registry.execute("calculator", {"expression": "__import__('os').system('ls')"}, self.context)
        self.assertIn("无法计算", result)

    def test_calculator_and_todo_are_session_local(self) -> None:
        value = self.registry.execute("calculator", {"expression": "(2+3)*4"}, self.context)
        self.assertEqual(value, "20")
        added = self.registry.execute("todo", {"action": "add", "text": "带伞"}, self.context)
        self.assertIn("带伞", added)
        other = ToolContext("window-2", self.workspace, [])
        listed = self.registry.execute("todo", {"action": "list"}, other)
        self.assertIn("没有待办", listed)

    def test_read_docs_stays_inside_workspace(self) -> None:
        (self.workspace / "notes.txt").write_text("hello docs", encoding="utf-8")
        seen = self.registry.execute("read_docs", {"path": "notes.txt"}, self.context)
        self.assertEqual(seen, "hello docs")
        blocked = self.registry.execute("read_docs", {"path": "../secrets.txt"}, self.context)
        self.assertIn("工作区", blocked)

    def test_unknown_tool_does_not_raise(self) -> None:
        result = self.registry.execute("shell", {"command": "rm -rf /"}, self.context)
        self.assertIn("未知工具", result)


class RuntimeTests(unittest.TestCase):
    def test_direct_answer_without_tools(self) -> None:
        root = Path(tempfile.mkdtemp())
        client = FakeClient([_message("直接回答")])
        runtime = AgentRuntime(_settings(root), client=client)
        session = runtime.open_session("window-1")
        result = runtime.run(session, "你好")
        self.assertEqual(result.answer, "直接回答")
        self.assertEqual(result.stopped_reason, "answered")
        self.assertEqual(client.calls[0]["tools"][0]["type"], "function")
        self.assertIn("name", client.calls[0]["tools"][0])
        reloaded = runtime.open_session("window-1")
        self.assertEqual(reloaded.history[0]["content"], "你好")

    def test_tool_result_is_fed_back_before_the_final_answer(self) -> None:
        root = Path(tempfile.mkdtemp())
        client = FakeClient(_tool_then_answer("calculator", {"expression": "1+2"}, "结果是 3。"))
        runtime = AgentRuntime(_settings(root), client=client)
        result = runtime.run(runtime.open_session("window-1"), "算一下 1+2")
        self.assertEqual(result.answer, "结果是 3。")
        second_input = client.calls[1]["input_items"]
        self.assertTrue(any(item.get("type") == "reasoning" for item in second_input))
        self.assertTrue(any(item.get("type") == "function_call_output" for item in second_input))
        self.assertIn("3", next(item["output"] for item in second_input if item.get("type") == "function_call_output"))

    def test_two_windows_do_not_share_todos(self) -> None:
        root = Path(tempfile.mkdtemp())
        client = FakeClient(
            _tool_then_answer("todo", {"action": "add", "text": "查天气"}, "已记下查天气。", "c1")
            + _tool_then_answer("todo", {"action": "add", "text": "写周报"}, "已记下写周报。", "c2")
            + [_message("窗口 1 只有查天气。")]
        )
        runtime = AgentRuntime(_settings(root), client=client)
        first = runtime.open_session("window-1")
        second = runtime.open_session("window-2")
        runtime.run(first, "记一条待办：查天气")
        runtime.run(second, "记一条待办：写周报")
        runtime.run(first, "我的待办有哪些")
        follow_up = client.calls[-1]["input_items"]
        memory = follow_up[0]["content"]
        self.assertIn("查天气", memory)
        self.assertNotIn("写周报", memory)
        self.assertEqual(first.todos[0]["text"], "查天气")
        self.assertEqual(second.todos[0]["text"], "写周报")

    def test_follow_up_keeps_prior_user_and_tool_state(self) -> None:
        root = Path(tempfile.mkdtemp())
        client = FakeClient([_message("20"), _message("上一题的结果是 20。")])
        runtime = AgentRuntime(_settings(root), client=client)
        session = runtime.open_session("chat")
        runtime.run(session, "算 (2+3)*4")
        runtime.run(session, "刚才那个结果是多少")
        history = client.calls[1]["input_items"]
        self.assertTrue(any(item.get("content") == "算 (2+3)*4" for item in history))
        self.assertTrue(any(item.get("content") == "20" for item in history))

    def test_max_steps_stops_a_tool_loop(self) -> None:
        root = Path(tempfile.mkdtemp())
        looping = ModelResponse(
            status="completed",
            output=[{"type": "function_call", "call_id": "c", "name": "todo", "arguments": '{"action":"list"}'}],
        )
        client = FakeClient([looping, looping])
        runtime = AgentRuntime(_settings(root, max_steps=2), client=client)
        result = runtime.run(runtime.open_session("loop"), "一直查待办")
        self.assertEqual(result.stopped_reason, "max_steps")
        self.assertIn("最大轮次", result.answer)

    def test_bad_tool_arguments_are_returned_to_the_model(self) -> None:
        root = Path(tempfile.mkdtemp())
        client = FakeClient(
            [
                ModelResponse(
                    status="completed",
                    output=[{"type": "function_call", "call_id": "c", "name": "calculator", "arguments": "{"}],
                ),
                _message("表达式不合法。"),
            ]
        )
        runtime = AgentRuntime(_settings(root), client=client)
        result = runtime.run(runtime.open_session("bad"), "算一下")
        self.assertEqual(result.answer, "表达式不合法。")
        output = next(item for item in client.calls[1]["input_items"] if item.get("type") == "function_call_output")
        self.assertIn("JSON", output["output"])

    def test_context_compression_keeps_the_latest_turn_and_writes_a_summary(self) -> None:
        session = Session(session_id="long")
        for index in range(4):
            session.history.append({"role": "user", "content": f"问题 {index}"})
            session.history.append({"role": "assistant", "content": f"回答 {index}"})
        summary = compress(session, max_turns=3, keep_turns=1)
        self.assertIsNotNone(summary)
        self.assertIn("问题 0", summary or "")
        self.assertEqual(session.history[0]["content"], "问题 3")
        self.assertEqual(session.history[-1]["content"], "回答 3")


class ClientTests(unittest.TestCase):
    def test_stream_reader_uses_the_completed_response(self) -> None:
        completed = {
            "type": "response.completed",
            "response": {
                "status": "completed",
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "你好"}]}],
            },
        }
        raw = (
            'event: response.output_text.delta\n'
            'data: {"type":"response.output_text.delta","delta":"你"}\n\n'
            "event: response.completed\n"
            f"data: {json.dumps(completed, ensure_ascii=False)}\n\n"
        )

        class Stream:
            def __init__(self) -> None:
                self._data = io.BytesIO(raw.encode("utf-8"))

            def read(self, size: int = -1) -> bytes:
                return self._data.read(size)

        seen = []
        parsed = _read_stream(Stream(), seen.append)
        self.assertEqual(parse_output(parsed.output).text, "你好")
        self.assertEqual(seen[0]["delta"], "你")


if __name__ == "__main__":
    unittest.main()
