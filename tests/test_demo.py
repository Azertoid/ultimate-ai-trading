
from ultimate_ai.agent_runtime import run_demo
def test_demo_is_simulation():
    result = run_demo()
    assert result["mode"] == "deterministic_simulation"
    assert result["agents_available"] == 40
