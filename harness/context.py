from __future__ import annotations

import json
import math
from typing import Any

from harness.session import Session

INSTRUCTIONS = """你是一个命令行里的任务助手。用户会让你查资料、做计算、记待办或阅读工作区文件。

工作方式：
- 能直接回答的问题直接回答。
- 需要事实、计算、文件或待办状态时，调用已注册的工具。不要编造工具结果。
- 开始做事或调用工具前，先用一两句中文说明你正在做什么、下一步要查什么。
- 一次可以调用多个工具。工具结果返回后，继续判断是再调用工具，还是给用户最终答复。
- 待办只存在于当前窗口。用户说“记一下”时使用 todo。
- 回答使用用户的语言，简洁，并引用工具给出的事实。
"""


def build_input(session: Session, memory_block: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = [
        {"role": "system", "content": memory_block},
    ]
    items.extend(session.history)
    return items


def estimate_tokens(text: str) -> int:
    """粗估 token 数：中文等宽字符约 1 token/字，其余约 4 字符/token。

    不依赖具体模型的 tokenizer，目的是给压缩触发和 /context 展示一个
    稳定量级；真实用量以接口返回的 usage 为准（已写入 trace）。
    """
    if not text:
        return 0
    wide = sum(1 for ch in text if "\u2e80" <= ch <= "\u9fff" or "\uf900" <= ch <= "\ufaff")
    rest = len(text) - wide
    return wide + math.ceil(rest / 4)


def estimate_history_tokens(session: Session) -> int:
    """估算下一轮请求要带的历史 token：摘要 + 全部历史 item。"""
    total = estimate_tokens(session.summary)
    for item in session.history:
        total += estimate_tokens(json.dumps(item, ensure_ascii=False))
    return total


def compress(
    session: Session,
    *,
    max_turns: int,
    keep_turns: int,
    max_tokens: int | None = None,
) -> str | None:
    """Drop older complete user turns and keep a text summary plus the recent tail.

    触发条件二选一：轮数超过 max_turns，或估算 token 超过 max_tokens。
    token 超限时从最旧的完整 turn 开始丢，直到回到预算内或只剩最近一轮。
    """
    turns = _split_turns(session.history)
    over_turns = len(turns) > max_turns
    over_tokens = (
        max_tokens is not None and estimate_history_tokens(session) > max_tokens
    )
    if not over_turns and not over_tokens:
        return None
    keep = max(1, keep_turns)
    if over_tokens and max_tokens is not None:
        # 预算优先：可能要比 keep_turns 丢得更多，但至少保留最近一轮原文
        while keep > 1:
            candidate = [item for turn in turns[-keep:] for item in turn]
            probe = Session(
                session_id=session.session_id,
                history=candidate,
                summary=session.summary,
            )
            if estimate_history_tokens(probe) <= max_tokens:
                break
            keep -= 1
    if keep >= len(turns):
        return None
    dropped = turns[:-keep]
    session.summary = _merge_summary(session.summary, dropped)
    if max_tokens is not None:
        # 摘要本身也要占预算，超限时只保留最近的部分
        cap = max(300, max_tokens // 3)
        if len(session.summary) > cap:
            session.summary = session.summary[-cap:]
    session.history = [item for turn in turns[-keep:] for item in turn]
    return session.summary


def _split_turns(history: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    turns: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for item in history:
        if _is_user(item) and current:
            turns.append(current)
            current = [item]
        else:
            current.append(item)
    if current:
        turns.append(current)
    return turns


def _is_user(item: dict[str, Any]) -> bool:
    return item.get("role") == "user" and item.get("type") not in {"function_call", "function_call_output"}


def _merge_summary(previous: str, turns: list[list[dict[str, Any]]]) -> str:
    lines = [previous.strip()] if previous.strip() else []
    for turn in turns:
        user = next(( _text(item) for item in turn if _is_user(item)), "")
        finals = [
            _text(item)
            for item in turn
            if item.get("role") == "assistant" and _text(item)
        ]
        tools = [
            f"{item.get('name')}={item.get('arguments')}"
            for item in turn
            if item.get("type") == "function_call"
        ]
        bits = []
        if user:
            bits.append(f"用户: {user}")
        if tools:
            bits.append("工具: " + "; ".join(tools))
        if finals:
            bits.append(f"答复: {finals[-1]}")
        if bits:
            lines.append(" | ".join(bits))
    text = "\n".join(lines)
    if len(text) > 2000:
        text = text[-2000:]
    return text


def _text(item: dict[str, Any]) -> str:
    content = item.get("content")
    if isinstance(content, str):
        return " ".join(content.split())
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        return " ".join(" ".join(parts).split())
    return ""
