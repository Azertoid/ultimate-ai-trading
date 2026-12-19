
from ultimate_ai.team_builder import build_team
def test_team_builder_returns_limited_team():
    assert len(build_team("risk portfolio", limit=3)) == 3
