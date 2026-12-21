from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.auditor.parse import (
    ROLE_LABELS,
    RawDoc,
    guess_role_from_tables,
    item_id_from_text,
    map_header,
    table_kind,
)
from app.auditor.result_assessment import delivery_continuation, standalone_task
from app.auditor.textutil import (
    cell_to_text,
    clip,
    is_total_name,
    norm,
    norm_item_id,
    parse_date,
    parse_number,
)

APP_RE = re.compile(
    r"заявк[а-яё]*\s*№\s*([0-9A-Za-zА-Яа-яЁё][0-9A-Za-zА-Яа-яЁё\-/]{2,})",
    re.IGNORECASE,
)
CONTRACT_RE = re.compile(
    r"договор[а-яё]*\s*№\s*([0-9A-Za-zА-Яа-яЁё][0-9A-Za-zА-Яа-яЁё\-/]{2,})",
    re.IGNORECASE,
)
PERIOD_RE = re.compile(
    r"(?:период(?!\s+проживан)(?:\s+выполнения)?|срок\s+оказания(?:\s+услуг)?)"
    r"[^0-9]{0,40}(\d{2}\.\d{2}\.\d{4})\s*[—–\-]+\s*(\d{2}\.\d{2}\.\d{4})",
    re.IGNORECASE,
)
DONE_RE = re.compile(r"работ[ыа]\s+завершен[аы]?\s*:?\s*(\d{2}\.\d{2}\.\d{4})", re.IGNORECASE)
RATE_RE = re.compile(r"ставк[а-яё]*[^0-9]{0,24}(\d[\d \u00a0]{0,8})", re.IGNORECASE)
TOTAL_RE = re.compile(r"итоговая стоимость|общая стоимость|(?:^|\s)итого(?:\s|$)|(?:^|\s)всего(?:\s|$)", re.IGNORECASE)
MONEY_RE = re.compile(r"\d{1,3}(?:[ \u00a0]\d{3})+(?:[.,]\d{2})?|\d+[.,]\d{2}|\d{4,}")
REQUIREMENT_RE = re.compile(r"^\s*\d+[.)]\s+(.+)$")


@dataclass
class WorkItem:
    role: str
    document: str
    item_id: str | None
    norm_id: str | None
    name: str
    category: str | None
    hours: float | None
    rate: float | None
    cost: float | None
    deadline: str | None
    result: str | None
    location: dict


@dataclass
class ExpenseLine:
    document: str
    name: str
    amount: float | None
    proof: str | None
    location: dict


@dataclass
class ApprovedExpense:
    document: str
    name: str
    limit: float | None
    location: dict


@dataclass
class EvidenceDoc:
    document: str
    amount: float | None
    image_hash: int | None
    excerpt: str
    location: dict


@dataclass
class Requirement:
    text: str
    location: dict
    item_id: str | None = None


@dataclass
class LabeledValue:
    value: str
    location: dict


@dataclass
class MoneyFigure:
    kind: str
    value: float
    location: dict


@dataclass
class DocFacts:
    raw: RawDoc
    items: list[WorkItem] = field(default_factory=list)
    expenses: list[ExpenseLine] = field(default_factory=list)
    approved: list[ApprovedExpense] = field(default_factory=list)
    evidence: EvidenceDoc | None = None
    requirements: list[Requirement] = field(default_factory=list)
    figures: list[MoneyFigure] = field(default_factory=list)
    application_numbers: list[LabeledValue] = field(default_factory=list)
    contract_numbers: list[LabeledValue] = field(default_factory=list)
    period_start: str | None = None
    period_end: str | None = None
    period_location: dict | None = None
    completion_date: str | None = None
    completion_location: dict | None = None
    rate: float | None = None
    rate_location: dict | None = None


def extract_facts(doc: RawDoc) -> DocFacts:
    if doc.role == "unknown":
        upgraded = guess_role_from_tables(doc)
        if upgraded:
            doc.role = upgraded
    facts = DocFacts(raw=doc)
    if doc.error and not doc.paragraphs and not doc.tables:
        return facts
    _extract_tables(doc, facts)
    _extract_prose(doc, facts)
    _extract_list_works(doc, facts)
    _requirements_from_results(facts)
    if doc.role == "evidence":
        text = doc.text
        facts.evidence = EvidenceDoc(
            document=doc.name,
            amount=extract_stated_amount(text),
            image_hash=doc.image_hash,
            excerpt=clip(text) or doc.name,
            location=locate(doc, "файл", text or doc.name),
        )
    if facts.rate is None:
        rates = sorted(item.rate for item in facts.items if item.rate is not None)
        if rates:
            facts.rate = rates[len(rates) // 2]
    return facts


LIST_ITEM_RE = re.compile(r"^\s*(?:\d+[.)]|[—–\-•*])\s+(.+)$")
HOURS_IN_LINE_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*ч(?:ас(?:а|ов)?)?\.?(?:\b|$)", re.IGNORECASE)


_MONTHS = {
    "январь",
    "февраль",
    "март",
    "апрель",
    "май",
    "июнь",
    "июль",
    "август",
    "сентябрь",
    "октябрь",
    "ноябрь",
    "декабрь",
}


def _plausible_work_name(name: str) -> bool:
    text = norm(name)
    if not text or text in _MONTHS or re.fullmatch(r"\d+", text):
        return False
    return len(text) >= 4


def _extract_list_works(doc: RawDoc, facts: DocFacts) -> None:
    if doc.role in {"expenses", "evidence", "contract", "financial", "act", "invoice"}:
        return
    if any(table_kind(table.headers) == "works" for table in doc.tables):
        return
    for index, line in enumerate(doc.paragraphs, start=1):
        match = LIST_ITEM_RE.match(line)
        if not match:
            continue
        body = match.group(1).strip()
        code = item_id_from_text(body)
        hours_match = HOURS_IN_LINE_RE.search(body)
        if not code and not hours_match:
            continue
        name = body
        if code and name.startswith(code):
            name = name[len(code):].lstrip(" .—–-")
        if hours_match:
            name = HOURS_IN_LINE_RE.sub("", name)
        name = re.sub(r"\s+[—–-]\s*$", "", name).strip(" .—–-") or body
        facts.items.append(
            WorkItem(
                role=doc.role if doc.role in {"application", "calculation", "specification", "report"} else "calculation",
                document=doc.name,
                item_id=code,
                norm_id=norm_item_id(code),
                name=name,
                category=None,
                hours=parse_number(hours_match.group(1)) if hours_match else None,
                rate=None,
                cost=None,
                deadline=None,
                result=None,
                location=locate(doc, f"фрагмент {index}", line),
            )
        )


def _requirements_from_results(facts: DocFacts) -> None:
    if facts.raw.role != "specification":
        return
    known = {(item.item_id, norm(item.text)) for item in facts.requirements}
    for item in facts.items:
        if not item.result or (item.norm_id, norm(item.result)) in known:
            continue
        known.add((item.norm_id, norm(item.result)))
        facts.requirements.append(Requirement(item.result, item.location, item.norm_id))


def extract_stated_amount(text: str) -> float | None:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()] or [text or ""]
    for line in lines:
        if re.search(r"итого|к оплате|всего", line, re.IGNORECASE):
            numbers = _money_numbers(line)
            if numbers:
                return numbers[-1]
    numbers = [number for number in _money_numbers(text or "") if number >= 100]
    return max(numbers) if numbers else None


def locate(doc: RawDoc, label: str, excerpt: str) -> dict:
    page_no = None
    if label.startswith("фрагмент "):
        try:
            index = int(label.split()[-1]) - 1
            page_no = getattr(doc, "paragraph_pages", [])[index]
        except (ValueError, IndexError):
            pass
    if page_no is None and excerpt:
        matches = [p.number for p in getattr(doc, "pages", []) if excerpt in p.text]
        if len(matches) == 1:
            page_no = matches[0]
    return {
        "page": page_no,
        "document": doc.name,
        "role": doc.role,
        "role_label": ROLE_LABELS.get(doc.role, "Документ"),
        "label": f"страница {page_no}, {label}" if page_no else label,
        "excerpt": clip(excerpt),
    }


def _extract_tables(doc: RawDoc, facts: DocFacts) -> None:
    for table in doc.tables:
        kind = table_kind(table.headers)
        columns = [map_header(header) for header in table.headers]
        sheet = f"лист «{table.sheet}», " if table.sheet else f"таблица {table.index}, "
        for excel_row, cells in table.rows:
            padded = list(cells) + [""] * max(0, len(columns) - len(cells))
            mapped: dict[str, str] = {}
            for key, value in zip(columns, padded):
                if key and key not in mapped and value:
                    mapped[key] = value
            label = f"{sheet}строка {excel_row}"
            excerpt = " · ".join(cell for cell in padded if cell)
            place = locate(doc, label, excerpt)
            if getattr(table, "page", None):
                place["page"] = table.page
                place["label"] = f"страница {table.page}, {label}"
            if any(is_total_name(cell) for cell in padded):
                amount = parse_number(mapped.get("cost"))
                if amount is None:
                    amounts = _money_numbers(excerpt)
                    amount = max(amounts) if amounts else None
                if amount is not None and amount >= 1000:
                    _add_figure(facts, amount, place)
                continue
            if doc.role in {"contract", "financial", "act", "invoice"}:
                continue
            if kind == "works":
                _add_work(doc, facts, mapped, place)
            elif kind == "approved_expenses":
                name = mapped.get("name") or ""
                if name:
                    facts.approved.append(
                        ApprovedExpense(doc.name, name, parse_number(mapped.get("limit")), place)
                    )
            elif kind == "expenses":
                name = mapped.get("name") or ""
                if name:
                    facts.expenses.append(
                        ExpenseLine(
                            document=doc.name,
                            name=name,
                            amount=parse_number(mapped.get("cost")),
                            proof=(mapped.get("proof") or "").strip() or None,
                            location=place,
                        )
                    )


def _add_work(doc: RawDoc, facts: DocFacts, mapped: dict[str, str], place: dict) -> None:
    name = (mapped.get("name") or "").strip()
    raw_id = (mapped.get("item_id") or "").strip() or item_id_from_text(name)
    if not name and not raw_id:
        return
    if is_total_name(name) or is_total_name(raw_id):
        return
    if not _plausible_work_name(name or raw_id):
        return
    facts.items.append(
        WorkItem(
            role=doc.role,
            document=doc.name,
            item_id=raw_id or None,
            norm_id=norm_item_id(raw_id),
            name=name or raw_id,
            category=(mapped.get("category") or "").strip() or None,
            hours=parse_number(mapped.get("hours")),
            rate=_as_rate(parse_number(mapped.get("rate"))),
            cost=parse_number(mapped.get("cost")),
            deadline=(mapped.get("deadline") or "").strip() or None,
            result=(mapped.get("result") or "").strip() or None,
            location=place,
        )
    )


def _extract_prose(doc: RawDoc, facts: DocFacts) -> None:
    seen_apps: set[str] = set()
    seen_contracts: set[str] = set()
    seen_totals = {round(figure.value, 2) for figure in facts.figures}
    for index, line in enumerate(doc.paragraphs, start=1):
        if doc.role == "evidence":
            continue
        place = locate(doc, f"фрагмент {index}", line)
        for match in APP_RE.finditer(line):
            value = match.group(1).strip(" .,;")
            if not re.search(r"\d", value):
                continue
            key = value.upper()
            if key not in seen_apps:
                seen_apps.add(key)
                facts.application_numbers.append(LabeledValue(value, place))
        for match in CONTRACT_RE.finditer(line):
            value = match.group(1).strip(" .,;")
            if not re.search(r"\d", value):
                continue
            key = value.upper()
            if key not in seen_contracts:
                seen_contracts.add(key)
                facts.contract_numbers.append(LabeledValue(value, place))
        if facts.period_end is None:
            period = PERIOD_RE.search(line)
            if period:
                facts.period_start = parse_date(period.group(1))
                facts.period_end = parse_date(period.group(2))
                facts.period_location = place
        if facts.completion_date is None:
            done = DONE_RE.search(line)
            if done:
                facts.completion_date = parse_date(done.group(1))
                facts.completion_location = place
        if facts.rate is None:
            rate_match = RATE_RE.search(line)
            if rate_match:
                rate = _as_rate(parse_number(rate_match.group(1)))
                if rate is not None:
                    facts.rate = rate
                    facts.rate_location = place
        if TOTAL_RE.search(line):
            numbers = [number for number in _money_numbers(line) if number >= 1000]
            if numbers:
                value = max(numbers)
                if round(value, 2) not in seen_totals:
                    seen_totals.add(round(value, 2))
                    facts.figures.append(MoneyFigure("stated_total", value, place))
        if doc.role == "specification":
            _capture_requirement(doc, facts, index, line)


def _capture_requirement(doc: RawDoc, facts: DocFacts, index: int, line: str) -> None:
    if facts.requirements:
        previous = facts.requirements[-1]
        if (previous.location["label"].endswith(f"фрагмент {index - 1}")
                and delivery_continuation(previous.text, line)):
            previous.text += " " + line.strip()
            previous.location["excerpt"] = clip(previous.location["excerpt"] + " " + line)
            return
    if not hasattr(doc, "_in_requirements"):
        doc._in_requirements = False  # type: ignore[attr-defined]
    if not doc._in_requirements:  # type: ignore[attr-defined]
        folded = line.lower().replace("ё", "е")
        if "требован" in folded and "результат" in folded:
            doc._in_requirements = True  # type: ignore[attr-defined]
            return
    match = REQUIREMENT_RE.match(line)
    text = match.group(1).strip() if match else line.strip()
    if (match and doc._in_requirements) or standalone_task(text):  # type: ignore[attr-defined]
        if len(text) > 8:
            facts.requirements.append(Requirement(text, locate(doc, f"фрагмент {index}", line)))
        return
    if facts.requirements and line.strip():
        doc._in_requirements = False  # type: ignore[attr-defined]


def _add_figure(facts: DocFacts, amount: float, place: dict) -> None:
    if any(abs(figure.value - amount) < 1 and figure.kind == "stated_total" for figure in facts.figures):
        return
    facts.figures.append(MoneyFigure("stated_total", amount, place))


def _as_rate(value: float | None) -> float | None:
    if value is None:
        return None
    if value <= 0 or value > 100_000:
        return None
    return value


def _money_numbers(text: str) -> list[float]:
    numbers = []
    for match in MONEY_RE.findall(text or ""):
        number = parse_number(match)
        if number is not None:
            numbers.append(number)
    return numbers


def preview_documents(facts_list: list[DocFacts]) -> list[dict]:
    preview = []
    for facts in facts_list:
        doc = facts.raw
        tables = []
        for table in doc.tables[:4]:
            title = table.sheet or f"Таблица {table.index}"
            tables.append(
                {
                    "title": title,
                    "headers": [cell_to_text(header) for header in table.headers],
                    "rows": [row for _, row in table.rows[:10]],
                }
            )
        preview.append(
            {
                "name": doc.name,
                "role": doc.role,
                "role_label": ROLE_LABELS.get(doc.role, "Документ"),
                "error": doc.error,
                "paragraphs": [clip(p, 280) for p in doc.paragraphs[:10]],
                "tables": tables,
                "application_numbers": [item.value for item in facts.application_numbers],
                "contract_numbers": [item.value for item in facts.contract_numbers],
            }
        )
    return preview
