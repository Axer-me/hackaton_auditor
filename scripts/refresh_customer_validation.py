"""Rebuild the public, redacted customer validation summary.

Usage: python scripts/refresh_customer_validation.py PATH_TO_PRIVATE_CUSTOMER_DOCS
The source files, names of primary documents, quotes and OCR text are never saved.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.auditor.pipeline import run_audit  # noqa: E402
from app.auditor.semantic import SemanticIndex  # noqa: E402
from app.auditor.gray_zone import GrayZone  # noqa: E402


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Укажите путь к локальной папке customer_docs")
    source = Path(sys.argv[1])
    if not source.is_dir():
        raise SystemExit("Папка не найдена")
    destination = ROOT / "docs" / "customer_validation.json"
    previous = {
        entry["package"]: entry
        for entry in json.loads(destination.read_text(encoding="utf-8"))
    }
    output = []
    for contract in sorted(source.glob("Договор *")):
        if not contract.is_dir():
            continue
        agreement = next(contract.glob("Договор*.pdf"), None)
        if agreement is None:
            raise SystemExit(f"Не найден договор в {contract.name}")
        for version in ("С ошибками", "Принятый"):
            folder = contract / version
            files = sorted(p for p in folder.iterdir() if p.is_file())
            if not files:
                raise SystemExit(f"Нет файлов в {contract.name} / {version}")
            label = f"{contract.name} / {version}"
            started = monotonic()
            # Keep the published customer comparison independent of local model caches.
            result = run_audit([agreement, *files], semantic=SemanticIndex(), gray=GrayZone())
            entry = {
                "package": label,
                "seconds": round(monotonic() - started, 2),
                "summary": result["summary"],
                "coverage": result["coverage"],
                "types": [finding["type"] for finding in result["findings"]],
                "financial": previous.get(label, {}).get("financial", []),
                "findings": [
                    {
                        "type": finding["type"],
                        "severity": finding["severity"],
                        "pages": [
                            location["page"]
                            for location in finding.get("locations", [])
                            if location.get("page") is not None
                        ],
                        **({"requirement_status": finding["requirement_status"]}
                           if finding.get("requirement_status") else {}),
                    }
                    for finding in result["findings"]
                ],
            }
            output.append(entry)
            print(label, entry["summary"]["findings"], "замечаний", flush=True)
    destination.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
