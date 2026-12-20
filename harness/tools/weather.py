from __future__ import annotations

import json
import urllib.parse
import urllib.request

from harness.tools.registry import ToolContext, ToolSpec, object_schema

# 真实天气：wttr.in 的 JSON 接口，不需要 API Key，中文地名也能定位。
# 失败时抛异常，交给 registry 的重试机制处理。
_USER_AGENT = "harness-cli/0.1 (+https://github.com/Dloading666/agent-harness)"
_TIMEOUT_SECONDS = 15

# wttr.in 的 weatherCode 到中文描述（常用码）
_DESCRIPTIONS = {
    "113": "晴", "116": "多云", "119": "阴", "122": "阴天", "143": "雾",
    "176": "局部有雨", "179": "局部有雪", "182": "局部雨夹雪",
    "185": "局部冻毛毛雨", "200": "雷阵雨", "227": "飘雪", "230": "暴雪",
    "248": "雾", "260": "冻雾", "263": "毛毛雨", "266": "毛毛雨",
    "281": "冻毛毛雨", "284": "冻毛毛雨", "293": "小雨", "296": "小雨",
    "299": "中雨", "302": "中雨", "305": "大雨", "308": "大雨",
    "311": "冻雨", "314": "冻雨", "317": "雨夹雪", "320": "小雪",
    "323": "局部小雪", "326": "小雪", "329": "中雪", "332": "中雪",
    "335": "大雪", "338": "大雪", "350": "冰粒", "353": "阵雨",
    "356": "阵雨", "359": "暴雨", "362": "雨夹雪阵雨", "365": "雨夹雪阵雨",
    "368": "阵雪", "371": "阵雪", "374": "冰粒阵雨", "377": "冰粒阵雨",
    "386": "雷阵雨", "389": "雷阵雨", "392": "雷阵雪", "395": "雷阵雪",
}

_WIND_DIRECTIONS = {
    "N": "北风", "NNE": "东北偏北风", "NE": "东北风", "ENE": "东北偏东风",
    "E": "东风", "ESE": "东南偏东风", "SE": "东南风", "SSE": "东南偏南风",
    "S": "南风", "SSW": "西南偏南风", "SW": "西南风", "WSW": "西南偏西风",
    "W": "西风", "WNW": "西北偏西风", "NW": "西北风", "NNW": "西北偏北风",
}


def _describe(code: str) -> str:
    return _DESCRIPTIONS.get(str(code), "天气情况未知")


def parse_weather(payload: dict, city: str) -> str:
    current = (payload.get("current_condition") or [{}])[0]
    today = (payload.get("weather") or [{}])[0]
    if not current:
        raise RuntimeError(f"没有查到 {city} 的天气数据")
    parts = [
        f"{city}：{_describe(current.get('weatherCode', ''))}，"
        f"当前 {current.get('temp_C')}°C（体感 {current.get('FeelsLikeC')}°C）"
    ]
    if today.get("mintempC") and today.get("maxtempC"):
        parts.append(f"今日 {today['mintempC']}°C 到 {today['maxtempC']}°C")
    wind = _WIND_DIRECTIONS.get(str(current.get("winddir16Point") or ""), "")
    if wind and current.get("windspeedKmph"):
        parts.append(f"{wind} {current['windspeedKmph']} km/h")
    if current.get("humidity"):
        parts.append(f"湿度 {current['humidity']}%")
    return "，".join(parts) + "。"


def weather(arguments: dict, _context: ToolContext) -> str:
    city = str(arguments.get("city") or "").strip()
    if not city:
        return "城市名不能为空"
    url = f"https://wttr.in/{urllib.parse.quote(city)}?format=j1&lang=zh"
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
        payload = json.loads(response.read().decode("utf-8", errors="replace"))
    return parse_weather(payload, city)


def weather_tool() -> ToolSpec:
    return ToolSpec(
        name="weather",
        description="联网查询城市的实时天气和今日温度范围。city 可以写中文地名，例如 厦门、漳州东山。",
        parameters=object_schema(
            {"city": {"type": "string", "description": "城市或地名，例如 杭州"}},
            ["city"],
        ),
        retryable=True,
        handler=weather,
    )
