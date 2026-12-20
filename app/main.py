from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import unicodedata
from pathlib import Path, PureWindowsPath

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.formparsers import MultiPartException

from app.auditor.pipeline import run_audit

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "samples" / "demo"
KEY_PATH = ROOT / "samples" / "known_issues.json"
STATIC = ROOT / "app" / "static"


def _positive_env(name: str, default: int) -> int:
    value = int(os.environ.get(name, default))
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


# Byte limits apply to file payloads, excluding multipart framing.
MAX_FILE_BYTES = _positive_env("AUDITOR_MAX_FILE_BYTES", 100 * 1024 * 1024)
MAX_TOTAL_BYTES = _positive_env("AUDITOR_MAX_TOTAL_BYTES", 300 * 1024 * 1024)
MAX_FILES = _positive_env("AUDITOR_MAX_FILES", 30)
# Allow 1 MiB for multipart headers and boundaries beyond the payload budget.
MAX_REQUEST_BYTES = _positive_env("AUDITOR_MAX_REQUEST_BYTES", MAX_TOTAL_BYTES + 1024 * 1024)
UPLOAD_CHUNK_BYTES = 1024 * 1024
AUDIT_LOCK = threading.Lock()


class UploadBodyLimit:
    """Bound the incoming stream before the multipart parser can spool it."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"].rstrip("/") != "/api/audit":
            return await self.app(scope, receive, send)
        detail = f"Лимит HTTP-загрузки {MAX_REQUEST_BYTES} байт (включая служебные данные)."
        for key, value in scope.get("headers", []):
            if key.lower() == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = 0
                if declared > MAX_REQUEST_BYTES:
                    return await JSONResponse({"detail": detail}, status_code=413)(scope, receive, send)
        received = 0
        exceeded = False

        async def limited_receive():
            nonlocal received, exceeded
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > MAX_REQUEST_BYTES:
                    exceeded = True
                    # Starlette closes partial spool files on MultiPartException.
                    # Its form handler translates this to 400; restore 413 below.
                    raise MultiPartException(detail)
            return message

        async def limited_send(message):
            if exceeded and message["type"] == "http.response.start":
                message = {**message, "status": 413}
            await send(message)

        await self.app(scope, limited_receive, limited_send)

app = FastAPI(title="Аудитор отчётности", docs_url=None, redoc_url=None)
app.add_middleware(UploadBodyLimit)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "offline": True}


@app.get("/api/audit/demo")
def audit_demo() -> dict:
    files = _demo_files()
    if not files:
        raise HTTPException(status_code=404, detail="Демонстрационный комплект не найден.")
    report = _run_audit_serialized(files)
    report["title"] = "Демонстрационный комплект"
    report["demo"] = True
    return report


@app.get("/api/demo/key")
def demo_key() -> dict:
    if not KEY_PATH.exists():
        raise HTTPException(status_code=404, detail="Эталонная разметка не найдена.")
    return json.loads(KEY_PATH.read_text(encoding="utf-8"))


@app.get("/api/demo/file/{name}")
def demo_file(name: str) -> FileResponse:
    if name != Path(name).name or name.startswith("."):
        raise HTTPException(status_code=400, detail="Некорректное имя файла.")
    matches = [path for path in _demo_files() if path.name == name]
    if len(matches) != 1:
        raise HTTPException(status_code=404, detail="Файл не найден.")
    return FileResponse(matches[0], filename=name)


@app.get("/api/upload/limits")
def upload_limits() -> dict:
    return {
        "max_files": MAX_FILES,
        "max_file_bytes": MAX_FILE_BYTES,
        "max_total_bytes": MAX_TOTAL_BYTES,
    }


def _upload_name(upload: UploadFile) -> str:
    # Browsers may supply either Windows or POSIX path separators.
    name = (upload.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    if (
        not name or name.startswith(".") or name.endswith((".", " "))
        or any(ord(char) < 32 or char in '<>:"|?*' for char in name)
        or PureWindowsPath(name).is_reserved()
    ):
        raise HTTPException(status_code=400, detail="Некорректное имя файла.")
    return name


def _save_upload(upload: UploadFile, target: Path, remaining: int) -> int:
    # Copy in a worker so both spool reads and destination writes stay off the event loop.
    size = 0
    target.parent.mkdir()
    with target.open("xb") as output:
        while chunk := upload.file.read(UPLOAD_CHUNK_BYTES):
            size += len(chunk)
            if size > MAX_FILE_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"{target.name}: лимит файла {MAX_FILE_BYTES} байт.",
                )
            if size > remaining:
                raise HTTPException(
                    status_code=413,
                    detail=f"Лимит комплекта {MAX_TOTAL_BYTES} байт.",
                )
            output.write(chunk)
    return size


@app.post("/api/audit")
async def audit_upload(files: list[UploadFile] = File(...)) -> dict:
    folder = None
    try:
        if not files:
            raise HTTPException(status_code=400, detail="Добавьте хотя бы один файл.")
        if len(files) > MAX_FILES:
            raise HTTPException(status_code=400, detail=f"Не больше {MAX_FILES} файлов за раз.")
        names = [_upload_name(upload) for upload in files]
        seen = set()
        for name in names:
            key = unicodedata.normalize("NFC", name).casefold()
            if key in seen:
                raise HTTPException(status_code=400, detail=f"Повтор имени файла: {name}.")
            seen.add(key)
        folder = Path(tempfile.mkdtemp(prefix="audit-"))
        saved: list[Path] = []
        total = 0
        for index, (upload, name) in enumerate(zip(files, names), start=1):
            target = folder / str(index) / name
            total += await run_in_threadpool(_save_upload, upload, target, MAX_TOTAL_BYTES - total)
            saved.append(target)
        report = await run_in_threadpool(_run_audit_serialized, saved)
        report["title"] = "Загруженный комплект"
        report["demo"] = False
        return report
    finally:
        try:
            if folder is not None:
                await run_in_threadpool(shutil.rmtree, folder)
        finally:
            for upload in files:
                await upload.close()


def _run_audit_serialized(files: list[Path]) -> dict:
    # Local model instances may be shared and are not safe for concurrent inference.
    with AUDIT_LOCK:
        return run_audit(files)


def _demo_files() -> list[Path]:
    if not DEMO.exists():
        return []
    return sorted(path for path in DEMO.rglob("*") if path.is_file())
