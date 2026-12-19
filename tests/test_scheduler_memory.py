
from ultimate_ai.memory import Memory
def test_memory_roundtrip(tmp_path):
    m = Memory(tmp_path / "test.db")
    m.add("test note")
    assert m.all()[0][1] == "test note"
