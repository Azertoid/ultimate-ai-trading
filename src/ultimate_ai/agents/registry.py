
from ultimate_ai.models import Agent

DEPARTMENTS = {
    "Research": ["Macro Researcher", "Fundamental Analyst", "Technical Analyst", "News Analyst", "Sentiment Analyst"],
    "Quant": ["Quant Researcher", "Statistical Analyst", "Backtesting Analyst", "Signal Researcher", "Data Scientist"],
    "Risk": ["Risk Manager", "Position Sizer", "Drawdown Monitor", "Portfolio Risk Analyst", "Stress Tester"],
    "Execution": ["Execution Analyst", "Slippage Analyst", "Liquidity Analyst", "Order Flow Analyst", "Trade Auditor"],
    "Portfolio": ["Portfolio Manager", "Asset Allocator", "Correlation Analyst", "Rebalancing Analyst", "Exposure Monitor"],
    "Learning": ["Learning Coordinator", "Source Evaluator", "Research Librarian", "Experiment Designer", "Performance Reviewer"],
    "Operations": ["System Monitor", "Scheduler", "Data Quality Monitor", "Report Writer", "Memory Curator"],
    "Governance": ["Safety Officer", "Compliance Reviewer", "Permissions Auditor", "Change Reviewer", "Incident Analyst"],
}
REGISTRY = [Agent(name, dept, f"Supports {name.lower()} workflows.") for dept, names in DEPARTMENTS.items() for name in names]

def list_agents():
    return REGISTRY
