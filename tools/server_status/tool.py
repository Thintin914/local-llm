def run(agent, arguments):
    lines = [
        agent._cmd(["bash", "-lc", "uptime; free -h | sed -n '1,2p'; df -h . | tail -1"])
    ]
    lines.append("llm: " + agent._http_get("http://127.0.0.1:%s/health" % agent.config.listen_port))
    try:
        lines.append("media: " + agent._http_get(agent._comfy_base_url() + "/queue"))
    except Exception as exc:
        lines.append("comfy: unavailable (%s)" % exc)
    return "\n".join(lines)
