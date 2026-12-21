"""Find review candidates in contracts with an embedded numbered specification."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.auditor.extract import DocFacts, locate
from app.auditor.finance import financial_rows
from app.auditor.parse import RawDoc
from app.auditor.textutil import clip, norm


@dataclass(frozen=True)
class Clause:
    code: str
    title: str
    location: dict


def _clauses(contract: RawDoc):
    in_spec = False
    section = None
    for i, line in enumerate(contract.paragraphs, 1):
        if norm(line) == "техническое задание":
            in_spec = True
            continue
        if not in_spec:
            continue
        if section is None:
            header = re.fullmatch(r"(\d+) (?:состав|перечень) (?:услуг|работ)", norm(line))
            if header:
                section = header[1]
            continue
        if re.match(r"^\d+\.\s+[^\d]", line) or norm(line).startswith("приложение "):
            break
        match = re.match(rf"^({section}\.\d+)\.\s*([^\d\s].*)", line)
        if match:
            yield Clause(match[1], match[2].strip(" .:"),
                         locate(contract, f"ТЗ, пункт {match[1]}, фрагмент {i}", line))


def _compact(text):
    return norm(text).replace(" ", "")


def _cost_source(clause, financial, costs):
    title = _compact(clause.title)
    if len(title) < 12:
        return None
    if title in costs:
        return costs[title]
    for doc in financial:
        if doc.tables:
            continue
        for i, line in enumerate(doc.paragraphs, 1):
            # A numbered expense with quantity and amount, not a title in the narrative.
            if not re.match(r"^\d+(?:\.\d+)*\.?\s+", line):
                continue
            _, found, tail = _compact(line).partition(title)
            if found and re.match(r"(?:услуг[аи]?|месяц|мес|шт|час|ед)[1-9]", tail):
                if len(re.findall(r"\d+", line)) >= 3:
                    return locate(doc, f"Строка расходов, фрагмент {i}", line)
    return None


def _contents(report):
    for i, line in enumerate(report.paragraphs[:100]):
        if norm(line) in {"содержание", "оглавление"}:
            excerpt = " ".join(report.paragraphs[i:i + 70])[:420]
            place = locate(report, f"фрагмент {i+1}", excerpt)
            place["label"] = "Содержание, " + place["label"]
            return place
    return None


def _structure_rule(contract):
    for i, line in enumerate(contract.paragraphs):
        excerpt = " ".join(contract.paragraphs[i:i + 3])
        if "содержание отчета" in norm(line) and "нумераци" in norm(excerpt):
            return locate(contract, f"Регламент, фрагмент {i+1}", excerpt)
    return None


def contract_reviews(facts: list[DocFacts], *, check_outline=True):
    """Limit cross-document comparisons to a single unambiguous contract and report."""
    docs = [f.raw for f in facts if not f.raw.error and f.raw.paragraphs]
    contracts = [d for d in docs if d.role == "contract"]
    reports = [d for d in docs if d.role == "report"]
    if len(contracts) != 1 or len(reports) != 1:
        return
    contract, report = contracts[0], reports[0]
    clauses = list(_clauses(contract))
    if not clauses:
        return
    financial = [d for d in docs if d.role == "financial"]
    costs = {_compact(row.name): row.location
             for doc in financial for row in financial_rows(doc)[0]
             if row.actual is not None and row.actual > 0}
    contents = _contents(report)
    rule = _structure_rule(contract)
    if check_outline and contents and rule and len(clauses) >= 2:
        text = contents["excerpt"]
        has_reference = any(re.search(rf"(?<![\d.]){re.escape(c.code)}(?!\d)", text)
                            or _compact(c.title) in _compact(text) for c in clauses)
        if not has_reference:
            yield dict(
                title="Проверьте соответствие содержания отчёта пунктам ТЗ",
                explanation="В начале содержания не найдены номера или названия разделов "
                            "из состава услуг и работ. Возможны другая нумерация или ошибки чтения PDF.",
                recommendation="Сопоставьте содержание с последовательностью пунктов ТЗ вручную.",
                locations=[rule, clauses[0].location, contents],
                requirement_status="STRUCTURE_REVIEW",
            )
    # Do not require every service in every period. Look for an expense first.
    body = [line for line in report.paragraphs if not re.search(r"…|\.{4,}|стр\.\s*\d", line, re.I)]
    compact_body = _compact(" ".join(body))
    for clause in clauses:
        cost = _cost_source(clause, financial, costs)
        if not cost or _compact(clause.title) in compact_body:
            continue
        if any(re.match(rf"^{re.escape(clause.code)}(?:\.|\s|$)", line) for line in body):
            continue
        yield dict(
            title=f"Нет явного подтверждения по п. {clause.code} ТЗ — {clip(clause.title, 90)}",
            explanation="В финансовом отчёте найдена строка затрат. В основной части "
                        "содержательного отчёта не найдены номер раздела или его название. "
                        "Возможны перефразирование, подтверждение на изображении или ошибка OCR.",
            recommendation="Проверьте применимость пункта в этом периоде и запросите подтверждение.",
            locations=[clause.location, cost, contents or locate(report, "Начало отчёта", report.text)],
            requirement_status="INSUFFICIENT_EVIDENCE",
            item_id=clause.code,
        )
