
# Ultimate AI Trading System — Milestone 1

A local-first, free-to-run Python scaffold for trading research, agent-role orchestration,
paper-trading preparation, and safety checks. It does **not** connect to a broker or place
live trades. The current agent runtime is deterministic scaffolding, not 40 autonomous LLMs.

## Requirements
Python 3.12+ and pip. No mandatory third-party runtime dependencies.

## Windows PowerShell setup
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
pytest -q
```

If script activation is blocked, run:
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

## Commands
```powershell
utai agents
utai demo
utai improve
utai daemon
```

The daemon is a local foreground process and stops when the PC is off. A separate
ChatGPT cloud automation can provide scheduled research reports while this PC is off.

## Safety
Default-deny permissions. No broker, live trading, capital transfers, secret access,
risk-limit changes, or production deployment. Use paper trading only.
