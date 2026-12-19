
from ultimate_ai.agents.registry import list_agents

def build_team(task: str, limit: int = 5):
    words = set(task.lower().split())
    scored = []
    for agent in list_agents():
        score = sum(w in (agent.name + " " + agent.department + " " + agent.purpose).lower() for w in words)
        scored.append((score, agent))
    scored.sort(key=lambda item: (-item[0], item[1].name))
    return [a for _, a in scored[:limit]]
