
import pytest
from ultimate_ai.permissions import is_allowed, require_allowed
def test_live_trading_denied():
    assert not is_allowed("live_trade")
    with pytest.raises(PermissionError):
        require_allowed("live_trade")
def test_safe_research_allowed():
    assert is_allowed("research")
