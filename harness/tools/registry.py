from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable


ToolHandler = Callable[[dict[str, Any], "ToolContext"], str]


@dataclass
class ToolContext:
    session_id: str
    workspace: Any
    todos: list[dict[str, Any]]


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: ToolHandler
    # 联网类工具失败多半是临时问题，值得重试；本地确定性工具失败重试也没用。
    retryable: bool = True

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


class ToolRegistry:
    def __init__(
        self,
        *,
        max_retries: int = 2,
        backoff_seconds: float = 0.3,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self.max_retries = max(0, max_retries)
        self.backoff_seconds = backoff_seconds
        self._sleeper = sleeper

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise ValueError(f"工具已注册: {spec.name}")
        self._tools[spec.name] = spec

    def schemas(self) -> list[dict[str, Any]]:
        return [spec.schema() for spec in self._tools.values()]

    def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        context: ToolContext,
        *,
        on_retry: Callable[[str, int, Exception], None] | None = None,
    ) -> str:
        spec = self._tools.get(name)
        if spec is None:
            known = ", ".join(sorted(self._tools)) or "（空）"
            return f"未知工具 {name}。可用工具: {known}"
        unexpected = set(arguments) - set(spec.parameters.get("properties", {}))
        if unexpected:
            return f"参数不被接受: {', '.join(sorted(unexpected))}"
        missing = [
            key
            for key in spec.parameters.get("required", [])
            if key not in arguments or arguments[key] in (None, "")
        ]
        if missing:
            return f"缺少必填参数: {', '.join(missing)}"
        attempts = 1 + (self.max_retries if spec.retryable else 0)
        last_error: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                return spec.handler(arguments, context)
            except Exception as exc:  # noqa: BLE001 - tool failures go back to the model
                last_error = exc
                if attempt < attempts:
                    if on_retry is not None:
                        on_retry(name, attempt, exc)
                    self._sleeper(self.backoff_seconds * (2 ** (attempt - 1)))
        if attempts > 1:
            return f"工具 {name} 执行失败（已重试 {attempts - 1} 次）: {last_error}"
        return f"工具 {name} 执行失败: {last_error}"


def object_schema(
    properties: dict[str, Any],
    required: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }
