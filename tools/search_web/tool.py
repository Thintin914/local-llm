import re
from html import unescape
from urllib.parse import parse_qs, quote_plus, unquote, urlparse
from urllib.request import Request, urlopen


def run(agent, arguments):
    query = str(arguments.get("query") or "").strip()
    if not query:
        return "query is required"
    url = "https://lite.duckduckgo.com/lite/?q=%s" % quote_plus(query)
    req = Request(url, headers={"User-Agent": "glasses-agent/1.0"})
    with urlopen(req, timeout=15) as response:
        html = response.read(80000).decode("utf-8", errors="replace")
    anchors = list(
        re.finditer(
            r"<a\b([^>]*class=['\"]result-link['\"][^>]*)>(.*?)</a>",
            html,
            flags=re.I | re.S,
        )
    )
    snippets = re.findall(
        r"class=['\"]result-snippet['\"]>(.*?)</td>",
        html,
        flags=re.I | re.S,
    )
    lines = []
    for index, match in enumerate(anchors[:8]):
        attrs, title = match.group(1), match.group(2)
        href_match = re.search(r"""href=['"]([^'"]+)['"]""", attrs)
        href = href_match.group(1) if href_match else ""
        title = unescape(re.sub(r"<[^>]+>", "", title)).strip()
        snippet = ""
        if index < len(snippets):
            snippet = unescape(re.sub(r"<[^>]+>", "", snippets[index]))
            snippet = re.sub(r"\s+", " ", snippet).strip()
        link = unescape(href)
        if "uddg=" in link:
            parsed = urlparse(link if "://" in link else "https:" + link)
            target = (parse_qs(parsed.query).get("uddg") or [""])[0]
            if target:
                link = unquote(target)
        parts = ["%s. %s" % (index + 1, title)]
        if link:
            parts.append(link)
        if snippet:
            parts.append(snippet)
        lines.append("\n".join(parts))
    if lines:
        return "\n\n".join(lines)
    from tool_registry import call_tool
    return call_tool(agent, "fetch_url", {"url": url})
