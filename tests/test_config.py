from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from harness.config import Settings, normalize_protocol
from harness.llm import ChatCompletionsClient, ResponsesClient, items_to_chat_messages
from tests.test_agent import _settings


_SECRET_ENV = ("HARNESS_", "DEEPSEEK_")


def _without_secret_env():
    saved = {key: os.environ.pop(key) for key in list(os.environ) if key.startswith(_SECRET_ENV)}
    return saved


class ConfigTests(unittest.TestCase):
    def test_reads_api_key_protocol_url_and_model_from_toml(self) -> None:
        root = Path(tempfile.mkdtemp())
        config = root / "harness.toml"
        config.write_text(
            "\n".join(
                [
                    "[model]",
                    'api_key = "file-key"',
                    'protocol = "chat_completions"',
                    'base_url = "https://example.test/v1"',
                    'name = "custom-model"',
                    'reasoning = "low"',
                ]
            ),
            encoding="utf-8",
        )
        old = _without_secret_env()
        try:
            settings = Settings.load(config_path=config, workspace=root)
        finally:
            os.environ.update(old)
        self.assertTrue(settings.api_key == "file-key", "api_key 应从配置文件读取")
        self.assertEqual(settings.protocol, "chat_completions")
        self.assertEqual(settings.base_url, "https://example.test/v1")
        self.assertEqual(settings.model, "custom-model")
        self.assertEqual(settings.reasoning_effort, "low")
        self.assertEqual(settings.config_path, config.resolve())

    def test_env_overrides_config_file(self) -> None:
        root = Path(tempfile.mkdtemp())
        config = root / "harness.toml"
        config.write_text('[model]\napi_key = "file-key"\nname = "file-model"\n', encoding="utf-8")
        old = _without_secret_env()
        os.environ["HARNESS_MODEL"] = "env-model"
        try:
            settings = Settings.load(config_path=config, workspace=root)
        finally:
            os.environ.pop("HARNESS_MODEL", None)
            os.environ.update(old)
        self.assertTrue(settings.api_key == "file-key", "未覆盖的字段应继续使用配置文件")
        self.assertEqual(settings.model, "env-model")

    def test_protocol_aliases(self) -> None:
        self.assertEqual(normalize_protocol("chat"), "chat_completions")
        self.assertEqual(normalize_protocol("responses"), "responses")
        with self.assertRaises(RuntimeError):
            normalize_protocol("grpc")


class ChatConvertTests(unittest.TestCase):
    def test_history_items_become_chat_messages(self) -> None:
        messages = items_to_chat_messages(
            "你是助手",
            [
                {"role": "system", "content": "当前窗口 window-1"},
                {"role": "user", "content": "杭州天气"},
                {"type": "reasoning", "content": [{"type": "reasoning_text", "text": "先查天气"}]},
                {"role": "assistant", "content": "我先查一下。"},
                {"type": "function_call", "call_id": "c1", "name": "weather", "arguments": '{"city":"杭州"}'},
                {"type": "function_call_output", "call_id": "c1", "output": "小雨"},
            ],
        )
        self.assertEqual(messages[0]["role"], "system")
        self.assertEqual(messages[2]["content"], "杭州天气")
        assistant = messages[3]
        self.assertEqual(assistant["role"], "assistant")
        self.assertEqual(assistant["reasoning_content"], "先查天气")
        self.assertEqual(assistant["tool_calls"][0]["function"]["name"], "weather")
        self.assertEqual(messages[4]["role"], "tool")
        self.assertEqual(messages[4]["tool_call_id"], "c1")


class _FakeHTTPResponse:
    def __init__(self, payload: dict) -> None:
        self._data = json.dumps(payload).encode("utf-8")

    def read(self, size: int = -1) -> bytes:
        data = self._data
        self._data = b""
        return data

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None


class ClientProtocolTests(unittest.TestCase):
    def test_responses_client_posts_to_responses_path(self) -> None:
        seen: dict[str, str] = {}

        def opener(request, timeout=None):
            seen["url"] = request.full_url
            seen["body"] = request.data.decode("utf-8")
            return _FakeHTTPResponse(
                {
                    "status": "completed",
                    "output": [{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}],
                }
            )

        root = Path(tempfile.mkdtemp())
        client = ResponsesClient(_settings(root), opener=opener)
        response = client.complete(
            instructions="规则",
            input_items=[{"role": "user", "content": "你好"}],
            tools=[{"type": "function", "name": "weather", "description": "天气", "parameters": {"type": "object"}}],
        )
        self.assertTrue(seen["url"].endswith("/responses"))
        self.assertIn('"name": "weather"', seen["body"])
        self.assertEqual(response.output[0]["type"], "message")

    def test_chat_client_posts_nested_tools_and_normalizes_output(self) -> None:
        seen: dict[str, str] = {}

        def opener(request, timeout=None):
            seen["url"] = request.full_url
            seen["body"] = request.data.decode("utf-8")
            return _FakeHTTPResponse(
                {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "reasoning_content": "先查天气",
                                "tool_calls": [
                                    {
                                        "id": "c1",
                                        "type": "function",
                                        "function": {"name": "weather", "arguments": '{"city":"杭州"}'},
                                    }
                                ],
                            }
                        }
                    ]
                }
            )

        root = Path(tempfile.mkdtemp())
        client = ChatCompletionsClient(_settings(root, protocol="chat_completions"), opener=opener)
        response = client.complete(
            instructions="规则",
            input_items=[{"role": "user", "content": "杭州天气"}],
            tools=[{"type": "function", "name": "weather", "description": "天气", "parameters": {"type": "object"}}],
        )
        body = json.loads(seen["body"])
        self.assertTrue(seen["url"].endswith("/chat/completions"))
        self.assertEqual(body["tools"][0]["function"]["name"], "weather")
        self.assertEqual(body["messages"][0]["role"], "system")
        self.assertEqual(response.output[0]["type"], "reasoning")
        self.assertEqual(response.output[1]["name"], "weather")


if __name__ == "__main__":
    unittest.main()
