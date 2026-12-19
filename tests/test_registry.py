
from ultimate_ai.agents.registry import list_agents
def test_registry_has_40_agents():
    assert len(list_agents()) == 40
