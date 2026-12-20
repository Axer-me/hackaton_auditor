"""Локальные эмбеддинги для смысловой близости.

Модель intfloat/multilingual-e5-large через fastembed. Обе фразы считаются
с префиксом query, чтобы сравнение было симметричным. Если модели нет,
слой выключен и проверки остаются на сравнении слов.
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np

MODEL_NAME = "intfloat/multilingual-e5-large"

# Пороги на шкале 0–100. Это choose_thresholds от первой половины
# tests/semantic_pairs.json. Вторая половина границу не двигает.
# Запас в 3 пункта не даёт сжатым оценкам E5 превращать соседний балл в твёрдое решение.
SEM_LOW = 77.72
SEM_HIGH = 85.05
THRESHOLD_MARGIN = 3.0

LEXICAL_LINK_LOW = 55.0
LEXICAL_REQUIREMENT_LOW = 58.0
LEXICAL_EXPENSE_LOW = 45.0


def model_dir() -> Path:
    configured = os.environ.get("AUDITOR_MODEL_DIR")
    if configured:
        path = Path(configured)
    elif Path("D:/").exists():
        path = Path("D:/auditor-models")
    else:
        path = Path(__file__).resolve().parents[2] / "models"
    path.mkdir(parents=True, exist_ok=True)
    return path


class SemanticIndex:
    def __init__(self) -> None:
        self.enabled = False
        self._model = None
        self._cache: dict[str, np.ndarray] = {}

    def load(self) -> bool:
        try:
            import warnings

            from fastembed import TextEmbedding

            warnings.filterwarnings(
                "ignore",
                message="The model intfloat/multilingual-e5-large now uses mean pooling",
            )
            self._model = TextEmbedding(MODEL_NAME, cache_dir=str(model_dir()), local_files_only=True)
            self.enabled = True
        except Exception:
            self.enabled = False
            self._model = None
        return self.enabled

    def score(self, left: str | None, right: str | None) -> float | None:
        if not self.enabled or not (left or "").strip() or not (right or "").strip():
            return None
        left_vector = self._vector(left or "")
        right_vector = self._vector(right or "")
        denom = float(np.linalg.norm(left_vector) * np.linalg.norm(right_vector))
        if denom == 0:
            return 0.0
        cosine = float(np.dot(left_vector, right_vector) / denom)
        return round(max(0.0, min(1.0, cosine)) * 100, 2)

    def _vector(self, text: str) -> np.ndarray:
        cached = self._cache.get(text)
        if cached is not None:
            return cached
        # query_embed сам добавляет префикс «query: ».
        vector = np.asarray(next(self._model.query_embed([text])), dtype=np.float32)
        self._cache[text] = vector
        return vector


def choose_thresholds(scored: list[tuple[float, str]]) -> tuple[float, float]:
    """Возвращает (низ, верх) по калибровочным парам.

    Совпадающие пары не должны оказаться ниже низа, разные не должны
    оказаться выше верха. Пересечение уходит в серую полосу, а не в новый порог.
    """
    positives = [score for score, label in scored if label == "same"]
    negatives = [score for score, label in scored if label == "different"]
    if not positives or not negatives:
        return SEM_LOW, SEM_HIGH
    if max(negatives) < min(positives):
        low = max(negatives) - THRESHOLD_MARGIN
        high = min(positives) + THRESHOLD_MARGIN
    else:
        low = min(positives) - THRESHOLD_MARGIN
        high = max(negatives) + THRESHOLD_MARGIN
    return round(low, 2), round(high, 2)


def resolve_pair(
    lexical: float,
    semantic: float | None,
    *,
    lexical_high: float,
    lexical_low: float,
) -> str:
    """match, nomatch или gray.

    Без эмбеддинга серой полосы нет: решает порог слов.
    Модель нужна только когда оба числа уже в средней полосе.
    """
    if semantic is None:
        return "match" if lexical >= lexical_high else "nomatch"
    if lexical >= lexical_high or semantic >= SEM_HIGH:
        return "match"
    if lexical <= lexical_low and semantic <= SEM_LOW:
        return "nomatch"
    if lexical_low < lexical < lexical_high and SEM_LOW < semantic < SEM_HIGH:
        return "gray"
    return "nomatch"
