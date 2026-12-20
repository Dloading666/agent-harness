from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Session:
    session_id: str
    user_id: str = "local"
    history: list[dict[str, Any]] = field(default_factory=list)
    todos: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)

    def append(self, item: dict[str, Any]) -> None:
        self.history.append(item)
        self.updated_at = _now()


class SessionStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _safe(value: str, label: str) -> str:
        safe = "".join(ch for ch in value if ch.isalnum() or ch in "-_")
        if not safe:
            raise ValueError(f"{label} 不能为空")
        return safe

    def path_for(self, session_id: str, user_id: str = "local") -> Path:
        # 多用户隔离：每个用户一个目录，同名 session 互不干扰
        return (
            self.root
            / self._safe(user_id, "user id")
            / f"{self._safe(session_id, 'session id')}.json"
        )

    def load(self, session_id: str, user_id: str = "local") -> Session:
        path = self.path_for(session_id, user_id)
        if not path.exists():
            legacy = self.root / f"{self._safe(session_id, 'session id')}.json"
            if user_id == "local" and legacy.exists():
                path = legacy  # 兼容多用户改造前平铺保存的旧会话
            else:
                return Session(session_id=session_id, user_id=user_id)
        data = json.loads(path.read_text(encoding="utf-8"))
        return Session(
            session_id=data["session_id"],
            user_id=str(data.get("user_id") or user_id),
            history=list(data.get("history") or []),
            todos=list(data.get("todos") or []),
            summary=str(data.get("summary") or ""),
            created_at=str(data.get("created_at") or _now()),
            updated_at=str(data.get("updated_at") or _now()),
        )

    def save(self, session: Session) -> None:
        session.updated_at = _now()
        payload = {
            "session_id": session.session_id,
            "user_id": session.user_id,
            "history": session.history,
            "todos": session.todos,
            "summary": session.summary,
            "created_at": session.created_at,
            "updated_at": session.updated_at,
        }
        path = self.path_for(session.session_id, session.user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def list_ids(self, user_id: str = "local") -> list[str]:
        return [item["session_id"] for item in self.list_summaries(user_id)]

    def list_summaries(self, user_id: str = "local") -> list[dict[str, Any]]:
        sessions: list[dict[str, Any]] = []
        seen: set[str] = set()
        user_dir = self.root / self._safe(user_id, "user id")
        candidates = list(user_dir.glob("*.json")) if user_dir.exists() else []
        if user_id == "local":
            candidates += list(self.root.glob("*.json"))  # 旧版平铺文件
        for path in sorted(candidates, key=lambda item: item.stat().st_mtime, reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            history = list(data.get("history") or [])
            last_user = ""
            for item in reversed(history):
                if item.get("role") == "user" and str(item.get("content") or "").strip():
                    last_user = str(item.get("content") or "").strip()
                    break
            if not last_user:
                continue
            session_key = str(data.get("session_id") or path.stem)
            if session_key in seen:
                continue
            seen.add(session_key)
            sessions.append(
                {
                    "session_id": session_key,
                    "user_id": str(data.get("user_id") or user_id),
                    "updated_at": str(data.get("updated_at") or ""),
                    "todos": len(data.get("todos") or []),
                    "turns": sum(1 for item in history if item.get("role") == "user"),
                    "preview": last_user,
                }
            )
        return sessions
