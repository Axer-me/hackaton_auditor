from __future__ import annotations

import os
import time
from pathlib import Path

from app.auditor.audit import build_report
from app.auditor.extract import DocFacts, extract_facts
from app.auditor.gray_zone import GrayZone, gray_zone_from_env
from app.auditor.parse import classify, parse_file
from app.auditor.semantic import SemanticIndex


def run_audit(paths: list[Path], semantic: SemanticIndex | None = None, gray: GrayZone | None = None) -> dict:
    facts = []
    deadline = time.monotonic() + float(os.environ.get("AUDITOR_PARSE_BUDGET_SECONDS", "1500"))
    for path in paths:
        document = parse_file(path, deadline=deadline)
        document.role = classify(document)
        facts.append(DocFacts(document) if document.role in {'addendum', 'guidance'} else extract_facts(document))
    if semantic is None:
        semantic = SemanticIndex()
        semantic.load()
    if gray is None:
        gray = gray_zone_from_env()
    return build_report(facts, semantic, gray)
