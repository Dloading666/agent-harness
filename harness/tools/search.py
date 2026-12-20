from __future__ import annotations

import html
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from harness.tools.registry import ToolContext, ToolSpec, object_schema

# 真正的联网搜索，不需要 API Key：
# 主通道走 Bing 的 RSS 结果（国内可达），失败时回退到 DuckDuckGo 的 HTML 结果页。
# 两个通道都失败时抛异常，交给 registry 的重试机制处理。
_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)
_TIMEOUT_SECONDS = 15


def _fetch(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, errors="replace")


def parse_bing_rss(payload: str) -> list[dict[str, str]]:
    root = ET.fromstring(payload)
    results = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        snippet = (item.findtext("description") or "").strip()
        if title and link:
            results.append({"title": title, "url": link, "snippet": snippet})
    return results


def parse_duckduckgo_html(payload: str) -> list[dict[str, str]]:
    results = []
    pattern = re.compile(
        r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>'
        r'(?:.*?<a[^>]+class="result__snippet"[^>]*>(.*?)</a>)?',
        re.S,
    )
    for href, title, snippet in pattern.findall(payload):
        url = html.unescape(href)
        parsed = urllib.parse.urlparse(url)
        if "duckduckgo.com" in parsed.netloc:
            target = urllib.parse.parse_qs(parsed.query).get("uddg", [""])[0]
            url = urllib.parse.unquote(target) or url
        clean_title = html.unescape(re.sub(r"<[^>]+>", "", title)).strip()
        clean_snippet = html.unescape(re.sub(r"<[^>]+>", "", snippet or "")).strip()
        if clean_title and url:
            results.append({"title": clean_title, "url": url, "snippet": clean_snippet})
    return results


def web_search(arguments: dict, _context: ToolContext) -> str:
    query = str(arguments.get("query") or "").strip()
    if not query:
        return "搜索词不能为空"
    try:
        limit = int(arguments.get("max_results") or 5)
    except (TypeError, ValueError):
        limit = 5
    limit = max(1, min(limit, 10))
    encoded = urllib.parse.quote(query)

    errors: list[str] = []
    channels = (
        ("Bing", f"https://www.bing.com/search?format=rss&q={encoded}", parse_bing_rss),
        ("DuckDuckGo", f"https://html.duckduckgo.com/html/?q={encoded}", parse_duckduckgo_html),
    )
    for name, url, parser in channels:
        try:
            results = parser(_fetch(url))
        except Exception as exc:  # noqa: BLE001 - 换下一个通道，全部失败才抛给重试机制
            errors.append(f"{name}: {exc}")
            continue
        if results:
            lines = [f"联网搜索「{query}」的结果（来源 {name}）："]
            for index, item in enumerate(results[:limit], start=1):
                lines.append(f"{index}. {item['title']}")
                if item["snippet"]:
                    lines.append(f"   {item['snippet']}")
                lines.append(f"   {item['url']}")
            return "\n".join(lines)
        errors.append(f"{name}: 没有解析到结果")
    raise RuntimeError("联网搜索失败（" + "；".join(errors) + "）")


def web_search_tool() -> ToolSpec:
    return ToolSpec(
        name="web_search",
        description=(
            "联网搜索网页，返回标题、摘要和链接。需要最新信息、外部事实或"
            "本项目之外的资料时使用。query 写具体的检索关键词。"
        ),
        parameters=object_schema(
            {
                "query": {"type": "string", "description": "检索关键词"},
                "max_results": {
                    "type": "integer",
                    "description": "返回条数，1 到 10，默认 5",
                },
            },
            ["query"],
        ),
        handler=web_search,
        retryable=True,
    )
