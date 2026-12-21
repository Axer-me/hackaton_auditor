from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.auditor.contract_requirements import contract_reviews
from app.auditor.extract import ApprovedExpense, DocFacts, EvidenceDoc, ExpenseLine, WorkItem, locate
from app.auditor.gray_zone import GrayZone
from app.auditor.images import IMAGE_DUP_THRESHOLD, hamming
from app.auditor.parse import ROLE_LABELS
from app.auditor.requirement_verifier import Evidence, REASONS, verify
from app.auditor.result_assessment import RISK_LABELS, STATUS_LABELS, assess
from app.auditor.semantic import (
    LEXICAL_EXPENSE_LOW,
    LEXICAL_LINK_LOW,
    LEXICAL_REQUIREMENT_LOW,
    SEM_LOW,
    SemanticIndex,
    resolve_pair,
)
from app.auditor.textutil import (
    NAME_DIVERGENCE,
    NAME_LINK,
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
    "result_risk": "Риск результата",
    "semantic_review": "Смысловая проверка",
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


def build_report(
    facts_list: list[DocFacts],
    semantic: SemanticIndex | None = None,
    gray: GrayZone | None = None,
) -> dict:
    semantic = semantic if semantic is not None else SemanticIndex()
    gray = gray if gray is not None else GrayZone(judge=None)
    findings: list[dict] = []
    items = [item for facts in facts_list for item in facts.items]
    clusters = cluster_items(items, semantic, gray, findings)
    _check_read_errors(facts_list, findings)
    _check_package(facts_list, findings)
    _check_arithmetic(facts_list, findings)
    _check_anomalies(facts_list, findings)
    total_facts = facts_list
    if any(f.raw.role == "contract" for f in facts_list):
        total_facts = [f for f in facts_list if f.raw.role in SOURCE_ROLES]
    _check_totals(total_facts, findings)
    _check_clusters(clusters, findings, semantic)
    reference_facts = facts_list
    if any(f.raw.role == "contract" for f in facts_list):
        reference_facts = [f for f in facts_list if f.raw.role in SOURCE_ROLES]
    _check_identifiers(reference_facts, findings)
    _check_periods(reference_facts, findings)
    assessments = _check_requirements(facts_list, findings, semantic, gray)
    expenses = _check_expenses(facts_list, findings, semantic, gray)
    _check_images(facts_list, findings)
    from app.auditor.customer import check_customer
    financial_checks = check_customer(facts_list, findings) or []
    check_outline = not any(f["type"] == "customer_outline" for f in findings)
    for issue in contract_reviews(facts_list, check_outline=check_outline):
        _add(findings, type_="requirement_gap", severity="warning", confidence=0.7, **issue)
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
        "coverage": _coverage(facts_list),
        "financial_checks": financial_checks,
        "requirement_assessments": assessments,
        "summary": summary,
        "findings": findings,
        "tasks": tasks,
        "expenses": expenses,
        "documents": _documents_brief(facts_list),
        "engine": {
            "name": "rule-auditor",
            "version": "1.1",
            "llm": gray.enabled,
            "offline": True,
            "checks": [
                "Извлечение таблиц, реквизитов, сроков и требований",
                "Сопоставление задач по коду, а при его отсутствии — по формулировке",
                "Пересчёт строк: часы × ставка, итог, повторы и аномалии",
                "Сверка заявки, калькуляции, постановки и отчёта",
                "Поиск требований постановки в тексте отчёта",
                "Расходы, подтверждающие файлы и близкие изображения",
            ],
            "layers": {
                "rules": True,
                "embeddings": semantic.enabled,
                "llm": gray.enabled,
                "llm_calls": gray.used,
                "llm_gray_total": gray.seen,
            },
        },
    }


def _too_short_to_link(name: str) -> bool:
    text = norm(name)
    return len(text) < 8


def cluster_items(
    items: list[WorkItem],
    semantic: SemanticIndex,
    gray: GrayZone,
    findings: list[dict],
) -> list[Cluster]:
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
        best_lexical = -1.0
        best_semantic: float | None = None
        best_name = ""
        for cluster in clusters:
            if cluster.key and item.norm_id and cluster.key != item.norm_id:
                continue
            for other in cluster.items:
                lexical = similarity(item.name, other.name)
                meaning = None if _too_short_to_link(item.name) or _too_short_to_link(other.name) else semantic.score(item.name, other.name)
                rank = max(lexical, meaning or 0)
                if rank > max(best_lexical, best_semantic or 0):
                    best = cluster
                    best_lexical = lexical
                    best_semantic = meaning
                    best_name = other.name
        decision = "nomatch"
        if best is not None and best_lexical >= 0:
            decision = resolve_pair(
                best_lexical,
                best_semantic,
                lexical_high=NAME_LINK,
                lexical_low=LEXICAL_LINK_LOW,
            )
            if decision == "gray":
                verdict = gray.ask(item.name, best_name)
                decision = _apply_gray_link(findings, item, best_name, best_lexical, best_semantic, verdict)
        if decision == "match" and best is not None:
            best.items.append(item)
            continue
        clusters.append(Cluster(None, [item]))
    clusters.sort(key=lambda cluster: (cluster.key is None, cluster.key or cluster.title))
    return clusters


def _apply_gray_link(findings, item, other_name, lexical, meaning, verdict) -> str:
    if verdict is not None and verdict.same:
        _add(
            findings,
            type_="semantic_review",
            severity="info",
            confidence=0.62,
            title="Похоже, это одна работа без общего кода",
            explanation=(
                f"«{item.name}» и «{other_name}» попали в серую полосу. "
                "Модель считает, что это одна работа. Это не окончательное решение."
            ),
            recommendation="Сверьте обе формулировки и решите, одна это позиция или две.",
            locations=[item.location],
            lexical_score=lexical,
            semantic_score=meaning,
            judgment="same",
            quotes=[verdict.quote_left, verdict.quote_right],
        )
        return "match"
    if verdict is not None:
        _add(
            findings,
            type_="semantic_review",
            severity="info",
            confidence=0.62,
            title="Похоже, это разные работы",
            explanation=(
                f"«{item.name}» и «{other_name}» попали в серую полосу. "
                "Модель не считает их одной работой. Это не окончательное решение."
            ),
            recommendation="Если это всё же одна позиция, заведите ей общий код.",
            locations=[item.location],
            lexical_score=lexical,
            semantic_score=meaning,
            judgment="different",
            quotes=[verdict.quote_left, verdict.quote_right],
        )
        return "nomatch"
    _add(
        findings,
        type_="semantic_review",
        severity="info",
        confidence=0.5,
        title="Возможно, это одна работа. Нужен человек",
        explanation=(
            f"«{item.name}» и «{other_name}» не разобраны уверенно ни словами, ни эмбеддингом. "
            "Модель не дала опоры на цитаты или не была вызвана."
        ),
        recommendation="Сверьте формулировки вручную.",
        locations=[item.location],
        lexical_score=lexical,
        semantic_score=meaning,
    )
    return "nomatch"


def _check_read_errors(facts_list: list[DocFacts], findings: list[dict]) -> None:
    for facts in facts_list:
        if not facts.raw.error:
            continue
        failed_pages = [page for page in facts.raw.pages if page.error]
        locations = [
            {"document": facts.raw.name, "role": facts.raw.role, "role_label": "Документ",
             "page": page.number, "label": f"страница {page.number}", "excerpt": page.error}
            for page in failed_pages[:10]
        ]
        if not locations:
            locations = [{"document": facts.raw.name, "role": facts.raw.role,
                          "role_label": "Документ", "label": "файл", "excerpt": facts.raw.error}]
        _add(
            findings,
            type_="read_error",
            severity="warning",
            confidence=0.99,
            title=f"Файл {facts.raw.name} прочитан не полностью",
            explanation=facts.raw.error,
            recommendation="Откройте файл вручную или сохраните его в docx, xlsx или pdf с текстовым слоем.",
            locations=locations,
        )


def _check_package(facts_list: list[DocFacts], findings: list[dict]) -> None:
    present = {facts.raw.role for facts in facts_list}
    if present & {"contract", "financial", "act", "invoice"}:
        return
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


def _check_clusters(clusters: list[Cluster], findings: list[dict], semantic: SemanticIndex) -> None:
    for cluster in clusters:
        _check_duplicate(cluster, findings)
        _check_presence(cluster, findings)
        _check_names(cluster, findings, semantic)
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


def _check_names(cluster: Cluster, findings: list[dict], semantic: SemanticIndex) -> None:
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
    if left.document == right.document:
        return
    meaning = semantic.score(left.name, right.name)
    severity = "critical" if meaning is not None and meaning <= SEM_LOW else "warning"
    meaning_note = ""
    if meaning is not None:
        meaning_note = f" Смысловая близость {meaning:.0f} из 100. Она не отменяет это замечание."
        if meaning <= SEM_LOW:
            meaning_note += " Смысл тоже далёкий: проверьте, не попал ли в строку чужой код."
    _add(
        findings,
        type_="name_mismatch",
        severity=severity,
        confidence=0.8 if score < 55 else 0.68,
        title=f"{cluster.key or 'Задача'}: формулировки разошлись",
        explanation=(
            f"Код совпадает, а названия заметно различаются (близость слов {score:.0f} из 100). "
            f"{ROLE_LABELS.get(left.role, left.role)}: «{left.name}». {ROLE_LABELS.get(right.role, right.role)}: «{right.name}»."
            f"{meaning_note}"
        ),
        recommendation="Убедитесь, что это одна и та же работа, а не чужой код, скопированный в строку.",
        item_id=cluster.key,
        locations=[left.location, right.location],
        lexical_score=score,
        semantic_score=meaning,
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


def _record_assessment(requirement, result, findings):
    locations = [requirement.location]
    for source in result.evidence:
        if source.location not in locations:
            locations.append(source.location)
    status = STATUS_LABELS[result.status]
    risk = RISK_LABELS[result.risk]
    assessment = {
        "requirement": requirement.text, "item_id": requirement.item_id,
        "requirement_status": result.status, "status_label": status,
        "compliance_reason": result.compliance_reason,
        "risk": result.risk, "risk_label": risk, "risk_reason": result.risk_reason,
        "metrics": result.metrics, "locations": locations,
    }
    fulfilled = result.status == "FULFILLED"
    if not fulfilled or result.risk in ("critical", "warning"):
        _add(
            findings, type_="result_risk" if fulfilled else "requirement_gap",
            severity="critical" if result.risk == "critical" else "warning", confidence=0.8,
            title=f"{risk if fulfilled else status} — {clip(requirement.text, 90)}",
            explanation=f"По ТЗ — {status.lower()}. {result.compliance_reason} {risk}. {result.risk_reason}",
            recommendation=result.recommendation, locations=locations,
            item_id=requirement.item_id, requirement_status=result.status,
        )
    return assessment


def _check_requirements(facts_list: list[DocFacts], findings: list[dict], semantic: SemanticIndex, gray: GrayZone) -> list[dict]:
    assessments = []
    requirements = [req for facts in facts_list for req in facts.requirements]
    if not requirements:
        return assessments
    corpus: list[tuple[str, dict, str | None]] = []
    for facts in facts_list:
        if facts.raw.role != "report":
            continue
        for index, paragraph in enumerate(facts.raw.paragraphs, start=1):
            corpus.append((paragraph, locate(facts.raw, f"фрагмент {index}", paragraph), None))
        for item in facts.items:
            if item.name:
                corpus.append((item.name, item.location, item.norm_id))
            if item.result:
                corpus.append((item.result, item.location, item.norm_id))
        for table in facts.raw.tables:
            for excel_row, cells in table.rows:
                text = " ".join(cell for cell in cells if cell)
                if text:
                    corpus.append((text, item_location_from_row(facts, table, excel_row, text), None))
    report_ids = {
        item.norm_id
        for facts in facts_list
        if facts.raw.role == "report"
        for item in facts.items
        if item.norm_id
    }
    for requirement in requirements:
        if requirement.item_id and requirement.item_id not in report_ids:
            continue
        candidates = [
            Evidence(text, place, coverage_score(requirement.text, text),
                     semantic.score(requirement.text, text), code)
            for text, place, code in corpus
        ]
        result = assess(requirement.text, requirement.item_id, candidates)
        if result is not None:
            assessments.append(_record_assessment(requirement, result, findings))
            continue
        best, review = verify(requirement.text, requirement.item_id, candidates)
        if review:
            source = review.evidence[0]
            _add(
                findings, type_="requirement_gap", severity="warning", confidence=0.8,
                title=REASONS[review.status] + " — " + clip(requirement.text, 90),
                explanation=f"Требование «{requirement.text}». {REASONS[review.status]}.",
                recommendation="Сверьте код задачи, перечень результатов и факт их передачи.",
                locations=[requirement.location] + [e.location for e in review.evidence],
                item_id=requirement.item_id, lexical_score=source.lexical,
                semantic_score=source.semantic, requirement_status=review.status,
            )
            continue
        best_score = best.lexical if best else 0.0
        best_semantic = best.semantic if best else None
        best_place = best.location if best else None
        best_text = best.text if best else ""
        decision = best.decision if best else "nomatch"
        if decision == "match":
            continue
        demand = requirement.text.rstrip(".")
        locations = [requirement.location]
        if best_place is not None:
            locations.append(best_place)
        if decision == "gray":
            _review_requirement(findings, gray, demand, best_text, best_score, best_semantic, locations)
            continue
        closest = ""
        if best_text:
            closest = f" Ближайший фрагмент отчёта (близость слов {best_score:.0f} из 100): «{best_text[:240]}»."
        else:
            closest = " В отчёте сопоставимый фрагмент не найден."
        _add(
            findings,
            type_="requirement_gap",
            severity="warning" if best_score < LEXICAL_REQUIREMENT_LOW else "info",
            confidence=0.84 if best_score < LEXICAL_REQUIREMENT_LOW else 0.58,
            title="Не закрыто: " + clip(demand, 90),
            explanation=f"Постановка требует: «{demand}».{closest}",
            recommendation="Найдите в отчёте результат по этому пункту или зафиксируйте, что требование не закрыто.",
            locations=locations,
            item_id=requirement.item_id,
            lexical_score=best_score,
            semantic_score=best_semantic,
        )
    return assessments


def _review_requirement(findings, gray: GrayZone, demand, best_text, lexical, meaning, locations) -> None:
    verdict = gray.ask(demand, best_text) if best_text else None
    if verdict is None:
        _add(
            findings,
            type_="semantic_review",
            severity="info",
            confidence=0.5,
            title="Требование в серой зоне: " + clip(demand, 80),
            explanation="Слова и эмбеддинг не дали уверенного ответа. Модель не оперлась на цитаты или не вызывалась. Это не окончательное решение.",
            recommendation="Проверьте ближайший фрагмент отчёта вручную.",
            locations=locations,
            lexical_score=lexical,
            semantic_score=meaning,
        )
        return
    same = verdict.same
    _add(
        findings,
        type_="semantic_review",
        severity="info" if same else "warning",
        confidence=0.62,
        title=("Похоже, требование закрыто: " if same else "Похоже, требование не закрыто: ") + clip(demand, 70),
        explanation=(
            "Модель сравнила требование и ближайший фрагмент отчёта. "
            "Это не окончательное решение и не критичное замечание."
        ),
        recommendation="Сверьте две цитаты и решите, закрыт ли пункт.",
        locations=locations,
        lexical_score=lexical,
        semantic_score=meaning,
        judgment="same" if same else "different",
        quotes=[verdict.quote_left, verdict.quote_right],
    )


def _check_expenses(facts_list: list[DocFacts], findings: list[dict], semantic: SemanticIndex, gray: GrayZone) -> list[dict]:
    approved = [row for facts in facts_list for row in facts.approved]
    evidences = [facts.evidence for facts in facts_list if facts.evidence is not None]
    view = []
    linked: dict[str, list[tuple[ExpenseLine, EvidenceDoc | None]]] = {}
    for facts in facts_list:
        for expense in facts.expenses:
            match_name, match_score, meaning = _match_approved(expense.name, approved, semantic, gray, findings)
            evidence = _find_evidence(expense.proof, evidences)
            view.append(
                {
                    "name": expense.name,
                    "amount": expense.amount,
                    "proof": expense.proof,
                    "document": expense.document,
                    "approved_match": match_name,
                    "match_score": match_score,
                    "semantic_score": meaning,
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


def _match_approved(
    name: str,
    approved: list[ApprovedExpense],
    semantic: SemanticIndex,
    gray: GrayZone,
    findings: list[dict],
) -> tuple[str | None, float, float | None]:
    best_name = None
    best_score = 0.0
    best_meaning: float | None = None
    synonym_hit = False
    for row in approved:
        score = similarity(name, row.name)
        meaning = semantic.score(name, row.name)
        grouped = _same_group(name, row.name)
        rank = max(score, 70.0 if grouped else 0, meaning or 0)
        if rank > max(best_score, best_meaning or 0):
            best_score = score
            best_meaning = meaning
            best_name = row.name
            synonym_hit = grouped
    if synonym_hit or best_score >= 62:
        return best_name, best_score, best_meaning
    decision = resolve_pair(
        best_score,
        best_meaning,
        lexical_high=62,
        lexical_low=LEXICAL_EXPENSE_LOW,
    )
    if decision == "match":
        return best_name, best_score, best_meaning
    if decision == "gray" and best_name:
        verdict = gray.ask(name, best_name)
        if verdict is not None and verdict.same:
            _add(
                findings,
                type_="semantic_review",
                severity="info",
                confidence=0.62,
                title=f"Похоже, «{name}» относится к согласованной статье",
                explanation="Модель сопоставила расход со статьёй калькуляции. Это не окончательное решение.",
                recommendation="Проверьте, та ли это статья возмещения.",
                locations=[],
                lexical_score=best_score,
                semantic_score=best_meaning,
                judgment="same",
                quotes=[verdict.quote_left, verdict.quote_right],
            )
            return best_name, best_score, best_meaning
        if verdict is not None:
            return None, best_score, best_meaning
        _add(
            findings,
            type_="semantic_review",
            severity="info",
            confidence=0.5,
            title=f"Статья «{name}» в серой зоне",
            explanation="Неясно, есть ли такая статья в калькуляции. Модель не дала цитат или не вызывалась.",
            recommendation="Сопоставьте расход со списком возмещаемых статей вручную.",
            locations=[],
            lexical_score=best_score,
            semantic_score=best_meaning,
        )
        return best_name, best_score, best_meaning
    return None, best_score, best_meaning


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
    from pathlib import PurePath
    import unicodedata
    def normalized(value):
        return unicodedata.normalize("NFC", value.replace("\\", "/").rsplit("/", 1)[-1]).casefold().strip()
    token = normalized(proof)
    exact = [e for e in evidences if normalized(e.document) == token]
    if len(exact) == 1:
        return exact[0]
    if exact:
        return None
    stems = [e for e in evidences if PurePath(normalized(e.document)).stem == token]
    return stems[0] if len(stems) == 1 else None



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


def _add(
    findings: list[dict],
    type_: str,
    severity: str,
    confidence: float,
    title: str,
    explanation: str,
    recommendation: str,
    locations: list[dict],
    item_id: str | None = None,
    amount_gap: float | None = None,
    field: str | None = None,
    lexical_score: float | None = None,
    semantic_score: float | None = None,
    judgment: str | None = None,
    quotes: list[str] | None = None,
    requirement_status: str | None = None,
) -> None:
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
        "lexical_score": None if lexical_score is None else round(lexical_score, 2),
        "semantic_score": None if semantic_score is None else round(semantic_score, 2),
        "judgment": judgment,
        "quotes": quotes or [],
    }
    if field:
        finding["field"] = field
    if requirement_status:
        finding["requirement_status"] = requirement_status
    findings.append(finding)


def _coverage(facts_list):
    pages = [page for facts in facts_list for page in getattr(facts.raw, "pages", [])]
    unread = sum(bool(page.error) or not page.text.strip() for page in pages)
    limitations = []
    if unread:
        limitations.append(f"Не удалось полностью прочитать {unread} страниц. На них могут оставаться необнаруженные ошибки.")
    if any(f.raw.error for f in facts_list):
        limitations.append("Часть файлов прочитана с ограничениями. Подробности приведены в замечаниях о чтении.")
    if any(f.raw.role in {"contract", "financial", "act", "invoice"} for f in facts_list):
        limitations.extend([
            "Содержание фотографий и полнота визуального подтверждения услуг требуют проверки специалистом.",
            "Автоматическая проверка использует распознанные реквизиты и таблицы. Неоднозначные связи первичных документов и все условия приложений к договору требуют ручной сверки.",
            "Официальный курс валют проверяется по приложенным материалам. Внешний источник курсов при проверке не запрашивается.",
        ])
    return {"pages_total": len(pages), "pages_read": len(pages)-unread,
            "pages_unread": unread, "limitations": limitations}
