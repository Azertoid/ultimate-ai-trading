
from ultimate_ai.improvement import create_report
def test_report_created(tmp_path):
    p = create_report(tmp_path)
    assert p.exists()
    assert "human review" in p.read_text()
