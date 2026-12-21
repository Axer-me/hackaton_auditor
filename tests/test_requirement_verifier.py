from collections import Counter
from pathlib import Path

import pytest
from docx import Document

from app.auditor.audit import build_report
from app.auditor.extract import DocFacts, extract_facts
from app.auditor.gray_zone import GrayZone
from app.auditor.parse import RawDoc, RawTable
from app.auditor.pipeline import run_audit
from app.auditor.requirement_verifier import Evidence, verify
from app.auditor.semantic import SemanticIndex
from app.auditor.textutil import coverage_score
from evaluation.benchmark import cases, metrics

DEMO = Path(__file__).resolve().parents[1] / "samples/demo"
DEMAND = "Руководство пользователя и инструкция администратора"


@pytest.mark.parametrize("line,expected", [
    ("", "gap"),
    (DEMAND + " переданы заказчику.", None),
    (DEMAND + " переданы без замечаний.", None),
    (DEMAND + " переданы заказчику. Доработка не требуется.", None),
    (DEMAND + " не переданы заказчику.", "NOT_FULFILLED"),
    (DEMAND + " будут переданы после завершения проекта.", "PLANNED"),
    ("Руководство пользователя передано, инструкция администратора не подготовлена.", "PARTIAL"),
    ("По задаче T-01 " + DEMAND.lower() + " переданы заказчику.", "INSUFFICIENT_EVIDENCE"),
])
def test_docx_evidence(tmp_path, line, expected):
    original = DEMO / "04_otchet.docx"
    doc = Document(original)
    if line:
        doc.add_paragraph(line)
    output = tmp_path / original.name
    doc.save(output)
    result = run_audit([DEMO / "03_postanovka.docx", output],
                       semantic=SemanticIndex(), gray=GrayZone())
    hits = [f for f in result["findings"]
            if f["type"] == "requirement_gap" and f["item_id"] == "T-06"]
    if expected is None:
        assert not hits
    else:
        assert len(hits) == 1
        assert hits[0].get("requirement_status", "gap") == expected
        if line:
            assert line == hits[0]["locations"][1]["excerpt"]
            assert DEMAND in hits[0]["locations"][0]["excerpt"]


def evidence(text, task=None, score=None):
    return Evidence(text, {"excerpt": text}, coverage_score(DEMAND, text), score, task)


def test_semantic_similarity_does_not_override_negation():
    fragment = evidence(DEMAND + " не переданы.", score=99.9)
    _, review = verify(DEMAND, "T-06", [fragment])
    assert review.status == "NOT_FULFILLED"


@pytest.mark.parametrize("fragment", [
    DEMAND + " переданы только за первый квартал из четырех.",
    DEMAND + " переданы, кроме инструкции администратора.",
    DEMAND + " переданы без сведений о настройке.",
])
def test_explicit_exclusions_mean_partial_result(fragment):
    _, review = verify(DEMAND, "T-06", [evidence(fragment)])
    assert review.status == "PARTIAL"


def test_discourse_phrase_does_not_mean_partial_result():
    _, review = verify(DEMAND, "T-06", [evidence("Кроме того, " + DEMAND + " переданы без замечаний.")])
    assert review is None


def test_conflicting_fragments_keep_both_sources():
    items = [evidence(DEMAND + " переданы."), evidence(DEMAND + " не переданы.")]
    for order in (items, items[::-1]):
        _, review = verify(DEMAND, "T-06", order)
        assert review.status == "CONTRADICTION"
        assert review.evidence == (items[1], items[0])


def test_foreign_negative_does_not_override_valid_evidence():
    items = [evidence(DEMAND + " не переданы.", "Т-09"),
             evidence(DEMAND + " переданы, замечания отсутствуют.", "T-06")]
    assert verify(DEMAND, "Т-06", items)[1] is None


def test_identical_requirements_still_belong_to_distinct_tasks():
    table = RawTable(None, 1, 1, ["Код", "Наименование работ", "Результат"], [
        (2, ["T-01", "Проверка модуля", DEMAND]),
        (3, ["T-02", "Поддержка модуля", DEMAND]),
    ])
    doc = RawDoc(Path("spec.docx"), "spec.docx", ".docx", tables=[table], role="specification")
    assert [r.item_id for r in extract_facts(doc).requirements] == ["T-01", "T-02"]


def facts(role, *lines):
    name = role + ".pdf"
    return DocFacts(RawDoc(Path(name), name, ".pdf", role=role, paragraphs=list(lines)))


def package(report, cost):
    docs = [
        facts("contract", "Техническое задание", "7. Состав работ",
              "7.1. Обучение операторов", "7.2. Настройка маршрутизатора",
              "8. Приёмка", "Содержание отчёта повторяет нумерацию пунктов ТЗ."),
        facts("financial", cost),
        facts("report", *report),
    ]
    return [f for f in build_report(docs)["findings"] if f["type"] == "requirement_gap"]


def test_financial_evidence_only_for_charged_clause():
    hits = package(["Содержание", "7.1. Обучение операторов"],
                   "2 Настройка маршрутизатора услуга 1 8000,00")
    assert [f["item_id"] for f in hits] == ["7.2"]
    assert [s["role"] for s in hits[0]["locations"]] == ["contract", "financial", "report"]
    assert not package(["Содержание", "7.1. Обучение операторов"],
                       "2 Настройка маршрутизатора услуга 0 0,00")
    assert not package(["Содержание", "7.2. Настройка маршрутизатора"],
                       "2 Настройка маршрутизатора услуга 1 8000,00")


def test_contents_without_matching_sections():
    hits = package(["Содержание", "1. Вводная часть", "2. Общие сведения"], "")
    assert [f["requirement_status"] for f in hits] == ["STRUCTURE_REVIEW"]


def test_metrics_and_split():
    dev, test = cases("development"), cases("test")
    assert len({c["id"] for c in dev + test}) == len(dev + test)
    assert not {c["requirement"] for c in dev} & {c["requirement"] for c in test}
    assert metrics(Counter(tp=2, fp=1, fn=3))["f1"] == 0.5


def test_structured_expense_has_page_and_respects_zero_amount():
    from app.auditor.contract_requirements import contract_reviews

    spec = facts("contract", "Техническое задание", "7. Состав услуг",
                 "7.1. Обучение операторов", "7.2. Настройка маршрутизатора")
    report = facts("report", "Содержание", "7.3. Другие услуги")
    financial = facts("financial", "Финансовая таблица")
    grid = [
        ["№", "Услуга", "", "", "Реквизиты первичных документов", "Стоимость руб. с НДС", "Стр. отчета"],
        ["", "Наименование", "Кол-во", "Стоимость руб.", "", "", ""],
        ["1", "2", "3", "4", "5", "6", "7"],
        ["1", "Обучение операторов", "1", "7000", "Счёт", "0", "3"],
        ["2", "Настройка маршрутизатора", "1", "8000", "Акт", "8000", "4"],
    ]
    financial.raw.tables.append(RawTable(None, 1, 1, grid[0], list(enumerate(grid[1:], 2)),
                                         page=2, raw_rows=grid))
    hits = list(contract_reviews([spec, report, financial]))
    assert [issue["item_id"] for issue in hits] == ["7.2"]
    assert hits[0]["locations"][1]["page"] == 2


def test_upstream_outline_prevents_duplicate_review():
    from app.auditor.parse import RawPage

    spec = facts("contract", "Приложение № 1", "к договору", "Техническое задание",
                 "7. Состав услуг", "7.1. Обучение операторов", "7.2. Настройка маршрутизатора",
                 "7.3. Сбор обратной связи", "Содержание отчёта повторяет нумерацию пунктов ТЗ.")
    report = facts("report", "Содержание", "1. Вводная часть", "2. Общие сведения", "3. Итог")
    for doc in (spec.raw, report.raw):
        doc.pages = [RawPage(1, doc.text, "text")]
    findings = build_report([spec, report])["findings"]
    assert sum(f["type"] == "customer_outline" for f in findings) == 1
    assert not any(f.get("requirement_status") == "STRUCTURE_REVIEW" for f in findings)
