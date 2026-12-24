def run(agent, arguments):
    folder = agent._workflow_folder()
    if not folder.is_dir():
        return "Workflow folder not found."
    names = sorted(path.stem for path in folder.glob("*.json"))
    return "\n".join(names) or "No workflows found."
