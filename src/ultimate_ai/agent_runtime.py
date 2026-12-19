
from ultimate_ai.agents.registry import list_agents

def run_demo():
    return {
        "mode": "deterministic_simulation",
        "agents_available": len(list_agents()),
        "message": "Scaffold demo only; no live market feed or broker connection."
    }
