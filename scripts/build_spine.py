"""Stage 2 entry point. Apportion the financed-operations export across countries.

    python scripts/build_spine.py [data/raw/loanExport.xlsx]

Writes the apportioned spine and the operation- and country-level views to
data/interim/.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eibscraper import apportion  # noqa: E402


def main(raw_path: str = "data/raw/loanExport.xlsx") -> None:
    apportion.run(raw_path)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/raw/loanExport.xlsx")
