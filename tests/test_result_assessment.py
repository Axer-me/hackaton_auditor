"""Synthetic examples only. No models or customer documents needed."""

import json

import pytest
from docx import Document

from app.auditor.gray_zone import GrayZone
from app.auditor.pipeline import run_audit
from app.auditor.requirement_verifier import Evidence
from app.auditor.result_assessment import assess
from app.auditor.semantic import SemanticIndex

TASK = "Провести 10 email-рассылок"
SENT = "Проведено 10 email-рассылок"
POOR = SENT + ", однако 95% писем не доставлены получателям."
BACKUP = "Создать резервную копию базы 1С"
COPY = "Резервная копия базы 1С"


def check(demand, *lines):
    return assess(demand, None, [Evidence(line, {"excerpt": line}, 100, 99) for line in lines])


def package(tmp_path, demand, *report):
    paths = []
    for name, lines in [("Постановка", ["Требования к результату", "1. " + demand]), ("Отчёт", report)]:
        doc = Document()
        for line in lines:
            doc.add_paragraph(line)
        path = tmp_path / (name + ".docx")
        doc.save(path)
        paths.append(path)
    return run_audit(paths, semantic=SemanticIndex(), gray=GrayZone())


@pytest.mark.parametrize("condition,status,kind", [
    ("", "FULFILLED", "result_risk"),
    (". Доставка не менее 90% писем", "NOT_FULFILLED", "requirement_gap"),
    (", доставить не менее 90% писем", "NOT_FULFILLED", "requirement_gap"),
    (". Минимальный процент доставки — 90%", "NOT_FULFILLED", "requirement_gap"),
    (". Не менее 90% писем должны быть доставлены", "NOT_FULFILLED", "requirement_gap"),
    (". Доставляемость от 5%", "FULFILLED", "result_risk"),
])
def test_same_report_different_terms(tmp_path, condition, status, kind):
    result = package(tmp_path, TASK + condition, POOR)
    row, = result["requirement_assessments"]
    assert row["requirement_status"] == status
    assert row["risk"] == "critical"
    assert row["metrics"]["delivery_pct"] == 5
    assert row["metrics"]["actual_mailings"] == 10
    assert [loc["excerpt"] for loc in row["locations"]] == ["1. " + TASK + condition, POOR]
    finding, = [f for f in result["findings"] if f["type"] in ("result_risk", "requirement_gap")]
    assert (finding["type"], finding["severity"], finding["requirement_status"]) == (kind, "critical", status)
    assert finding["locations"] == row["locations"]
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("report,status,rate", [
    (SENT + ". Доставляемость — 90,5%.", "FULFILLED", 90.5),
    (SENT + ". Доставлено 90,49% писем.", "NOT_FULFILLED", 90.49),
    (SENT + ". Не доставлено 9,5% писем.", "FULFILLED", 90.5),
    (SENT + ". 100% писем не доставлены.", "NOT_FULFILLED", 0),
    (SENT + ". Доставлено 101% писем.", "INSUFFICIENT_EVIDENCE", None),
    (SENT + ". Открыто 95% писем.", "INSUFFICIENT_EVIDENCE", None),
    (SENT + ". 95% писем не открыты.", "INSUFFICIENT_EVIDENCE", None),
    (SENT + ". Планируется доставить 95% писем.", "INSUFFICIENT_EVIDENCE", None),
    (SENT + ". Доставлено 100%. Доставка 20%.", "CONTRADICTION", None),
    ("Проведено 9 рассылок, доставка 100%.", "NOT_FULFILLED", 100),
    ("Рассылки не проводились.", "NOT_FULFILLED", None),
    ("Планируется провести 10 рассылок.", "INSUFFICIENT_EVIDENCE", None),
])
def test_delivery_metrics(report, status, rate):
    row = check(TASK + ", доставляемость не ниже 90,5%", report)
    assert row.status == status
    assert row.metrics["delivery_pct"] == rate


def test_separate_delivery_paragraph(tmp_path):
    result = package(tmp_path, TASK, SENT + ".", "95% писем не доставлены.")
    row, = result["requirement_assessments"]
    assert row["risk"] == "critical"
    assert len(row["locations"]) == 3


def test_silent_report_is_not_proof_or_failure():
    assert check(TASK, SENT).risk == "unknown"
    assert check(TASK, SENT).status == "FULFILLED"
    assert check(TASK + ", доставить 90% писем", SENT).status == "INSUFFICIENT_EVIDENCE"
    assert check(TASK, "").status == "INSUFFICIENT_EVIDENCE"


def test_same_subject_different_task():
    ok = Evidence(SENT + ". Доставлено 99%.", {}, 80, 90, "T-01")
    other = Evidence(POOR, {}, 100, 100, "T-02")
    row = assess(TASK, "T-01", [other, ok])
    assert (row.status, row.risk, row.evidence) == ("FULFILLED", "none", (ok,))


@pytest.mark.parametrize("suffix,condition,status,risk", [
    (" создана.", "", "FULFILLED", "none"),
    (" не создана.", "", "NOT_FULFILLED", "critical"),
    (" создана, акт не подписан.", " и подписать акт", "PARTIAL", "warning"),
    (" создана. Акт не подписан.", " и подписать акт", "PARTIAL", "warning"),
    (" создана, но файл повреждён.", "", "NOT_FULFILLED", "critical"),
    (" не создавалась.", "", "NOT_FULFILLED", "critical"),
    (" создана, но восстановление не выполнено.", " и проверить восстановление", "PARTIAL", "warning"),
    (" создана. Восстановление не выполнено.", " и проверить восстановление", "PARTIAL", "warning"),
    (" создана. Восстановление не выполнено.", "", "FULFILLED", "warning"),
    (" создана. Файл не повреждён.", "", "FULFILLED", "none"),
    (" создана. Восстановление невозможно.", "", "NOT_FULFILLED", "critical"),
    (" создана.", " и проверить восстановление", "INSUFFICIENT_EVIDENCE", "unknown"),
    (" будет создана.", "", "INSUFFICIENT_EVIDENCE", "unknown"),
])
def test_backup(suffix, condition, status, risk):
    row = check(BACKUP + condition, COPY + suffix)
    assert (row.status, row.risk) == (status, risk)


def test_damaged_file_is_failure_even_if_creation_confirmed(tmp_path):
    result = package(tmp_path, BACKUP, COPY + " создана.", "Файл повреждён.")
    row, = result["requirement_assessments"]
    assert row["requirement_status"] == "NOT_FULFILLED"
    assert row["risk"] == "critical"
    assert len(row["locations"]) == 3


def test_conflicting_metrics_do_not_cancel_proven_launches_without_delivery_clause():
    row = check(TASK, SENT + ". Доставляемость 97%. Доставляемость 60%.")
    assert (row.status, row.risk) == ("FULFILLED", "warning")


def test_different_action_with_the_same_number_stays_in_general_verifier():
    assert check("Предоставить отчёт о 10 email-рассылках", POOR) is None
    assert check("Таблица должна содержать детализацию не менее 10 email-рассылок", POOR) is None


def test_reverse_passive_and_no_rounding():
    row = check(TASK + ". Доставить 5,01% писем", SENT + ". 95% писем не были доставлены.")
    assert (row.status, row.risk) == ("NOT_FULFILLED", "critical")


def test_creation_and_unrelated_failure():
    row = check(BACKUP, COPY + " создана. Новая задача не создана.")
    assert row.status == "FULFILLED"


def test_standalone_specification_and_continued_threshold(tmp_path):
    doc = Document()
    doc.add_paragraph(TASK)
    doc.add_paragraph("Доля доставки не менее 90%.")
    doc.save(tmp_path / "ТЗ.docx")
    doc = Document()
    doc.add_paragraph(POOR)
    doc.save(tmp_path / "Отчёт.docx")
    result = run_audit(sorted(tmp_path.glob("*.docx")), semantic=SemanticIndex(), gray=GrayZone())
    row, = result["requirement_assessments"]
    assert row["requirement_status"] == "NOT_FULFILLED"
    assert row["metrics"]["minimum_delivery_pct"] == 90
    assert "90%" in row["locations"][0]["excerpt"]


@pytest.mark.parametrize("condition", [
    " с доставкой не менее 90%", ". Доля доставленных писем должна составлять 90%",
    ". Доставляемость писем ≥ 90%", ". Доставка писем — не ниже 90%",
])
def test_delivery_wording(condition):
    row = check(TASK + condition, POOR)
    assert row.metrics["minimum_delivery_pct"] == 90
    assert row.status == "NOT_FULFILLED"


def test_changing_only_risk_policy_never_changes_compliance(monkeypatch):
    example = SENT + ". Доставлено 6% писем."
    before = check(TASK, example)
    monkeypatch.setattr("app.auditor.result_assessment.CRITICAL_UNDELIVERED_PCT", 94)
    after = check(TASK, example)
    assert before.status == after.status == "FULFILLED"
    assert before.risk != after.risk == "critical"
