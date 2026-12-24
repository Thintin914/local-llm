import json
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def run(agent, arguments):
    from glasses_agent import apply_prompt, ui_to_api

    name = str(arguments.get("name") or "").strip()
    prompt = str(arguments.get("prompt") or "").strip()
    path = agent._find_workflow(name)
    if path is None:
        from tool_registry import call_tool
        return "Workflow not found. Available:\n" + call_tool(agent, "list_workflows", {})
    workflow = json.loads(path.read_text())
    try:
        api_prompt = ui_to_api(workflow)
    except ValueError as exc:
        return str(exc)
    if prompt:
        apply_prompt(api_prompt, prompt)
    body = json.dumps({"prompt": api_prompt, "client_id": "even-g2"}).encode()
    req = Request(
        agent._comfy_base_url() + "/prompt",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=20) as response:
            result = json.loads(response.read().decode())
    except HTTPError as exc:
        return "ComfyUI rejected the workflow: %s" % exc.read().decode(errors="replace")[:500]
    prompt_id = result.get("prompt_id") or ""
    job_id = agent._record_job("workflow", path.stem, prompt_id=prompt_id)
    thread = threading.Thread(
        target=agent._watch_workflow, args=(job_id, prompt_id), daemon=True
    )
    thread.start()
    return "Started workflow %s as job %s." % (path.stem, job_id)
