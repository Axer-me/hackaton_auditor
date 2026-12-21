"""Local smoke test. Never export file names, document excerpts or parsed data."""

import argparse
from collections import Counter
from pathlib import Path

from app.auditor.gray_zone import GrayZone
from app.auditor.pipeline import run_audit
from app.auditor.semantic import SemanticIndex


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Local folder with unzipped contract folders")
    parser.add_argument("--e5", action="store_true", help="Use the cached local E5 model")
    args = parser.parse_args()
    semantic = SemanticIndex()
    if args.e5 and not semantic.load():
        parser.error("E5 could not be loaded")
    folders = sorted(d for d in args.root.glob("Договор *") if d.is_dir())
    if not folders:
        parser.error("No contract folders found")
    for number, folder in enumerate(folders, 1):
        contracts = sorted(folder.glob("Договор*.pdf"))
        if len(contracts) != 1:
            parser.error(f"Group {number}: expected one contract PDF")
        for version in ("С ошибками", "Принятый"):
            files = sorted((folder / version).glob("*.pdf"))
            if not files:
                parser.error(f"Group {number}: missing PDF set")
            result = run_audit(contracts + files, semantic=semantic, gray=GrayZone())
            counts = Counter(f.get("requirement_status", f["type"]) for f in result["findings"])
            print(number, version, len(files) + 1, dict(counts), flush=True)


if __name__ == "__main__":
    main()
