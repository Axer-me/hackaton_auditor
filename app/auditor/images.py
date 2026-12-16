from __future__ import annotations

from pathlib import Path

from PIL import Image

IMAGE_DUP_THRESHOLD = 15


def dhash(path: Path, hash_size: int = 8) -> int:
    image = Image.open(path).convert("L")
    image = image.resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    pixels = list(image.getdata())
    bits = 0
    for row in range(hash_size):
        offset = row * (hash_size + 1)
        for col in range(hash_size):
            bits = (bits << 1) | (1 if pixels[offset + col] > pixels[offset + col + 1] else 0)
    return bits


def hamming(left: int, right: int) -> int:
    return (left ^ right).bit_count()


def read_image_text(path: Path) -> str:
    """Локальный OCR, если установлен Tesseract. Без него проверка изображений
    ограничивается поиском почти одинаковых файлов."""
    try:
        import pytesseract
    except ImportError:
        return ""
    for candidate in (
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
        Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
    ):
        if candidate.exists():
            pytesseract.pytesseract.tesseract_cmd = str(candidate)
            break
    try:
        return pytesseract.image_to_string(Image.open(path), lang="rus+eng") or ""
    except Exception:
        return ""
