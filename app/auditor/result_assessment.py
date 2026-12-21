"""Two independent questions about the same evidence: scope and usability."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from app.auditor.requirement_verifier import Evidence
from app.auditor.textutil import norm

# Operational policy for the demo. Never used as a contractual minimum.
CRITICAL_UNDELIVERED_PCT = Decimal("95")

STATUS_LABELS = {
    "FULFILLED": "Выполнено", "NOT_FULFILLED": "Не выполнено",
    "PARTIAL": "Частично выполнено", "INSUFFICIENT_EVIDENCE": "Недостаточно данных",
    "CONTRADICTION": "Противоречие",
}
RISK_LABELS = {
    "critical": "Критический риск", "warning": "Есть риск",
    "none": "Проверяемый риск не выявлен", "unknown": "Риск не оценён",
}


@dataclass(frozen=True)
class Assessment:
    status: str
    compliance_reason: str
    risk: str
    risk_reason: str
    metrics: dict
    evidence: tuple[Evidence, ...]
    recommendation: str


_MAIL = r"(?:(?:e-?mail|электронн\w*)[\s-]*)?рассыл(?:ок|к[аиуе])\b"
_COUNT = rf"(?<![\w.,-])(\d{{1,8}})\s+{_MAIL}"
_DELIVERY = r"(?:доставляемост\w*|доставк(?:[аиу]|ой)|доставлен(?:[аоы]|ных)?|доставить)"
_LETTERS = r"(?:писем|письма|сообщени[йя])"
_PERCENT = r"(?<![\d.,-])(?P<pct>\d{1,3}(?:[.,]\d+)?)\s*%"
_BOUND = r"(?:не менее|не ниже|как минимум|минимум|от|>=|≥)"
# Bind a number directly to delivery, never simply take the first % in a row.
_RATE = re.compile(
    rf"\b(?P<neg>не\s*)?(?P<metric>{_DELIVERY})\b"
    rf"(?:\s+{_LETTERS})?\s*(?:составил[ао]?|должн[аоы] (?:быть|составлять)|только|всего|лишь|[:—–-])?\s*"
    rf"(?P<bound>{_BOUND})?\s*{_PERCENT}"
)
_REVERSE_RATE = re.compile(
    rf"(?P<bound>{_BOUND})?\s*{_PERCENT}\s*(?:{_LETTERS}\s+)?"
    rf"(?:(?:были|было|должны быть|должно быть)\s+)?(?P<neg>не\s*)?"
    rf"(?:(?:были|было)\s+)?(?P<metric>доставлен[аоы]?|доставки|доставляемости)\b"
)
_DONE = r"(?:проведен[аоы]?|выполнен[аоы]?|осуществлен[аоы]?|отправлен[аоы]?|провели|выполнили)"
_ACTUAL = re.compile(rf"\b{_DONE}\s+(?:всего |только )?{_COUNT}|{_COUNT}\s+{_DONE}\b")
_NO_MAIL = re.compile(r"\bне (?:был[оиа] )?(?:проведен[аоы]?|проводил[аио]сь|выполнен[аоы]?)\b")
_PLAN = re.compile(r"\b(?:план\w*|будет|будут|ожидается|предстоит|должн\w*|целев\w*)\b")
_BACKUP = re.compile(r"\bрезервн\w+ копи\w+\b")


def _clean(text):
    return " ".join(text.lower().replace("ё", "е").replace("‑", "-").split())


def _rates(text, *, target):
    for pattern in (_RATE, _REVERSE_RATE):
        for match in pattern.finditer(text):
            value = Decimal(match["pct"].replace(",", "."))
            if not target and (match["bound"] or match["metric"] == "доставить"):
                continue
            if value > 100 or (target and match["neg"]):
                yield None
            else:
                yield 100 - value if match["neg"] else value


def _pct(number):
    return f"{Decimal(str(number)).normalize():f}%".replace(".", ",")


def _mailing(demand, sources):
    goal = int(re.search(_COUNT, demand)[1])
    targets = set(_rates(demand, target=True))
    minimum = next(iter(targets)) if len(targets) == 1 else None
    ambiguous = (bool(targets) and minimum is None) or (
        "%" in demand and bool(re.search(_DELIVERY, demand)) and not targets
    )
    counts, rates = set(), set()
    for source in sources:
        for clause in re.split(r"(?<!\d)[.,;!?]|[.,;!?](?!\d)|\b(?:но|однако)\b", _clean(source.text)):
            if _PLAN.search(clause):
                continue
            if re.search(_MAIL, clause) and _NO_MAIL.search(clause):
                counts.add(0)
            else:
                for before, after in _ACTUAL.findall(clause):
                    counts.add(int(before or after))
            rates.update(_rates(clause, target=False))
    count = next(iter(counts)) if len(counts) == 1 else None
    rate = next(iter(rates)) if len(rates) == 1 else None
    metrics = {
        "required_mailings": goal, "actual_mailings": count,
        "minimum_delivery_pct": float(minimum) if minimum is not None else None,
        "delivery_pct": float(rate) if rate is not None else None,
    }
    reasons = []
    if count is not None:
        reasons.append(f"Проведено рассылок по отчёту — {count}, требуется {goal}.")
    else:
        reasons.append("Фактическое количество рассылок не установлено.")
    if ambiguous:
        reasons.append("Условие доставки требует ручной сверки.")
    elif minimum is not None:
        reasons.append(f"Минимум по ТЗ — {_pct(minimum)}. " + (
            ("Минимум достигнут." if rate >= minimum else "Минимум не достигнут.")
            if rate is not None else "Доля доставки не подтверждена."
        ))
    else:
        reasons.append("Минимальная доля доставки в пункте ТЗ не задана.")

    conflicting_rates = len(rates - {None}) > 1
    if len(counts) > 1 or (minimum is not None and conflicting_rates):
        status = "CONTRADICTION"
        reasons.append("В отчёте указаны разные значения.")
    elif (count is not None and count < goal) or (
        minimum is not None and rate is not None and rate < minimum
    ):
        status = "NOT_FULFILLED"
    elif ambiguous or count is None or (minimum is not None and rate is None):
        status = "INSUFFICIENT_EVIDENCE"
    else:
        status = "FULFILLED"

    if conflicting_rates:
        risk, detail = "warning", "Противоречивые данные о доставке требуют сверки."
    elif rate is None:
        risk, detail = "unknown", "Нет однозначной доли доставленных писем."
    elif 100 - rate >= CRITICAL_UNDELIVERED_PCT:
        risk = "critical"
        detail = (f"Доставлено {_pct(rate)}, не доставлено {_pct(100 - rate)}. "
                  f"Порог критического риска — от {_pct(CRITICAL_UNDELIVERED_PCT)} недоставки.")
    else:
        risk, detail = "none", f"Доставлено {_pct(rate)}. Порог критической недоставки не достигнут."
    return Assessment(status, " ".join(reasons), risk, detail, metrics, sources,
                      "Сверьте число запусков, журнал доставки и причины возвратов писем.")


def _backup(demand, sources):
    statements = [norm(line) for s in sources for line in re.split(r"[.!?;,]", s.text)]
    creation = [s for s in statements if _BACKUP.search(s)]
    failed = any(re.search(r"\bне (?:была )?(?:создана|создали|создавалась|удалось создать)\b", s)
                 for s in creation)
    created = any(
        re.search(r"\b(?:создана|создали)\b", s)
        and not re.search(r"\b(?:не|не была|будет|должна быть) (?:создана|создали)\b", s)
        and not _PLAN.search(s) for s in creation
    )
    damaged = any(re.search(
        r"\b(?:файл(?: копии)?|архив|копия) (?:был[ао]? )?(?:поврежден[ао]?|не читается)\b|"
        r"\b(?:невозможно восстановить|восстановление невозможно)\b", line
    ) for line in statements)
    checks = [
        ("восстановление", r"\bвосстановлени\w*\b", r"выполнен[ао]|проведен[ао]|проверен[ао]|проверялось|проводилось|успешно"),
        ("акт", r"\bакт(?:а|ом)?\b", r"подписан"),
    ]
    missing, unverified, risks = [], [], []
    for label, subject, action in checks:
        prefix = rf"{subject} (?:был[ао]? )?"
        negative = any(re.search(rf"{prefix}не (?:{action})\b", s) for s in statements)
        positive = any(re.search(rf"{prefix}(?:{action})\b", s) for s in statements)
        if negative:
            risks.append(label)
        if re.search(subject, norm(demand)):
            if negative:
                missing.append(label)
            elif not positive:
                unverified.append(label)

    if damaged:
        status, reason = "NOT_FULFILLED", "Копия непригодна для использования."
    elif created and failed:
        status, reason = "CONTRADICTION", "Создание копии одновременно подтверждается и отрицается."
    elif failed:
        status, reason = "NOT_FULFILLED", "Отчёт прямо отрицает создание копии."
    elif not created:
        status, reason = "INSUFFICIENT_EVIDENCE", "Создание копии не подтверждено."
    elif missing:
        status, reason = "PARTIAL", "Копия создана. Не выполнено по ТЗ — " + ", ".join(missing) + "."
    elif unverified:
        status, reason = "INSUFFICIENT_EVIDENCE", "Нет подтверждения по ТЗ — " + ", ".join(unverified) + "."
    else:
        status, reason = "FULFILLED", "Отчёт подтверждает создание копии и указанные в пункте условия."

    if damaged or (failed and not created):
        risk, detail = "critical", "Согласно отчёту пригодной копии нет."
    elif risks:
        risk, detail = "warning", "Не подтверждены следующие действия — " + ", ".join(risks) + "."
    elif status != "FULFILLED":
        risk, detail = "unknown", "Требуется уточнение результата."
    else:
        risk, detail = "none", "В отчёте нет явных признаков непригодности копии."
    return Assessment(status, reason, risk, detail, {}, sources,
                      "Проверьте целостность копии, протокол восстановления и условия приёмки.")


def _mailing_task(demand):
    return re.search(_COUNT, demand) and re.search(
        r"\b(?:провести|проведение|проведены|выполнить|осуществить|отправить|организовать)\b|^\d", demand
    )


def _backup_task(demand):
    return _BACKUP.search(demand) and (re.search(r"\bсозда\w*\b", demand) or demand.startswith("резервная копия"))


def standalone_task(line: str) -> bool:
    """Recognize a short specification even without a numbered requirements section."""
    text = _clean(line)
    return bool(_mailing_task(text) or _backup_task(text))


def delivery_continuation(previous: str, line: str) -> bool:
    text = _clean(line)
    if "%" not in text or not _mailing_task(_clean(previous)) or not re.search(_DELIVERY, text):
        return False
    return bool(re.match(rf"^(?:(?:минимальный )?процент |доля )?(?:{_DELIVERY}|{_BOUND} \d)", text))


def assess(demand: str, item_id: str | None, candidates: list[Evidence]) -> Assessment | None:
    """Apply domain rules only to supported requirements and same-task evidence."""
    demand = _clean(demand)
    if _mailing_task(demand):
        topic = re.compile(_MAIL)
        continuation = re.compile(rf"(?:{_DELIVERY}|{_PERCENT}|не доставлен\w*)")
        evaluate = _mailing
    elif _backup_task(demand):
        topic = _BACKUP
        continuation = re.compile(r"(?:файл|архив|копия|акт|восстановление)\b")
        evaluate = _backup
    else:
        return None

    sources = []
    for i, candidate in enumerate(candidates):
        if candidate.other_task(item_id) or not topic.search(_clean(candidate.text)):
            continue
        if not sources or sources[-1] != candidate:
            sources.append(candidate)
        # One adjacent paragraph in the same report may contain the outcome.
        # Do not concatenate neighbouring table rows or cross task boundaries.
        label = candidate.location.get("label", "")
        if i + 1 < len(candidates) and label.startswith("фрагмент "):
            following = candidates[i + 1]
            if (following.location.get("document") == candidate.location.get("document")
                    and following.location.get("label", "").startswith("фрагмент ")
                    and not following.other_task(item_id)
                    and continuation.match(_clean(following.text))):
                sources.append(following)
    return evaluate(demand, tuple(sources))
