from __future__ import annotations

import re
from datetime import datetime

from rapidfuzz import fuzz

STOPWORDS = {
    "должна",
    "должен",
    "должно",
    "должны",
    "содержать",
    "содержит",
    "между",
    "также",
    "быть",
    "формате",
    "который",
    "которая",
    "которые",
    "этот",
    "эта",
    "это",
}

# Ниже этого порога одинаковый код задачи с разными названиями
# считается расхождением формулировок, а не обычным перефразом.
NAME_DIVERGENCE = 82
# На этом пороге и выше названия считаются одной работой.
NAME_LINK = 74
REQUIREMENT_COVERED = 72

_LOOKALIKES = str.maketrans(
    {
        "А": "A",
        "В": "B",
        "Е": "E",
        "К": "K",
        "М": "M",
        "Н": "H",
        "О": "O",
        "Р": "P",
        "С": "C",
        "Т": "T",
        "Х": "X",
        "а": "a",
        "е": "e",
        "о": "o",
        "р": "p",
        "с": "c",
        "т": "t",
        "х": "x",
        "у": "y",
    }
)


def norm(value: str | None) -> str:
    text = (value or "").lower().replace("ё", "е")
    text = text.replace("\xa0", " ")
    text = re.sub(r"[^0-9a-zа-я]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def norm_item_id(value: str | None) -> str | None:
    raw = (value or "").strip()
    if not raw:
        return None
    raw = raw.upper().replace("Ё", "Е").translate(_LOOKALIKES)
    raw = raw.replace("–", "-").replace("—", "-")
    raw = re.sub(r"\s+", "", raw)
    raw = raw.strip(".,;:()[]")
    return raw or None


def parse_number(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().lower().replace("\xa0", " ")
    if not text or text in {"-", "—", "н/д", "нет", "пусто"}:
        return None
    compact = text.replace(" ", "")
    multiplier = 1.0
    if "тыс" in compact:
        multiplier = 1000.0
        compact = compact.replace("тыс.", "").replace("тысяч", "").replace("тыс", "")
    for token in ("руб.", "рублей", "рубля", "руб", "₽"):
        compact = compact.replace(token, "")
    compact = compact.replace(",", ".")
    match = re.search(r"-?\d+(?:\.\d+)?", compact)
    if not match:
        return None
    return float(match.group(0)) * multiplier


def cell_to_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    return str(value).strip()


def similarity(left: str | None, right: str | None) -> float:
    a = norm(left)
    b = norm(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 100.0
    return float(fuzz.token_set_ratio(a, b))


def content_tokens(text: str) -> list[str]:
    tokens = []
    for token in norm(text).split():
        if len(token) < 4 or token in STOPWORDS:
            continue
        tokens.append(token)
    return tokens


def stem(token: str) -> str:
    return token if len(token) <= 5 else token[:5]


def token_recall(needle: str, haystack: str) -> float:
    tokens = content_tokens(needle)
    if not tokens:
        return 0.0
    hay = norm(haystack)
    hits = sum(1 for token in tokens if stem(token) in hay)
    return hits / len(tokens)


def coverage_score(requirement: str, fragment: str) -> float:
    base = similarity(requirement, fragment)
    recall = token_recall(requirement, fragment) * 100
    return base * 0.45 + recall * 0.55


def parse_date(value: str | None) -> str | None:
    match = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", value or "")
    if not match:
        return None
    day, month, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    return f"{year:04d}-{month:02d}-{day:02d}"


def display_date(iso: str) -> str:
    year, month, day = iso.split("-")
    return f"{day}.{month}.{year}"


def money(value: float | None) -> str:
    if value is None:
        return "—"
    rounded = round(value)
    return f"{rounded:,.0f}".replace(",", " ") + " ₽"


def is_total_name(name: str) -> bool:
    text = norm(name)
    if not text:
        return False
    return bool(
        re.search(r"(^| )итого($| )|(^| )всего($| )", text)
        or text.startswith("итоговая")
        or text.startswith("общая стоимость")
    )


def clip(text: str, limit: int = 420) -> str:
    clean = re.sub(r"\s+", " ", text or "").strip()
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1].rstrip() + "…"
