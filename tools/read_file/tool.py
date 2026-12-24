def run(agent, arguments):
    path = agent._safe_path(arguments.get("path") or "")
    if not path.is_file():
        return "Not a file: %s" % path
    return path.read_text(errors="replace")[:4000]
