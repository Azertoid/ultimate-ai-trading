
from ultimate_ai.team_builder import build_team

def plan(task: str):
    return {"task": task, "team": [a.name for a in build_team(task)]}
