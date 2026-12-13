from __future__ import annotations

from pathlib import Path

from app.auditor.audit import build_report
from app.auditor.extract import extract_facts
from app.auditor.parse import classify, parse_file


def run_audit(paths: list[Path]) -> dict:
    facts = []
    for path in paths:
        document = parse_file(path)
        document.role = classify(document)
        facts.append(extract_facts(document))
    return build_report(facts)
