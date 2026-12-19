
from datetime import datetime, timezone
from pathlib import Path

def create_report(path="reports"):
    folder = Path(path)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    report = folder / f"improvement-{stamp}.md"
    report.write_text(
        "# Daily improvement review\n\n"
        "- Review one strategy assumption and define a measurable test.\n"
        "- Check data quality, costs, slippage, and risk controls.\n"
        "- Propose changes for human review; do not edit or deploy code automatically.\n",
        encoding="utf-8"
    )
    return report
