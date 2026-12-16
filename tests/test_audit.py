import json
from pathlib import Path

from openpyxl import Workbook

from app.auditor.pipeline import run_audit
from app.auditor.textutil import norm_item_id, parse_number

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "samples" / "demo"
KEY = ROOT / "samples" / "known_issues.json"


def test_price_list_and_months_are_not_work_tasks():
    from app.auditor.extract import _plausible_work_name
    from app.auditor.parse import table_kind

    assert table_kind(["Услуга", "Стоимость, руб."]) == "unknown"
    assert table_kind(["Код", "Наименование задачи", "Срок выполнения"]) == "works"
    assert table_kind(["Наименование работ", "Трудоёмкость, ч", "Ставка, руб/ч", "Стоимость, руб."]) == "works"
    assert _plausible_work_name("май") is False
    assert _plausible_work_name("9") is False
    assert _plausible_work_name("Обследование процессов склада") is True


def test_parse_number_and_cyrillic_code():
    assert parse_number("30 000") == 30000
    assert parse_number("2 000 руб./ч") == 2000
    assert parse_number("240 тыс. руб.") == 240000
    assert parse_number("8 450,00") == 8450
    assert parse_number("12 часов") == 12
    assert parse_number(None) is None
    assert norm_item_id("Т-02") == "T-02"
    assert norm_item_id("t-05") == "T-05"


def test_engine_does_not_read_the_answer_key():
    blob = "\n".join(path.read_text(encoding="utf-8") for path in (ROOT / "app" / "auditor").glob("*.py"))
    assert "known_issues" not in blob


def test_demo_package_finds_planted_issues():
    files = sorted(path for path in DEMO.rglob("*") if path.is_file())
    assert files, "Сначала выполните python scripts/generate_samples.py"
    report = run_audit(files)
    key = json.loads(KEY.read_text(encoding="utf-8"))
    missed = [issue["id"] for issue in key["issues"] if not any(_covers(finding, issue) for finding in report["findings"])]
    assert not missed, _debug(report, missed)
    gaps = [finding for finding in report["findings"] if finding["type"] == "requirement_gap"]
    texts = " ".join(finding["explanation"] for finding in gaps)
    assert "Матрица ролей" in texts
    assert "номенклатура" in texts
    assert any(finding.get("item_id") == "T-06" for finding in gaps)
    assert len(gaps) == 3
    assert {finding["item_id"] for finding in report["findings"] if finding["type"] == "arithmetic"} == {"T-02", "T-04"}
    assert not any(finding["type"] == "name_mismatch" and finding["item_id"] == "T-06" for finding in report["findings"])
    assert not any(finding["type"] == "package_incomplete" for finding in report["findings"])
    task_ids = {task["item_id"] for task in report["tasks"]}
    assert {"T-01", "T-02", "T-03", "T-04", "T-05", "T-06", "T-07"} <= task_ids


def test_generic_headers_are_not_tied_to_the_demo_files(tmp_path: Path):
    path = tmp_path / "kalkulyatsiya.xlsx"
    book = Workbook()
    sheet = book.active
    sheet["A1"] = "Калькуляция стоимости услуг"
    sheet.append(["Шифр", "Наименование оказываемых услуг", "Трудозатраты, рабочих чел.-часов", "Стоимость чел * часа, руб.", "Стоимость оказываемых услуг, руб."])
    sheet.append(["Т-02", "Проектирование интеграции", 12, 2000, 30000])
    sheet.append(["T-09", "Длительное сопровождение", 900, 2000, 1_800_000])
    sheet.append(["", "Итого", None, None, 1000])
    book.save(path)

    report = run_audit([path])
    types = {finding["type"] for finding in report["findings"]}
    assert {"arithmetic", "total_mismatch", "anomaly"} <= types
    assert any(finding["item_id"] == "T-02" and finding["type"] == "arithmetic" for finding in report["findings"])


def _covers(finding: dict, issue: dict) -> bool:
    if finding["type"] != issue["type"]:
        return False
    if issue.get("item_id") and finding.get("item_id") != issue["item_id"]:
        return False
    if issue.get("field") and finding.get("field") != issue["field"]:
        return False
    if issue.get("contains"):
        blob = f"{finding['title']} {finding['explanation']}".lower()
        if issue["contains"].lower() not in blob:
            return False
    return True


def _debug(report: dict, missed: list[str]) -> str:
    lines = [f"не найдено: {', '.join(missed)}", ""]
    for finding in report["findings"]:
        lines.append(f"{finding['type']:28} {finding.get('item_id') or '':6} {finding['title']}")
    return "\n".join(lines)
