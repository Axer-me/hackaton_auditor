"""Последний рубеж: локальная языковая модель только для серой полосы.

Ответ принимается, если обе цитаты длинные и дословно есть в фрагментах.
Такой ответ не бывает критичным. Нет модели, кончился потолок или цитаты
не сошлись — пара остаётся заметкой человеку.
"""

from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path

from app.auditor.semantic import model_dir
from app.auditor.textutil import STOPWORDS, norm

QUOTE_MIN_COMPACT = 20
CALL_LIMIT = 12
CALL_TIMEOUT_SECONDS = 25


@dataclass
class Verdict:
    same: bool
    quote_left: str
    quote_right: str


class GrayZone:
    def __init__(self, judge=None, limit: int = CALL_LIMIT, timeout: float = CALL_TIMEOUT_SECONDS) -> None:
        self.judge = judge
        self.limit = limit
        self.timeout = timeout
        self.seen = 0
        self.used = 0
        self._cache: dict[tuple[str, str], Verdict | None] = {}

    @property
    def enabled(self) -> bool:
        return self.judge is not None

    @property
    def label(self) -> str:
        return f"модель посмотрела {self.used} из {self.seen}"

    def ask(self, left: str, right: str) -> Verdict | None:
        key = (left or "", right or "")
        self.seen += 1
        if key in self._cache:
            return self._cache[key]
        if self.judge is None or self.used >= self.limit or not key[0].strip() or not key[1].strip():
            self._cache[key] = None
            return None
        self.used += 1
        raw = _run_with_timeout(lambda: self.judge(key[0], key[1]), self.timeout)
        verdict = accept_verdict(raw, key[0], key[1])
        self._cache[key] = verdict
        return verdict


def accept_verdict(raw, left: str, right: str) -> Verdict | None:
    if not isinstance(raw, dict):
        return None
    same = raw.get("same")
    if not isinstance(same, bool):
        return None
    quote_left = str(raw.get("quote_left") or "")
    quote_right = str(raw.get("quote_right") or "")
    if not _quote_ok(quote_left, left) or not _quote_ok(quote_right, right):
        return None
    return Verdict(same=same, quote_left=quote_left.strip(), quote_right=quote_right.strip())


def _quote_ok(quote: str, source: str) -> bool:
    compact = re.sub(r"\s+", "", quote or "")
    if len(compact) < QUOTE_MIN_COMPACT:
        return False
    tokens = [token for token in norm(quote).split() if token]
    if not tokens or all(token in STOPWORDS for token in tokens):
        return False
    folded_quote = re.sub(r"\s+", " ", quote).strip().casefold()
    folded_source = re.sub(r"\s+", " ", source or "").strip().casefold()
    return bool(folded_quote) and folded_quote in folded_source


def _run_with_timeout(func, timeout: float):
    box: dict = {}

    def run() -> None:
        try:
            box["value"] = func()
        except Exception as exc:  # noqa: BLE001 — сбой модели не останавливает проверку
            box["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        return None
    return box.get("value")


_INFERENCE_LOCK = threading.Lock()


def llama_judge(left: str, right: str):
    # A timeout cannot stop native inference. Never enter the same model again
    # while that call is still running, including from another audit request.
    if not _INFERENCE_LOCK.acquire(blocking=False):
        return None
    try:
        return _llama_judge_locked(left, right)
    finally:
        _INFERENCE_LOCK.release()


def _llama_judge_locked(left: str, right: str):
    model = _llama()
    if model is None:
        return None
    prompt = (
        "Сравни два фрагмента отчётных документов. Ответь только JSON без пояснений:\n"
        '{"same": true, "quote_left": "дословная цитата из первого", "quote_right": "дословная цитата из второго"}\n'
        "same равно true, только если фрагменты про одно и то же требование или одну и ту же работу.\n"
        "Цитаты должны быть дословными кусками переданного текста, не короче 20 символов.\n\n"
        f"Фрагмент 1:\n{left}\n\nФрагмент 2:\n{right}"
    )
    result = model.create_chat_completion(
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
        max_tokens=300,
    )
    content = result["choices"][0]["message"]["content"]
    return _parse_json(content)


_LLAMA = None
_LLAMA_TRIED = False


def _llama():
    global _LLAMA, _LLAMA_TRIED
    if _LLAMA_TRIED:
        return _LLAMA
    _LLAMA_TRIED = True
    path = discover_gguf()
    if path is None:
        return None
    try:
        from llama_cpp import Llama
    except ImportError:
        return None
    try:
        _LLAMA = Llama(model_path=str(path), n_ctx=2048, n_gpu_layers=-1, verbose=False)
    except Exception:
        _LLAMA = None
    return _LLAMA


def discover_gguf() -> Path | None:
    configured = os.environ.get("AUDITOR_LLM_PATH")
    if configured and Path(configured).is_file():
        return Path(configured)
    files = sorted(model_dir().glob("*.gguf"))
    return files[0] if files else None


def gray_zone_from_env() -> GrayZone:
    if discover_gguf() is None:
        return GrayZone(judge=None)
    try:
        import llama_cpp  # noqa: F401
    except ImportError:
        return GrayZone(judge=None)
    return GrayZone(judge=llama_judge)


def _parse_json(content: str):
    match = re.search(r"\{.*\}", content or "", re.DOTALL)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
