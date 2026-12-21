"""Export the synthetic demonstration package as a reproducible JSON audit."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.auditor.pipeline import run_audit  # noqa: E402

DEMO = ROOT / "samples" / "demo"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "delivery" / "demo_audit.json")
    arguments = parser.parse_args()
    files = sorted(path for path in DEMO.rglob("*") if path.is_file())
    if not files:
        raise SystemExit("Демонстрационные файлы не найдены")
    report = run_audit(files)
    report["title"] = "Синтетический демонстрационный комплект"
    report["demo"] = True
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    arguments.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = report["summary"]
    print(f"{summary['documents']} документов, {summary['findings']} замечаний -> {arguments.output}")


if __name__ == "__main__":
    main()
