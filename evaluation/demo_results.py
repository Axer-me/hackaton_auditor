"""Generate two synthetic DOCX pairs and compare their audit results offline."""

import argparse
from pathlib import Path

from docx import Document

from app.auditor.gray_zone import GrayZone
from app.auditor.pipeline import run_audit
from app.auditor.semantic import SemanticIndex


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="New folder for the two DOCX pairs")
    root = parser.parse_args().folder
    root.mkdir(parents=True, exist_ok=False)
    report = Document()
    report.add_paragraph("Проведено 10 email-рассылок, однако 95% писем не доставлены получателям.")
    for name, condition in [("launches", ""), ("delivery", " Доставляемость не менее 90%.")]:
        folder = root / name
        folder.mkdir()
        spec = Document()
        spec.add_paragraph("Требования к результату")
        spec.add_paragraph("1. Провести 10 email-рассылок." + condition)
        spec.save(folder / "ТЗ.docx")
        report.save(folder / "Отчёт.docx")
        output = run_audit(sorted(folder.glob("*.docx")), semantic=SemanticIndex(), gray=GrayZone())
        row, = output["requirement_assessments"]
        print(name, row["status_label"], row["risk_label"], sep="  |  ")
        print(row["compliance_reason"], row["risk_reason"])


if __name__ == "__main__":
    main()
