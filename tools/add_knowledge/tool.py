import json


def run(agent, arguments):
    payload = {
        "topic": str(arguments.get("topic") or "general").strip() or "general",
        "title": str(arguments.get("title") or "").strip(),
        "content": str(arguments.get("content") or "").strip(),
        "tags": str(arguments.get("tags") or "").strip(),
    }
    if not payload["title"] or not payload["content"]:
        return "title and content are required"
    return json.dumps(agent._log_request("POST", "/api/knowledge", payload), ensure_ascii=False)
