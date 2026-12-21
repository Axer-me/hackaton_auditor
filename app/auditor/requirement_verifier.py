"""Conservative evidence checks after retrieval. No models or data files required."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.auditor.semantic import LEXICAL_REQUIREMENT_LOW, resolve_pair
from app.auditor.textutil import REQUIREMENT_COVERED, coverage_score, norm, norm_item_id

# Restrict negation to predicates about a deliverable. "Не требуется доработка"
# and "не выявлено ошибок" do not negate completion.
_ACTION = (
    r"(?:передан[аоы]?|представлен[аоы]?|предоставлен[аоы]?|направлен[аоы]?|"
    r"подготовлен[аоы]?|выполнен[аоы]?|проведен[аоы]?|завершен[аоы]?|готов[аоы]?|"
    r"получен[аоы]?|принят[аоы]?|составлен[аоы]?|создан[аоы]?|реализован[аоы]?|"
    r"согласован[аоы]?|подписан[аоы]?|разработан[аоы]?|утвержден[аоы]?|"
    r"оформлен[аоы]?|сформирован[аоы]?|запущен[аоы]?|сдан[аоы]?|"
    r"передал[аио]?|предоставил[аио]?|выполнил[аио]?|провел[аио]?|"
    r"проводил(?:ся|ась|ись|ось)|состоял(?:ся|ась|ись|ось))"
)
_NEGATIVE = re.compile(
    rf"\bне (?:был[аио]? )?{_ACTION}\b|\bотсутству(?:ет|ют)\b|\bне удалось\b"
)
_DONE = re.compile(rf"\b{_ACTION}\b")
_PARTIAL = re.compile(
    r"\b(?:частично|не все|не вся|не весь|не для всех|не полностью|"
    r"не в полном объеме|в неполном объеме|за исключением|только часть|лишь часть|"
    r"только (?:один|одна|два|три)|лишь для части|"
    r"только за [а-я0-9 ]{1,45} из [а-я0-9]+|кроме (?!того\b|этого\b)[а-я]+|без сведений о)\b"
)
_PLANNED = re.compile(
    rf"\b(?:буд(?:ет|ут) (?:\w+ )?{_ACTION}|планирует(?:ся)?|запланирован[аоы]?|"
    r"предстоит|планируем|намечен[аоы]?|передадим|направим|подготовим|"
    r"будем|долж(?:ен|на|но|ны) быть|предполагается)\b"
)
_PROGRESS = re.compile(
    r"\b(?:в (?:процессе|работе|разработке|подготовке)|на согласовании|"
    r"готовится|готовятся|разрабатыва(?:ется|ются)|выполня(?:ется|ются)|"
    r"продолжа(?:ется|ются)|вед[еу]тся подготовка)\b"
)
_CODE = re.compile(r"\b[A-ZА-ЯЁ]\s*[-–—]\s*\d{2,4}\b", re.I)

REASONS = {
    "NOT_FULFILLED": "В отчёте есть прямое указание на отсутствие результата",
    "PARTIAL": "Подтверждена только часть результата",
    "PLANNED": "Действие запланировано",
    "IN_PROGRESS": "Работа ещё ведётся",
    "INSUFFICIENT_EVIDENCE": "Подходящий фрагмент относится к другой задаче",
    "CONTRADICTION": "В отчёте есть противоречивые сведения о выполнении",
}


@dataclass(frozen=True)
class Evidence:
    text: str
    location: dict
    lexical: float
    semantic: float | None
    item_id: str | None = None

    @property
    def score(self):
        return max(self.lexical, self.semantic or 0)

    @property
    def decision(self):
        return resolve_pair(self.lexical, self.semantic, lexical_high=REQUIREMENT_COVERED,
                            lexical_low=LEXICAL_REQUIREMENT_LOW)

    def other_task(self, expected):
        if not expected:
            return False
        if self.item_id:
            return norm_item_id(self.item_id) != norm_item_id(expected)
        codes = {norm_item_id(code) for code in _CODE.findall(self.text)}
        return bool(codes) and norm_item_id(expected) not in codes


@dataclass(frozen=True)
class Review:
    status: str
    evidence: tuple[Evidence, ...]


def _statement(text: str) -> str | None:
    value = norm(text)
    value = re.sub(r"\b(?:замечания|ошибки|дефекты|недостатки) отсутствуют\b", "", value)
    value = re.sub(r"\bотсутствуют (?:замечания|ошибки|дефекты|недостатки)\b", "", value)
    if _PARTIAL.search(value):
        return "PARTIAL"
    if _NEGATIVE.search(value):
        if _DONE.search(_NEGATIVE.sub(" ", value)):
            return "PARTIAL"
        return "NOT_FULFILLED"
    if _PLANNED.search(value):
        return "PLANNED"
    if _PROGRESS.search(value):
        return "IN_PROGRESS"
    if _DONE.search(value):
        return "FULFILLED"
    return None


def _statuses(demand, text):
    # A note about a different subject in a neighbouring sentence should
    # not cancel a positive statement. Keep compound deliverables together.
    sentences = re.split(r"(?<=[.!?])\s+", text)
    if len(sentences) == 1:
        return {_statement(text)}
    scores = [coverage_score(demand, s) for s in sentences]
    return {_statement(s) for s, score in zip(sentences, scores)
            if score >= REQUIREMENT_COVERED or score == max(scores)}


def verify(demand: str, item_id: str | None, candidates: list[Evidence]):
    """Return the closest applicable fragment and any reason to request review."""
    ranked = sorted(candidates, key=lambda x: x.score, reverse=True)
    applicable = [c for c in ranked if not c.other_task(item_id)]
    best = next((c for c in applicable if c.decision == "match"), None)
    if best is None:
        foreign = next((c for c in ranked if c.decision == "match"), None)
        if foreign:
            return foreign, Review("INSUFFICIENT_EVIDENCE", (foreign,))
        best = applicable[0] if applicable else None

    signals = {}
    for candidate in applicable:
        if candidate.decision == "nomatch":
            continue
        for status in _statuses(demand, candidate.text):
            if status and (candidate.decision == "match" or status != "FULFILLED"):
                signals.setdefault(status, candidate)
    for status in ("NOT_FULFILLED", "PARTIAL", "IN_PROGRESS", "PLANNED"):
        if status in signals:
            adverse = signals[status]
            if "FULFILLED" in signals:
                positive = signals["FULFILLED"]
                sources = (adverse,) if positive == adverse else (adverse, positive)
                return best, Review("CONTRADICTION", sources)
            return best, Review(status, (adverse,))
    return best, None
