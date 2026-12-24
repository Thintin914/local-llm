import json


def run(agent, arguments):
    job_id = str(arguments.get("job_id") or "").strip()
    lines = []
    with agent.lock:
        if job_id:
            job = agent.jobs.get(job_id)
            if job:
                lines.append("Agent job: %s" % json.dumps(job, ensure_ascii=False))
            else:
                lines.append(
                    "Unknown in-memory job %s. In-memory jobs are cleared when the gateway restarts."
                    % job_id
                )
        elif agent.jobs:
            latest = list(agent.jobs.values())[-5:]
            lines.append("Agent jobs: %s" % json.dumps(latest, ensure_ascii=False))
        else:
            lines.append(
                "Agent jobs: none in memory. This list is cleared when the gateway restarts."
            )
    lines.append(agent._comfy_live_status())
    return "\n".join(lines)
