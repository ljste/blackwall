"""Write an offline visual replay with frame pairs, assertion results and timelines."""
import json
from html import escape
from pathlib import Path


def write_report(output: Path, report: dict) -> None:
    (output / "report.json").write_text(json.dumps(report, indent=2))
    data = json.dumps(report).replace("<", r"\u003c")
    document = Path(__file__).with_name("report.html").read_text()
    (output / "index.html").write_text(
        document.replace("TITLE_HERE", escape(report["scenario"])).replace("DATA_HERE", data)
    )
