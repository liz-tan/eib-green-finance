"""Stage 6 entry point. Quality-assurance gate for one country scrape.

    python scripts/run_qa.py <panel.csv> <country> [data/raw/loanExport.xlsx]

Prints the reconciliation, field fill rates and sanity checks for the country.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eibscraper import qa_checks  # noqa: E402


def main() -> None:
    if len(sys.argv) < 3:
        sys.exit("usage: run_qa.py <panel.csv> <country> [loanExport.xlsx]")
    panel, country = sys.argv[1], sys.argv[2]
    raw = sys.argv[3] if len(sys.argv) > 3 else "data/raw/loanExport.xlsx"
    qa_checks.run(panel, country, raw)


if __name__ == "__main__":
    main()
