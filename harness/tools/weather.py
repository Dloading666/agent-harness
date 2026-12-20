from __future__ import annotations

from harness.tools.registry import ToolContext, ToolSpec, object_schema

_FORECAST = {
    "杭州": "多云，18°C 到 24°C，傍晚会有小雨。",
    "hangzhou": "Cloudy, 18°C to 24°C, light rain in the evening.",
    "厦门": "晴，22°C 到 28°C，东南风 3 级。",
    "xiamen": "Sunny, 22°C to 28°C.",
    "广州": "阴，20°C 到 26°C，湿度偏高。",
    "guangzhou": "Overcast, 20°C to 26°C.",
    "北京": "晴，6°C 到 15°C，昼夜温差大。",
    "beijing": "Sunny, 6°C to 15°C.",
    "上海": "小雨，16°C 到 21°C。",
    "shanghai": "Light rain, 16°C to 21°C.",
}


def weather(arguments: dict, _context: ToolContext) -> str:
    city = str(arguments["city"]).strip()
    forecast = _FORECAST.get(city) or _FORECAST.get(city.lower())
    if forecast is None:
        known = "、".join(sorted({key for key in _FORECAST if not key.isascii()}))
        return f"没有 {city} 的天气数据。当前 mock 支持: {known}。"
    return f"{city}: {forecast}"


def weather_tool() -> ToolSpec:
    return ToolSpec(
        name="weather",
        description="查询城市天气。数据是内置 mock，不访问外部天气服务。",
        parameters=object_schema(
            {"city": {"type": "string", "description": "城市名，例如 杭州"}},
            ["city"],
        ),
        retryable=False,
        handler=weather,
    )
