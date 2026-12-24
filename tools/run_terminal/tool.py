def run(agent, arguments):
    from glasses_agent import BLOCKED_COMMAND

    command = str(arguments.get("command") or "").strip()
    if not command:
        return "command is required"
    if BLOCKED_COMMAND.search(command):
        return "That command is blocked."
    ssh_result = agent._ssh_from_terminal(command)
    if ssh_result is not None:
        return ssh_result
    background = arguments.get("background")
    if isinstance(background, str):
        background = background.strip().lower() in ("1", "true", "yes")
    cwd = str(agent._safe_path(arguments.get("cwd") or agent.default_cwd))
    if background or agent._looks_long(command):
        return agent._start_job("terminal", command, cwd)
    return agent._cmd(["bash", "-lc", command], timeout=agent.command_timeout, cwd=cwd)
