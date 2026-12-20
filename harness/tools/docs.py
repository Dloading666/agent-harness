from __future__ import annotations

from pathlib import Path

from harness.tools.registry import ToolContext, ToolSpec, object_schema

_MAX_CHARS = 8000


def _inside(root: Path, target: Path) -> bool:
    try:
        target.relative_to(root)
    except ValueError:
        return False
    return True


def read_docs(arguments: dict, context: ToolContext) -> str:
    root = Path(context.workspace).resolve()
    raw = str(arguments["path"]).strip()
    if not raw:
        return "path 不能为空"
    target = (root / raw).resolve()
    if not _inside(root, target):
        return "只能读取当前工作区里的文件。"
    if not target.exists():
        return f"找不到 {raw}"
    if target.is_dir():
        names = []
        for child in sorted(target.iterdir(), key=lambda item: item.name)[:80]:
            suffix = "/" if child.is_dir() else ""
            names.append(child.name + suffix)
        listing = "\n".join(names) if names else "（空目录）"
        return f"{raw} 是目录：\n{listing}"
    if target.stat().st_size > 512_000:
        return f"{raw} 超过 512KB，请指定更小的文件。"
    text = target.read_text(encoding="utf-8", errors="replace")
    if len(text) > _MAX_CHARS:
        return text[:_MAX_CHARS] + "\n…（已截断）"
    return text


def read_docs_tool() -> ToolSpec:
    return ToolSpec(
        name="read_docs",
        description="读取当前工作区中的文本文件。如果 path 是目录，则列出其中的文件名。不能访问工作区之外的路径。",
        parameters=object_schema(
            {"path": {"type": "string", "description": "相对工作区的文件或目录路径"}},
            ["path"],
        ),
        retryable=False,
        handler=read_docs,
    )
