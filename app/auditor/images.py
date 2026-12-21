from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

IMAGE_DUP_THRESHOLD = 15
OCR_PAGE_TIMEOUT = 30.0


@dataclass
class OCRResult:
    text: str = ""
    method: str = "none"
    error: str | None = None


def dhash(path: Path, hash_size: int = 8) -> int:
    with Image.open(path) as source, source.convert("L") as gray:
        with gray.resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS) as image:
            pixels = list(image.getdata())
    bits = 0
    for row in range(hash_size):
        offset = row * (hash_size + 1)
        for col in range(hash_size):
            bits = (bits << 1) | int(pixels[offset + col] > pixels[offset + col + 1])
    return bits


def hamming(left: int, right: int) -> int:
    return (left ^ right).bit_count()


def _tesseract_executable() -> str | None:
    found = shutil.which("tesseract")
    if found:
        return found
    return next((str(p) for p in (
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
        Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
    ) if p.exists()), None)


def _tessdata_dir(executable: str) -> Path | None:
    candidates = []
    env = os.environ.get("TESSDATA_PREFIX")
    if env:
        candidates.append(Path(env))
    candidates.append(Path(executable).parent / "tessdata")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / "auditor-tessdata")
    for folder in candidates:
        if (folder / "rus.traineddata").exists() and (folder / "eng.traineddata").exists():
            return folder
    return None


def read_image_ocr(path: Path, timeout: float = OCR_PAGE_TIMEOUT) -> OCRResult:
    """Local OCR with one shared time budget; never include source text in errors."""
    deadline = time.monotonic() + timeout
    if timeout <= 0:
        return OCRResult(error="OCR: исчерпан лимит времени")
    executable = _tesseract_executable()
    errors = []
    if executable:
        try:
            command = [executable, str(path.resolve()), "stdout", "-l", "rus+eng", "--psm", "6"]
            tessdata = _tessdata_dir(executable)
            if tessdata:
                command.extend(["--tessdata-dir", str(tessdata)])
            result = subprocess.run(
                command,
                capture_output=True, timeout=max(.01, (deadline-time.monotonic()) / (2 if os.name == "nt" else 1)),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode == 0:
                text = result.stdout.decode("utf-8-sig").strip()
                if text:
                    return OCRResult(text, "tesseract")
            errors.append("Tesseract: текст не получен")
        except subprocess.TimeoutExpired:
            errors.append("Tesseract: превышен лимит времени")
        except (OSError, UnicodeError):
            errors.append("Tesseract: ошибка запуска")
    else:
        errors.append("Tesseract недоступен")
    remaining = deadline - time.monotonic()
    if os.name == "nt" and remaining > 0:
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-File", str(Path(__file__).with_name("windows_ocr.ps1")), str(path.resolve())],
                capture_output=True, timeout=remaining,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode == 0:
                payload = json.loads(result.stdout.decode("utf-8-sig"))
                text = payload["text"].strip()
                return OCRResult(text, "windows-ocr", None if text else "OCR: текст не обнаружен")
            errors.append("Windows OCR недоступен или завершился ошибкой")
        except subprocess.TimeoutExpired:
            errors.append("Windows OCR: превышен лимит времени")
        except (OSError, ValueError, KeyError):
            errors.append("Windows OCR: ошибка запуска или ответа")
    return OCRResult(error="; ".join(errors))


def read_image_text(path: Path) -> str:
    """Compatibility API for existing image callers."""
    return read_image_ocr(path).text
