from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.auditor.extract import ApprovedExpense, DocFacts, EvidenceDoc, ExpenseLine, WorkItem
from app.auditor.images import IMAGE_DUP_THRESHOLD, hamming
from app.auditor.parse import ROLE_LABELS
from app.auditor.textutil import (
    NAME_DIVERGENCE,
    NAME_LINK,
    REQUIREMENT_COVERED,
    clip,
    coverage_score,
    display_date,
    money,
    norm,
    parse_date,
    similarity,
)

TYPE_LABELS = {
    "arithmetic": "Расчёт строки",
    "total_mismatch": "Итоговые суммы",
    "hours_mismatch": "Трудоёмкость",
    "cost_mismatch": "Стоимость",
    "rate_mismatch": "Ставка",
    "category_mismatch": "Категория",
    "name_mismatch": "Наименование",
    "deadline_mismatch": "Срок задачи",
    "period_mismatch": "Срок комплекта",
    "missing_in_report": "Нет в отчёте",
    "extra_in_report": "Лишняя работа",
    "duplicate_item": "Повтор позиции",
    "requirement_gap": "Требование",
    "identifier_mismatch": "Реквизиты",
    "expense_without_proof": "Расход без подтверждения",
    "duplicate_proof": "Повтор подтверждения",
    "expense_amount_mismatch": "Сумма расхода",
    "expense_not_in_calculation": "Статья вне калькуляции",
    "near_duplicate_image": "Похожие изображения",
    "anomaly": "Аномальное значение",
    "package_incomplete": "Состав комплекта",
    "read_error": "Чтение файла",
}

SEVERITY_LABELS = {"critical": "Критично", "warning": "Важно", "info": "Заметка"}
SOURCE_ROLES = ("application", "calculation", "specification")
WORK_ROLES = ("application", "calculation", "specification", "report")
SYNONYM_GROUPS = (
    ("проезд", "такси", "билет", "авиа"),
    ("прожив", "гостиниц", "отель"),
    ("канцтовар", "раздаточ"),
)


@dataclass
class Cluster:
    key: str | None
    items: list[WorkItem] = field(default_factory=list)

    @property
    def title(self) -> str:
        for role in ("application", "calculation", "specification", "report"):
            for item in self.items:
                if item.role == role and item.name:
                    return item.name
        return self.items[0].name if self.items else self.key or "Задача"


def build_report(facts_list: list[DocFacts]) -> dict:
    findings: list[dict] = []
    items = [item for facts in facts_list for item in facts.items]
    clusters = cluster_items(items)
    _check_read_errors(facts_list, findings)
    _check_package(facts_list, findings)
    _check_arithmetic(facts_list, findings)
    _check_anomalies(facts_list, findings)
    _check_totals(facts_list, findings)
    _check_clusters(clusters, findings)
    _check_identifiers(facts_list, findings)
    _check_periods(facts_list, findings)
    _check_requirements(facts_list, findings)
    expenses = _check_expenses(facts_list, findings)
    _check_images(facts_list, findings)
    findings.sort(key=lambda item: ({"critical": 0, "warning": 1, "info": 2}[item["severity"]], item["type"], item["title"]))
    for index, finding in enumerate(findings, start=1):
        finding["id"] = f"f-{index:02d}"
    tasks = _tasks(clusters, findings)
    amount_gaps = [item["amount_gap"] for item in findings if item.get("amount_gap")]
    summary = {
        "documents": len(facts_list),
        "tasks": len(clusters),
        "findings": len(findings),
        "critical": sum(item["severity"] == "critical" for item in findings),
        "warning": sum(item["severity"] == "warning" for item in findings),
        "info": sum(item["severity"] == "info" for item in findings),
        "amount_gap": max(amount_gaps) if amount_gaps else 0,
    }
    return {
        "title": "Загруженный комплект",
        "summary": summary,
        "findings": findings,
        "tasks": tasks,
        "expenses": expenses,
        "documents": _documents_brief(facts_list),
        "engine": {
            "name": "rule-auditor",
            "version": "1.0",
            "llm": False,
            "offline": True,
            "checks": [
                "Извлечение таблиц, реквизитов, сроков и требований",
                "Сопоставление задач по коду, а при его отсутствии — по формулировке",
                "Пересчёт строк: часы × ставка, итог, повторы и аномалии",
                "Сверка заявки, калькуляции, постановки и отчёта",
                "Поиск требований постановки в тексте отчёта",
                "Расходы, подтверждающие файлы и близкие изображения",
            ],
        },
    }


def cluster_items(items: list[WorkItem]) -> list[Cluster]:
    grouped: dict[str, Cluster] = {}
    loose: list[WorkItem] = []
    for item in items:
        if item.norm_id:
            grouped.setdefault(item.norm_id, Cluster(item.norm_id)).items.append(item)
        else:
            loose.append(item)
    clusters = list(grouped.values())
    for item in loose:
        best: Cluster | None = None
        best_score = 0.0
        for cluster in clusters:
            for other in cluster.items:
                score = similarity(item.name, other.name)
                if score > best_score:
                    best_score = score
                    best = cluster
        if best is not None and best_score >= NAME_LINK:
            best.items.append(item)
            continue
        clusters.append(Cluster(None, [item]))
    clusters.sort(key=lambda cluster: (cluster.key is None, cluster.key or cluster.title))
    return clusters


def _check_read_errors(facts_list: list[DocFacts], findings: list[dict]) -> None:
    for facts in facts_list:
        if not facts.raw.error:
            continue
        _add(
            findings,
            type_="read_error",
            severity="warning",
            confidence=0.99,
            title=f"Файл {facts.raw.name} прочитан не полностью",
            explanation=facts.raw.error,
            recommendation="Откройте файл вручную или сохраните его в docx, xlsx или pdf с текстовым слоем.",
            locations=[{"document": facts.raw.name, "role": facts.raw.role, "role_label": "Документ", "label": "файл", "excerpt": facts.raw.error}],
        )


def _check_package(facts_list: list[DocFacts], findings: list[dict]) -> None:
    present = {facts.raw.role for facts in facts_list}
    missing = [ROLE_LABELS[role] for role in WORK_ROLES if role not in present]
    if not missing:
        return
    _add(
        findings,
        type_="package_incomplete",
        severity="warning",
        confidence=0.9,
        title="В комплекте не хватает документов: " + ", ".join(missing),
        explanation="Сверка идёт по тем файлам, которые удалось распознать. Отсутствующий документ сам по себе не ошибка подрядчика — это ограничение проверки.",
        recommendation="Добавьте недостающий файл и запустите проверку ещё раз.",
        locations=[],
    )


def _check_arithmetic(facts_list: list[DocFacts], findings: list[dict]) -> None:
    for facts in facts_list:
        for item in facts.items:
            rate = item.rate if item.rate is not None else facts.rate
            if item.hours is None or item.cost is None or rate is None:
                continue
            expected = item.hours * rate
            if abs(expected - item.cost) <= 1:
                continue
            rate_note = "ставка взята из строки"
            if item.rate is None and facts.rate_location:
                rate_note = f"ставка {money(rate)} взята из реквизитов документа ({facts.rate_location['label']})"
            _add(
                findings,
                type_="arithmetic",
                severity="critical",
                confidence=0.98,
                title=f"{_code(item)}: { _hours(item.hours)} ч × {money(rate)} ≠ {money(item.cost)}",
                explanation=(
                    f"Ожидаемая стоимость {_hours(item.hours)} × {money(rate)} = {money(expected)}. "
                    f"В документе указано {money(item.cost)}. Разница {money(abs(expected - item.cost))}. {rate_note.capitalize()}."
                ),
                recommendation="Пересчитайте строку и проверьте, не подставлена ли стоимость из другой позиции.",
                item_id=item.norm_id,
                amount_gap=abs(expected - item.cost),
                locations=[item.location],
            )


def _check_anomalies(facts_list: list[DocFacts], findings: list[dict]) -> None:
    flagged = {
        (item["locations"][0]["document"], item["locations"][0]["label"])
        for item in findings
        if item["type"] == "arithmetic" and item["locations"]
    }
    for facts in facts_list:
        for item in facts.items:
            if item.hours is None:
                continue
            key = (item.location["document"], item.location["label"])
            if key in flagged:
                continue
            if item.hours <= 0 or item.hours >= 400:
                _add(
                    findings,
                    type_="anomaly",
                    severity="warning",
                    confidence=0.74,
                    title=f"{_code(item)}: нетипичная трудоёмкость {_hours(item.hours)} ч",
                    explanation="Часы меньше или равны нулю либо не меньше 400. Это не доказывает ошибку, но выбивается из обычного диапазона строки отчёта.",
                    recommendation="Сверьте число с единицей измерения: часы, дни или уже готовая стоимость.",
                    item_id=item.norm_id,
                    locations=[item.location],
                )


def _check_totals(facts_list: list[DocFacts], findings: list[dict]) -> None:
    blocks = []
    comparable: list[float] = []
    locations = []
    for facts in facts_list:
        if facts.raw.role not in WORK_ROLES or not (facts.items or facts.figures):
            continue
        line_costs = [item.cost for item in facts.items if item.cost is not None]
        recomputed = []
        for item in facts.items:
            rate = item.rate if item.rate is not None else facts.rate
            if item.hours is not None and rate is not None:
                recomputed.append(item.hours * rate)
        sum_lines = sum(line_costs) if line_costs else None
        sum_formula = sum(recomputed) if recomputed else None
        stated = []
        for figure in facts.figures:
            if figure.kind == "stated_total" and not any(abs(value - figure.value) < 1 for value in stated):
                stated.append(figure.value)
                locations.append(figure.location)
        numbers = [value for value in [sum_lines, sum_formula, *stated] if value is not None]
        if not numbers:
            continue
        comparable.extend(numbers)
        bits = []
        if sum_lines is not None:
            bits.append(f"сумма указанных стоимостей {money(sum_lines)}")
        if sum_formula is not None:
            bits.append(f"пересчёт часов × ставки {money(sum_formula)}")
        if stated:
            bits.append("в документе указано " + ", ".join(money(value) for value in stated))
        blocks.append(f"{ROLE_LABELS.get(facts.raw.role, facts.raw.name)} ({facts.raw.name}): " + "; ".join(bits) + ".")
    if len(comparable) < 2 or max(comparable) - min(comparable) <= 1:
        return
    stated_values = []
    internal_gap = 0.0
    for facts in facts_list:
        if facts.raw.role not in WORK_ROLES:
            continue
        local = [figure.value for figure in facts.figures if figure.kind == "stated_total"]
        line_costs = [item.cost for item in facts.items if item.cost is not None]
        formula = []
        for item in facts.items:
            rate = item.rate if item.rate is not None else facts.rate
            if item.hours is not None and rate is not None:
                formula.append(item.hours * rate)
        if line_costs:
            local.append(sum(line_costs))
        if formula:
            local.append(sum(formula))
        if len(local) >= 2:
            internal_gap = max(internal_gap, max(local) - min(local))
        for figure in facts.figures:
            if figure.kind == "stated_total":
                stated_values.append(figure.value)
    if len(stated_values) >= 2:
        internal_gap = max(internal_gap, max(stated_values) - min(stated_values))
    _add(
        findings,
        type_="total_mismatch",
        severity="critical",
        confidence=0.95,
        title="Итоговые суммы комплекта не сходятся",
        explanation=" ".join(blocks)
        + " Математически верная сумма позиций считается как часы × ставка. Совпадение итога с этой суммой и с суммой строк проверяется отдельно.",
        recommendation="Сверьте итог с суммой строк и с пересчётом. Расхождения по отдельным строкам перечислены отдельными замечаниями.",
        amount_gap=internal_gap or None,
        locations=locations,
    )


def _check_clusters(clusters: list[Cluster], findings: list[dict]) -> None:
    for cluster in clusters:
        _check_duplicate(cluster, findings)
        _check_presence(cluster, findings)
        _check_names(cluster, findings)
        _check_categories(cluster, findings)
        _check_hours(cluster, findings)
        _check_costs(cluster, findings)
        _check_rates(cluster, findings)
        _check_deadlines(cluster, findings)


def _check_duplicate(cluster: Cluster, findings: list[dict]) -> None:
    if not cluster.key:
        return
    by_document: dict[str, list[WorkItem]] = {}
    for item in cluster.items:
        by_document.setdefault(item.document, []).append(item)
    for document, rows in by_document.items():
        if len(rows) < 2:
            continue
        _add(
            findings,
            type_="duplicate_item",
            severity="critical",
            confidence=0.97,
            title=f"{cluster.key} повторяется в {document}: {len(rows)} строки",
            explanation="Одинаковый код в одном документе учтён несколько раз. Если строки попадут в итог, работа будет оплачена повторно.",
            recommendation="Оставьте одну строку или объясните, почему повтор — это отдельный объём.",
            item_id=cluster.key,
            locations=[row.location for row in rows],
        )


def _check_presence(cluster: Cluster, findings: list[dict]) -> None:
    roles = {item.role for item in cluster.items}
    title = cluster.title
    code = cluster.key or "без кода"
    if "report" not in roles and any(role in roles for role in SOURCE_ROLES):
        sources = ", ".join(ROLE_LABELS[role] for role in SOURCE_ROLES if role in roles)
        _add(
            findings,
            type_="missing_in_report",
            severity="critical",
            confidence=0.9,
            title=f"{code} есть в исходных документах и не найден в отчёте",
            explanation=f"«{title}» указана в документах: {sources}. В отчёте нет строки с тем же кодом или достаточно близким названием.",
            recommendation="Проверьте, работа не выполнена, перенесена или описана под другим кодом.",
            item_id=cluster.key,
            locations=[item.location for item in cluster.items],
        )
    if "report" in roles and not any(role in roles for role in SOURCE_ROLES):
        _add(
            findings,
            type_="extra_in_report",
            severity="warning",
            confidence=0.86,
            title=f"{code} есть в отчёте и отсутствует в заявке, калькуляции и постановке",
            explanation=f"«{title}» не с чем сопоставить в исходных документах. Это может быть дополнительная работа или строка не из этого комплекта.",
            recommendation="Нужно письменное основание: доп. соглашение, отдельная заявка или согласие заказчика.",
            item_id=cluster.key,
            locations=[item.location for item in cluster.items if item.role == "report"],
        )


def _check_names(cluster: Cluster, findings: list[dict]) -> None:
    named = [item for item in cluster.items if item.name]
    worst = None
    worst_score = 101.0
    for left_index, left in enumerate(named):
        for right in named[left_index + 1 :]:
            score = similarity(left.name, right.name)
            if score < worst_score:
                worst_score = score
                worst = (left, right, score)
    if worst is None or worst_score >= NAME_DIVERGENCE:
        return
    left, right, score = worst
    _add(
        findings,
        type_="name_mismatch",
        severity="warning",
        confidence=0.8 if score < 55 else 0.68,
        title=f"{cluster.key or 'Задача'}: формулировки разошлись",
        explanation=(
            f"Код совпадает, а названия заметно различаются (близость {score:.0f} из 100). "
            f"{ROLE_LABELS.get(left.role, left.role)}: «{left.name}». {ROLE_LABELS.get(right.role, right.role)}: «{right.name}»."
        ),
        recommendation="Убедитесь, что это одна и та же работа, а не чужой код, скопированный в строку.",
        item_id=cluster.key,
        locations=[left.location, right.location],
    )


def _check_categories(cluster: Cluster, findings: list[dict]) -> None:
    grouped: dict[str, list[WorkItem]] = {}
    for item in cluster.items:
        if item.category:
            grouped.setdefault(norm(item.category), []).append(item)
    if len(grouped) < 2:
        return
    parts = []
    locations = []
    for rows in grouped.values():
        where = ", ".join(ROLE_LABELS.get(item.role, item.role) for item in rows)
        parts.append(f"{where} — «{rows[0].category}»")
        locations.append(rows[0].location)
    _add(
        findings,
        type_="category_mismatch",
        severity="warning",
        confidence=0.88,
        title=f"{cluster.key or cluster.title}: категории работ не совпадают",
        explanation="; ".join(parts) + ".",
        recommendation="Категория влияет на то, как работу примут и из какого лимита её оплатят. Сверьте с постановкой.",
        item_id=cluster.key,
        locations=locations,
    )


def _check_hours(cluster: Cluster, findings: list[dict]) -> None:
    grouped: dict[float, list[WorkItem]] = {}
    for item in cluster.items:
        if item.hours is None:
            continue
        grouped.setdefault(round(item.hours, 2), []).append(item)
    if len(grouped) < 2:
        return
    parts = []
    locations = []
    for hours, rows in sorted(grouped.items()):
        where = ", ".join(f"{ROLE_LABELS.get(row.role, row.role)} {row.document}" for row in rows)
        parts.append(f"{_hours(hours)} ч — {where}")
        locations.append(rows[0].location)
    costs = [item for item in cluster.items if item.cost is not None]
    cost_note = ""
    if len({round(item.cost, 2) for item in costs}) > 1:
        cost_note = " Связанные стоимости: " + "; ".join(
            f"{ROLE_LABELS.get(item.role, item.role)} {money(item.cost)}" for item in costs
        ) + "."
    _add(
        findings,
        type_="hours_mismatch",
        severity="warning",
        confidence=0.93,
        title=f"{cluster.key or cluster.title}: трудоёмкость различается",
        explanation=". ".join(parts) + "." + cost_note,
        recommendation="Сверьте часы с заявкой. Если объём вырос, к отчёту нужно основание на изменение.",
        item_id=cluster.key,
        amount_gap=_hours_gap(cluster),
        locations=locations,
    )


def _check_costs(cluster: Cluster, findings: list[dict]) -> None:
    hours = {round(item.hours, 2) for item in cluster.items if item.hours is not None}
    if len(hours) > 1:
        return
    calc = {round(item.cost, 2) for item in cluster.items if item.role == "calculation" and item.cost is not None}
    report = {round(item.cost, 2) for item in cluster.items if item.role == "report" and item.cost is not None}
    if not calc or not report or calc == report:
        return
    left = next(item for item in cluster.items if item.role == "calculation" and item.cost is not None)
    right = next(item for item in cluster.items if item.role == "report" and item.cost is not None)
    _add(
        findings,
        type_="cost_mismatch",
        severity="critical",
        confidence=0.9,
        title=f"{cluster.key}: в калькуляции {money(left.cost)}, в отчёте {money(right.cost)}",
        explanation=(
            f"При одинаковой трудоёмкости ({_hours(left.hours) if left.hours is not None else '—'} ч) "
            f"калькуляция указывает {money(left.cost)}, отчёт — {money(right.cost)}."
        ),
        recommendation="Оставьте одну сумму. Если ошибка в калькуляции, поправьте и итог документа.",
        item_id=cluster.key,
        amount_gap=abs((left.cost or 0) - (right.cost or 0)),
        locations=[left.location, right.location],
    )


def _check_rates(cluster: Cluster, findings: list[dict]) -> None:
    grouped: dict[float, WorkItem] = {}
    for item in cluster.items:
        if item.rate is None:
            continue
        grouped.setdefault(round(item.rate, 2), item)
    if len(grouped) < 2:
        return
    rows = list(grouped.values())
    listed = "; ".join(f"{ROLE_LABELS.get(item.role, item.role)} — {money(item.rate)}" for item in rows)
    _add(
        findings,
        type_="rate_mismatch",
        severity="critical",
        confidence=0.94,
        title=f"{cluster.key or cluster.title}: ставка часа различается",
        explanation=listed + ".",
        recommendation="Ставка должна совпадать с заявкой или договором. Иная ставка без основания не принимается.",
        item_id=cluster.key,
        locations=[item.location for item in rows],
    )


def _check_deadlines(cluster: Cluster, findings: list[dict]) -> None:
    grouped: dict[str, WorkItem] = {}
    for item in cluster.items:
        iso = parse_date(item.deadline)
        if iso and iso not in grouped:
            grouped[iso] = item
    if len(grouped) < 2:
        return
    listed = "; ".join(
        f"{ROLE_LABELS.get(item.role, item.role)} — {display_date(iso)}" for iso, item in grouped.items()
    )
    _add(
        findings,
        type_="deadline_mismatch",
        severity="warning",
        confidence=0.9,
        title=f"{cluster.key or cluster.title}: сроки задачи не совпадают",
        explanation=listed + ".",
        recommendation="Сверьте срок с постановкой и заявкой. Если дата сдвинулась, нужен согласованный перенос.",
        item_id=cluster.key,
        locations=[item.location for item in grouped.values()],
    )


def _check_identifiers(facts_list: list[DocFacts], findings: list[dict]) -> None:
    _check_refs(
        facts_list,
        findings,
        attr="application_numbers",
        field="application_number",
        title="Номера заявок в комплекте различаются",
        noun="заявки",
    )
    _check_refs(
        facts_list,
        findings,
        attr="contract_numbers",
        field="contract_number",
        title="Номера договоров в комплекте различаются",
        noun="договора",
    )


def _check_refs(facts_list, findings, attr: str, field: str, title: str, noun: str) -> None:
    grouped: dict[str, dict] = {}
    for facts in facts_list:
        for labeled in getattr(facts, attr):
            key = re.sub(r"\s+", "", labeled.value).upper().replace("Ё", "Е")
            bucket = grouped.setdefault(key, {"value": labeled.value, "docs": [], "locations": []})
            if facts.raw.name not in bucket["docs"]:
                bucket["docs"].append(facts.raw.name)
                bucket["locations"].append(labeled.location)
    if len(grouped) < 2:
        return
    lines = [f"{', '.join(item['docs'])}: № {item['value']}" for item in grouped.values()]
    _add(
        findings,
        type_="identifier_mismatch",
        severity="critical",
        confidence=0.94,
        title=title,
        explanation="В одном комплекте должны быть одни и те же реквизиты. Сейчас номер "
        + noun
        + " указан так: "
        + "; ".join(lines)
        + ".",
        recommendation="Проверьте, не перепутан ли комплект и не остался ли номер из другого договора.",
        field=field,
        locations=[location for item in grouped.values() for location in item["locations"]],
    )


def _check_periods(facts_list: list[DocFacts], findings: list[dict]) -> None:
    labels: list[str] = []
    locations = []
    seen_dates: set[str] = set()
    for facts in facts_list:
        if facts.period_end and facts.period_location:
            seen_dates.add(facts.period_end)
            labels.append(f"{facts.raw.name}: период до {display_date(facts.period_end)}")
            locations.append(facts.period_location)
        if facts.completion_date and facts.completion_location:
            seen_dates.add(facts.completion_date)
            labels.append(f"{facts.raw.name}: работы завершены {display_date(facts.completion_date)}")
            locations.append(facts.completion_location)
    if len(seen_dates) < 2:
        return
    _add(
        findings,
        type_="period_mismatch",
        severity="warning",
        confidence=0.92,
        title="Срок комплекта в документах не совпадает",
        explanation=". ".join(labels) + ".",
        recommendation="Если работы вышли за срок заявки, к отчёту нужно согласование переноса.",
        locations=locations,
    )


def _check_requirements(facts_list: list[DocFacts], findings: list[dict]) -> None:
    requirements = [req for facts in facts_list for req in facts.requirements]
    if not requirements:
        return
    corpus: list[tuple[str, dict]] = []
    for facts in facts_list:
        if facts.raw.role != "report":
            continue
        for index, paragraph in enumerate(facts.raw.paragraphs, start=1):
            corpus.append(
                (
                    paragraph,
                    {
                        "document": facts.raw.name,
                        "role": "report",
                        "role_label": "Отчёт",
                        "label": f"фрагмент {index}",
                        "excerpt": paragraph[:420],
                    },
                )
            )
        for item in facts.items:
            if item.name:
                corpus.append((item.name, item.location))
            if item.result:
                corpus.append((item.result, item.location))
        for table in facts.raw.tables:
            for excel_row, cells in table.rows:
                text = " ".join(cell for cell in cells if cell)
                if text:
                    corpus.append((text, item_location_from_row(facts, table, excel_row, text)))
    for requirement in requirements:
        best_score = 0.0
        best_place = None
        best_text = ""
        for text, place in corpus:
            score = coverage_score(requirement.text, text)
            if score > best_score:
                best_score = score
                best_place = place
                best_text = text
        if best_score >= REQUIREMENT_COVERED:
            continue
        locations = [requirement.location]
        closest = ""
        if best_place is not None and best_text:
            locations.append(best_place)
            closest = f" Ближайший фрагмент отчёта (близость {best_score:.0f} из 100): «{best_text[:240]}»."
        else:
            closest = " В отчёте сопоставимый фрагмент не найден."
        demand = requirement.text.rstrip(".")
        _add(
            findings,
            type_="requirement_gap",
            severity="warning" if best_score < 58 else "info",
            confidence=0.84 if best_score < 58 else 0.58,
            title="Не закрыто: " + clip(demand, 90),
            explanation=f"Постановка требует: «{demand}».{closest}",
            recommendation="Найдите в отчёте результат по этому пункту или зафиксируйте, что требование не закрыто.",
            locations=locations,
        )


def _check_expenses(facts_list: list[DocFacts], findings: list[dict]) -> list[dict]:
    approved = [row for facts in facts_list for row in facts.approved]
    evidences = [facts.evidence for facts in facts_list if facts.evidence is not None]
    view = []
    linked: dict[str, list[tuple[ExpenseLine, EvidenceDoc | None]]] = {}
    for facts in facts_list:
        for expense in facts.expenses:
            match_name, match_score = _match_approved(expense.name, approved)
            evidence = _find_evidence(expense.proof, evidences)
            view.append(
                {
                    "name": expense.name,
                    "amount": expense.amount,
                    "proof": expense.proof,
                    "document": expense.document,
                    "approved_match": match_name,
                    "match_score": match_score,
                    "evidence_amount": evidence.amount if evidence else None,
                    "evidence_document": evidence.document if evidence else None,
                }
            )
            if approved and match_name is None:
                _add(
                    findings,
                    type_="expense_not_in_calculation",
                    severity="warning",
                    confidence=0.8,
                    title=f"Статья «{expense.name}» не найдена в калькуляции",
                    explanation="Название расхода не сопоставилось ни с одной согласованной статьёй возмещаемых расходов.",
                    recommendation="Либо отнесите расход к согласованной статье, либо согласуйте новую.",
                    locations=[expense.location] + ([row.location for row in approved[:3]]),
                )
            if not expense.proof or evidence is None:
                reason = "поле подтверждения пустое" if not expense.proof else f"файл «{expense.proof}» не найден в комплекте"
                _add(
                    findings,
                    type_="expense_without_proof",
                    severity="critical",
                    confidence=0.96,
                    title=f"«{expense.name}» без подтверждающего документа",
                    explanation=f"Сумма {money(expense.amount)}. {reason.capitalize()}.",
                    recommendation="Приложите чек, квитанцию или выписку именно к этой строке.",
                    locations=[expense.location],
                )
            else:
                linked.setdefault(evidence.document.lower(), []).append((expense, evidence))
                if (
                    expense.amount is not None
                    and evidence.amount is not None
                    and abs(expense.amount - evidence.amount) > 1
                ):
                    _add(
                        findings,
                        type_="expense_amount_mismatch",
                        severity="critical",
                        confidence=0.95,
                        title=f"«{expense.name}»: в таблице {money(expense.amount)}, в документе {money(evidence.amount)}",
                        explanation=f"Подтверждение {evidence.document} содержит сумму {money(evidence.amount)}, строка расходов — {money(expense.amount)}.",
                        recommendation="Исправьте сумму в таблице или приложите документ на фактическую сумму.",
                        amount_gap=abs(expense.amount - evidence.amount),
                        locations=[expense.location, evidence.location],
                    )
    for rows in linked.values():
        if len(rows) < 2:
            continue
        names = ", ".join(f"«{expense.name}»" for expense, _ in rows)
        evidence = rows[0][1]
        _add(
            findings,
            type_="duplicate_proof",
            severity="critical",
            confidence=0.97,
            title=f"{evidence.document} приложен к нескольким расходам",
            explanation=f"Один и тот же файл указан у строк: {names}.",
            recommendation="Для каждого расхода нужен свой документ, даже если суммы совпали.",
            locations=[expense.location for expense, _ in rows] + [evidence.location],
        )
    return view


def _check_images(facts_list: list[DocFacts], findings: list[dict]) -> None:
    images = [facts.evidence for facts in facts_list if facts.evidence and facts.evidence.image_hash is not None]
    for index, left in enumerate(images):
        for right in images[index + 1 :]:
            distance = hamming(left.image_hash, right.image_hash)
            if distance > IMAGE_DUP_THRESHOLD:
                continue
            _add(
                findings,
                type_="near_duplicate_image",
                severity="warning",
                confidence=0.9 if distance <= 6 else 0.76,
                title="В комплекте два почти одинаковых изображения",
                explanation=(
                    f"{left.document} и {right.document} близки визуально "
                    f"(расстояние перцептивного хеша {distance} из 64). "
                    "Так бывает при обрезке, смене яркости или повторной вставке того же снимка. "
                    "Это не вывод о подделке."
                ),
                recommendation="Откройте оба файла рядом и решите, не приложено ли одно подтверждение дважды.",
                locations=[left.location, right.location],
            )


def _tasks(clusters: list[Cluster], findings: list[dict]) -> list[dict]:
    tasks = []
    for cluster in clusters:
        linked = [item["id"] for item in findings if cluster.key and item.get("item_id") == cluster.key]
        tasks.append(
            {
                "item_id": cluster.key,
                "title": cluster.title,
                "presence": {role: any(item.role == role for item in cluster.items) for role in WORK_ROLES},
                "names": _field(cluster, "name"),
                "hours": _field(cluster, "hours", numeric=True),
                "costs": _field(cluster, "cost", numeric=True),
                "categories": _field(cluster, "category"),
                "deadlines": _field(cluster, "deadline"),
                "finding_ids": linked,
            }
        )
    return tasks


def _documents_brief(facts_list: list[DocFacts]) -> list[dict]:
    from app.auditor.extract import preview_documents

    return preview_documents(facts_list)


def _match_approved(name: str, approved: list[ApprovedExpense]) -> tuple[str | None, float]:
    best_name = None
    best_score = 0.0
    for row in approved:
        score = similarity(name, row.name)
        if _same_group(name, row.name):
            score = max(score, 70.0)
        if score > best_score:
            best_score = score
            best_name = row.name
    if best_score < 62:
        return None, best_score
    return best_name, best_score


def _same_group(left: str, right: str) -> bool:
    a = norm(left)
    b = norm(right)
    for group in SYNONYM_GROUPS:
        if any(token in a for token in group) and any(token in b for token in group):
            return True
    return False


def _find_evidence(proof: str | None, evidences: list[EvidenceDoc]) -> EvidenceDoc | None:
    if not proof:
        return None
    token = proof.lower().strip()
    for evidence in evidences:
        if evidence.document.lower() == token or token in evidence.document.lower():
            return evidence
    return None


def _field(cluster: Cluster, attr: str, numeric: bool = False) -> dict:
    grouped: dict[str, list[str]] = {}
    for item in cluster.items:
        value = getattr(item, attr)
        if value in (None, ""):
            continue
        if numeric:
            value = _hours(value) if attr == "hours" else money(value)
        else:
            value = str(value)
        bucket = grouped.setdefault(item.role, [])
        if value not in bucket:
            bucket.append(value)
    return {role: " / ".join(values) for role, values in grouped.items()}


def _hours_gap(cluster: Cluster) -> float | None:
    hours = [item.hours for item in cluster.items if item.hours is not None]
    rates = [item.rate for item in cluster.items if item.rate is not None]
    if len(hours) < 2 or not rates:
        return None
    return abs(max(hours) - min(hours)) * rates[0]


def _code(item: WorkItem) -> str:
    return item.norm_id or item.item_id or item.name


def _hours(value: float | None) -> str:
    if value is None:
        return "—"
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.1f}"


def item_location_from_row(facts: DocFacts, table, excel_row: int, text: str) -> dict:
    sheet = f"лист «{table.sheet}», " if table.sheet else f"таблица {table.index}, "
    return {
        "document": facts.raw.name,
        "role": "report",
        "role_label": "Отчёт",
        "label": f"{sheet}строка {excel_row}",
        "excerpt": text[:420],
    }


def _add(findings: list[dict], type_: str, severity: str, confidence: float, title: str, explanation: str, recommendation: str, locations: list[dict], item_id: str | None = None, amount_gap: float | None = None, field: str | None = None) -> None:
    finding = {
        "type": type_,
        "type_label": TYPE_LABELS.get(type_, type_),
        "severity": severity,
        "severity_label": SEVERITY_LABELS[severity],
        "confidence": round(confidence, 2),
        "title": title,
        "explanation": explanation,
        "recommendation": recommendation,
        "item_id": item_id,
        "amount_gap": round(amount_gap, 2) if amount_gap else None,
        "locations": locations,
    }
    if field:
        finding["field"] = field
    findings.append(finding)
