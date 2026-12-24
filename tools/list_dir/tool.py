def run(agent, arguments):
    path = agent._safe_path(arguments.get("path") or agent.default_cwd)
    entries = sorted(path.iterdir(), key=lambda item: item.name.lower())
    lines = []
    for item in entries[:80]:
        kind = "dir" if item.is_dir() else "file"
        lines.append("%s %s" % (kind, item.name))
    if len(entries) > 80:
        lines.append("... %s more" % (len(entries) - 80))
    return "\n".join(lines) or "(empty)"
