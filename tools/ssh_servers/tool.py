def run(agent, arguments):
    from glasses_agent import BLOCKED_COMMAND

    target = str(arguments.get("target") or arguments.get("server") or "all").strip()
    command = str(arguments.get("command") or "hostname").strip() or "hostname"
    if BLOCKED_COMMAND.search(command):
        return "That command is blocked."
    hosts = agent._saved_ssh_hosts()
    if not hosts:
        return "No saved SSH servers were found in the knowledge base."
    selected = agent._select_ssh_hosts(hosts, target)
    if not selected:
        names = ", ".join(
            "Server %s %s@%s" % (item["number"], item["user"], item["host"])
            for item in hosts
        )
        return "Server not found. Saved servers: %s" % names
    lines = []
    for item in selected:
        lines.append(agent._ssh_exec(item, command))
    return "\n".join(lines)
