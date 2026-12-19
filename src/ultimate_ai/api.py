
from fastapi import FastAPI
from ultimate_ai.agents.registry import list_agents
from ultimate_ai.agent_runtime import run_demo

app = FastAPI(title="Ultimate AI Trading System")

@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/agents")
def agents():
    return [{"name": a.name, "department": a.department} for a in list_agents()]

@app.get("/demo")
def demo():
    return run_demo()
