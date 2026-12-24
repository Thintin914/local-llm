def run(agent, arguments):
    query = str(arguments.get("query") or "").strip()
    return agent._recall_memory(query) or agent._recall_memory("") or "No matching logs or knowledge."
