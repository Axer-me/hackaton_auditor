"""Run from the repository root with python -m evaluation.benchmark."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from time import perf_counter

from app.auditor.audit import build_report
from app.auditor.extract import DocFacts, Requirement, WorkItem, locate
from app.auditor.parse import RawDoc
from app.auditor.semantic import SemanticIndex

DATA = Path(__file__).parent / "dataset"


def cases(split):
    with (DATA / f"{split}.tsv").open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def predict(case, semantic):
    # Isolate requirement checks from parsing and document classification.
    spec = RawDoc(Path("spec.docx"), "spec.docx", ".docx", role="specification")
    report = RawDoc(Path("report.docx"), "report.docx", ".docx", role="report",
                    paragraphs=case["report"].split("||"))
    text = case["requirement"]
    req = Requirement(text, locate(spec, "пункт 1", text), "T-06")
    task = WorkItem(role="report", document=report.name, name="Работа по договору",
                    item_id="T-06", norm_id="T-06", category=None, hours=None,
                    rate=None, cost=None, deadline=None, result=None,
                    location=locate(report, "таблица 1", "T-06 · Работа по договору"))
    result = build_report([DocFacts(spec, requirements=[req]), DocFacts(report, items=[task])],
                          semantic=semantic)
    return any(f["type"] in {"requirement_gap", "semantic_review"}
               for f in result["findings"])


def metrics(counts):
    tp, tn, fp, fn = (counts[k] for k in ("tp", "tn", "fp", "fn"))
    return dict(tp=tp, tn=tn, fp=fp, fn=fn,
                precision=round(tp / (tp + fp or 1), 4),
                recall=round(tp / (tp + fn or 1), 4),
                f1=round(2 * tp / (2 * tp + fp + fn or 1), 4))


def evaluate(rows, semantic):
    counts = Counter()
    groups = {}
    errors = []
    start = perf_counter()
    for case in rows:
        flagged = predict(case, semantic)
        expected = bool(int(case["review"]))
        key = ("t" if flagged == expected else "f") + ("p" if flagged else "n")
        counts[key] += 1
        groups.setdefault(case["category"], Counter())[key] += 1
        if key.startswith("f"):
            errors.append(case["id"])
    print(f"{len(rows)} cases in {perf_counter() - start:.3f}s")
    return {"size": len(rows), **metrics(counts),
            "categories": {k: metrics(v) for k, v in groups.items()}, "errors": errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--e5", action="store_true", help="Load E5 explicitly (may download weights)")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    semantic = SemanticIndex()
    if args.e5 and not semantic.load():
        parser.error("E5 could not be loaded. Refusing to report a lexical run as E5.")
    result = {"embeddings": semantic.enabled, "llm": False}
    for split in ("development", "test"):
        result[split] = evaluate(cases(split), semantic)
        print(split, {k: v for k, v in result[split].items() if k not in ("categories", "errors")})
    if args.output:
        args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
