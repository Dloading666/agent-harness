from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from typing import Any, Callable

from harness.config import Settings
from harness.context import INSTRUCTIONS, build_input, compress, estimate_history_tokens
from harness.events import status_event, tool_end_event, tool_start_event
from harness.llm import ModelClient, ModelError, ModelResponse, build_client
from harness.memory import recall
from harness.parser import parse_output
from harness.session import Session, SessionStore
from harness.tools import build_registry
from harness.tools.registry import ToolContext, ToolRegistry
from harness.trace import TraceLog

REASONING_LEVELS = ("none", "low", "high", "max")
REASONING_ALIASES = {
    "none": "none",
    "off": "none",
    "关闭": "none",
    "low": "low",
    "低": "low",
    "high": "high",
    "高": "high",
    "max": "max",
    "最大": "max",
    "最高": "max",
}


@dataclass
class StepView:
    thoughts: list[str] = field(default_factory=list)
    message: str = ""
    tool_name: str = ""
    tool_arguments: dict[str, Any] = field(default_factory=dict)
    tool_result: str = ""


@dataclass
class TurnResult:
    answer: str
    steps: list[StepView]
    session_id: str
    stopped_reason: str


class AgentRuntime:
    def __init__(
        self,
        settings: Settings,
        *,
        client: ModelClient | None = None,
        registry: ToolRegistry | None = None,
        store: SessionStore | None = None,
    ) -> None:
        self.settings = settings
        self.client = client or build_client(settings)
        self.registry = registry or build_registry(max_retries=settings.tool_retries)
        self.store = store or SessionStore(settings.data_dir / "sessions")
        self.trace_dir = settings.data_dir / "traces"
        self.prefs_path = settings.data_dir / "prefs.json"
        self._apply_saved_reasoning()

    def open_session(self, session_id: str, user_id: str | None = None) -> Session:
        return self.store.load(session_id, user_id or self.settings.user_id)

    def list_sessions(self) -> list[dict[str, Any]]:
        return self.store.list_summaries(self.settings.user_id)

    def set_reasoning_effort(self, effort: str) -> str:
        key = effort.strip().lower()
        value = REASONING_ALIASES.get(key)
        if value is None:
            supported = " / ".join(REASONING_LEVELS)
            raise ValueError(f"思考程度只能是 {supported}")
        self.settings = replace(self.settings, reasoning_effort=value)
        if hasattr(self.client, "settings"):
            self.client.settings = self.settings
        self._save_prefs()
        return value

    def _apply_saved_reasoning(self) -> None:
        if not self.prefs_path.is_file():
            return
        try:
            data = json.loads(self.prefs_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        effort = str(data.get("reasoning_effort") or "")
        if effort in REASONING_LEVELS:
            self.settings = replace(self.settings, reasoning_effort=effort)
            if hasattr(self.client, "settings"):
                self.client.settings = self.settings

    def _save_prefs(self) -> None:
        self.prefs_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"reasoning_effort": self.settings.reasoning_effort}
        self.prefs_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def trace_log(self, session_id: str, user_id: str | None = None) -> TraceLog:
        owner = user_id or self.settings.user_id
        return TraceLog(self.trace_dir / owner / f"{session_id}.jsonl")

    def run(
        self,
        session: Session,
        user_text: str,
        *,
        on_step: Callable[[StepView], None] | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> TurnResult:
        text = user_text.strip()
        if not text:
            return TurnResult("请输入具体任务。", [], session.session_id, "empty")
        session.append({"role": "user", "content": text})
        trace = self.trace_log(session.session_id, session.user_id)
        trace.write("user_input", session_id=session.session_id, text=text)
        summary = compress(
            session,
            max_turns=self.settings.max_history_turns,
            keep_turns=self.settings.keep_history_turns,
            max_tokens=self.settings.max_context_tokens,
        )
        if summary is not None:
            trace.write(
                "context_compressed",
                session_id=session.session_id,
                summary=summary,
                estimated_tokens=estimate_history_tokens(session),
            )
        steps: list[StepView] = []

        for step_index in range(1, self.settings.max_steps + 1):
            memory_block = recall(session)
            _emit(on_event, status_event("thinking", "正在思考"))
            try:
                response = self.client.complete(
                    instructions=INSTRUCTIONS,
                    input_items=build_input(session, memory_block),
                    tools=self.registry.schemas(),
                    on_event=on_event,
                )
            except (ModelError, RuntimeError) as exc:
                self.store.save(session)
                trace.write("model_error", session_id=session.session_id, error=str(exc))
                _emit(on_event, status_event("error", str(exc)))
                return TurnResult(str(exc), steps, session.session_id, "model_error")

            if response.error and response.status == "failed":
                self.store.save(session)
                trace.write("model_error", session_id=session.session_id, error=response.error)
                _emit(on_event, status_event("error", response.error))
                return TurnResult(response.error, steps, session.session_id, "model_error")

            parsed = parse_output(response.output)
            for thought in parsed.thoughts:
                trace.write("thought", session_id=session.session_id, step=step_index, text=thought)
                _emit(on_event, {"type": "harness.thought", "text": thought})
            for item in parsed.input_items:
                session.append(item)

            if not parsed.wants_tools:
                answer = parsed.text or "（模型没有返回文本）"
                view = StepView(thoughts=parsed.thoughts, message=answer)
                steps.append(view)
                if on_step:
                    on_step(view)
                _emit(on_event, status_event("done", "已完成"))
                self.store.save(session)
                trace.write("final_answer", session_id=session.session_id, text=answer)
                return TurnResult(answer, steps, session.session_id, "answered")

            if parsed.text:
                _emit(on_event, status_event("narrating", parsed.text))

            for call in parsed.tool_calls:
                _emit(on_event, tool_start_event(call.name, call.arguments))
                if call.parse_error:
                    result = call.parse_error
                else:
                    def _on_retry(name: str, attempt: int, exc: Exception) -> None:
                        _emit(
                            on_event,
                            status_event(
                                "retrying",
                                f"{name} 执行失败，正在重试（第 {attempt} 次）",
                            ),
                        )
                        trace.write(
                            "tool_retry",
                            session_id=session.session_id,
                            tool=name,
                            attempt=attempt,
                            error=str(exc),
                        )

                    result = self.registry.execute(
                        call.name,
                        call.arguments,
                        ToolContext(
                            session_id=session.session_id,
                            workspace=self.settings.workspace,
                            todos=session.todos,
                        ),
                        on_retry=_on_retry,
                    )
                session.append(
                    {
                        "type": "function_call_output",
                        "call_id": call.call_id,
                        "output": result,
                    }
                )
                view = StepView(
                    thoughts=parsed.thoughts,
                    message=parsed.text,
                    tool_name=call.name,
                    tool_arguments=call.arguments,
                    tool_result=result,
                )
                steps.append(view)
                if on_step:
                    on_step(view)
                _emit(on_event, tool_end_event(call.name, call.arguments, result))
                trace.write(
                    "tool_call",
                    session_id=session.session_id,
                    step=step_index,
                    tool=call.name,
                    arguments=call.arguments,
                    result=result,
                    usage=_usage(response),
                )
                self.store.save(session)

        answer = f"已达到最大轮次 {self.settings.max_steps}，停止继续调用工具。"
        compress(
            session,
            max_turns=self.settings.max_history_turns,
            keep_turns=self.settings.keep_history_turns,
            max_tokens=self.settings.max_context_tokens,
        )
        self.store.save(session)
        trace.write("max_steps", session_id=session.session_id, text=answer)
        _emit(on_event, status_event("done", answer))
        return TurnResult(answer, steps, session.session_id, "max_steps")


def _emit(on_event: Callable[[dict[str, Any]], None] | None, event: dict[str, Any]) -> None:
    if on_event is not None:
        on_event(event)


def _usage(response: ModelResponse) -> dict[str, Any] | None:
    return response.usage
