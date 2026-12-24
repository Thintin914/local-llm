import re
from urllib.request import Request, urlopen


def run(agent, arguments):
    url = str(arguments.get("url") or "").strip()
    if not url:
        return "url is required"
    if not re.match(r"^https?://", url, re.I):
        return "Only http and https URLs are allowed."
    req = Request(url, headers={"User-Agent": "glasses-agent/1.0"})
    with urlopen(req, timeout=15) as response:
        raw = response.read(20000)
        content_type = response.headers.get("Content-Type", "")
    text = raw.decode("utf-8", errors="replace")
    if "html" in content_type.lower():
        text = re.sub(r"(?is)<script.*?>.*?</script>", " ", text)
        text = re.sub(r"(?is)<style.*?>.*?</style>", " ", text)
        text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:4000] or "(empty response)"
