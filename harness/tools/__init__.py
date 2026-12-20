from harness.tools.calculator import calculator_tool
from harness.tools.docs import read_docs_tool
from harness.tools.registry import ToolRegistry
from harness.tools.search import web_search_tool
from harness.tools.todo import todo_tool
from harness.tools.weather import weather_tool


def build_registry(max_retries: int = 2) -> ToolRegistry:
    registry = ToolRegistry(max_retries=max_retries)
    for spec in (
        calculator_tool(),
        web_search_tool(),
        weather_tool(),
        todo_tool(),
        read_docs_tool(),
    ):
        registry.register(spec)
    return registry
