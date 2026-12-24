def run(agent, arguments):
    query = str(arguments.get("query") or "").strip()
    if not query:
        return "query is required"
    root = agent._safe_path(arguments.get("path") or agent.default_cwd)
    command = [
        "rg", "-n", "--hidden",
        "--glob", "!.git",
        "--glob", "!**/venv/**",
        "--glob", "!**/node_modules/**",
        "--glob", "!**/*.gguf",
        "--glob", "!**/*.safetensors",
        "-m", "20",
        query,
        str(root),
    ]
    try:
        return agent._cmd(command, timeout=12)
    except FileNotFoundError:
        return agent._cmd(["grep", "-RIn", query, str(root)], timeout=12)
