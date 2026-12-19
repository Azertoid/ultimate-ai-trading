
FORBIDDEN_ACTIONS = {
    "broker_order", "live_trade", "capital_transfer", "modify_risk_limits",
    "production_deploy", "read_secrets"
}

def is_allowed(action: str) -> bool:
    return action not in FORBIDDEN_ACTIONS

def require_allowed(action: str):
    if not is_allowed(action):
        raise PermissionError(f"Action is forbidden by default: {action}")
