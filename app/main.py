from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.auditor.pipeline import run_audit

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "samples" / "demo"
KEY_PATH = ROOT / "samples" / "known_issues.json"
STATIC = ROOT / "app" / "static"
MAX_FILE_BYTES = 15 * 1024 * 1024
MAX_FILES = 30

app = FastAPI(title="Аудитор отчётности", docs_url=None, redoc_url=None)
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
    report = run_audit(files)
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


@app.post("/api/audit")
async def audit_upload(files: list[UploadFile] = File(...)) -> dict:
    if not files:
        raise HTTPException(status_code=400, detail="Добавьте хотя бы один файл.")
    if len(files) > MAX_FILES:
        raise HTTPException(status_code=400, detail=f"Не больше {MAX_FILES} файлов за раз.")
    folder = Path(tempfile.mkdtemp(prefix="audit-"))
    saved: list[Path] = []
    try:
        for index, upload in enumerate(files, start=1):
            name = Path(upload.filename or f"file-{index}").name
            if not name or name.startswith("."):
                continue
            target = folder / f"{index:02d}-{name}"
            content = await upload.read()
            if len(content) > MAX_FILE_BYTES:
                raise HTTPException(status_code=413, detail=f"{name} больше 15 МБ.")
            target.write_bytes(content)
            saved.append(target)
        if not saved:
            raise HTTPException(status_code=400, detail="Не удалось сохранить файлы.")
        report = run_audit(saved)
        report["title"] = "Загруженный комплект"
        report["demo"] = False
        return report
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _demo_files() -> list[Path]:
    if not DEMO.exists():
        return []
    return sorted(path for path in DEMO.rglob("*") if path.is_file())
