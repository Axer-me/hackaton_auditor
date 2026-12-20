"""Прогон аудитора по комплектам заказчика. Печатает роли файлов и замечания."""

from __future__ import annotations

import os
import json
import time
import sys
import traceback
from pathlib import Path

os.environ.setdefault("AUDITOR_MODEL_DIR", r"D:\auditor-models")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.auditor.pipeline import run_audit  # noqa: E402

CUSTOMER = ROOT / "customer_docs"


def packages() -> list[tuple[str, list[Path]]]:
    result = []
    for contract in sorted(p for p in CUSTOMER.iterdir() if p.is_dir() and p.name.startswith("Договор")):
        contract_pdf = next(contract.glob("Договор*.pdf"), None)
        for kind in ("С ошибками", "Принятый"):
            folder = contract / kind
            if not folder.is_dir():
                continue
            files = [path for path in folder.iterdir() if path.is_file()]
            if contract_pdf:
                files.append(contract_pdf)
            result.append((f"{contract.name} / {kind}", files))
    return result


def main() -> None:
    only = sys.argv[1] if len(sys.argv) > 1 else None
    results = []
    for name, files in packages():
        if only and only not in name:
            continue
        print(f"\n==== {name} ({len(files)} files) ====", flush=True)
        started = time.monotonic()
        try:
            report = run_audit(files)
        except Exception:
            traceback.print_exc()
            continue
        summary = report["summary"]
        results.append({"package": name, "seconds": round(time.monotonic()-started, 2),
                        "summary": summary, "coverage": report.get("coverage", {}),
                        "finding_types": [f["type"] for f in report["findings"]]})
        print(
            f"docs={summary['documents']} tasks={summary['tasks']} "
            f"findings={summary['findings']} crit={summary['critical']} "
            f"warn={summary['warning']} info={summary['info']}",
            flush=True,
        )
        for document in report["documents"]:
            print(
                f"  {document['role']:14} tables={len(document.get('tables') or []):2} "
                f"{document['name']}"
                + (f"  ERR {document['error']}" if document.get("error") else ""),
                flush=True,
            )
        for finding in report["findings"]:
            print(f"  {finding['severity'][0].upper()} {finding['type']:24} {finding['title'][:160]}", flush=True)

    destination = os.environ.get("AUDITOR_VALIDATION_JSON")
    if destination:
        Path(destination).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
