import asyncio
import io
import threading
from contextlib import ExitStack

import pytest
from fastapi import HTTPException, UploadFile
from fastapi.testclient import TestClient

from app import main
from app.auditor.gray_zone import GrayZone
from app.auditor.pipeline import run_audit
from app.auditor.semantic import SemanticIndex


@pytest.fixture
def upload_env(monkeypatch, tmp_path):
    original = main.tempfile.mkdtemp
    folders = []

    def make_folder(**kwargs):
        folder = main.Path(original(dir=tmp_path, **kwargs))
        folders.append(folder)
        return str(folder)

    monkeypatch.setattr(main.tempfile, "mkdtemp", make_folder)
    monkeypatch.setattr(main, "run_audit", lambda paths: {})
    return folders


def test_upload_demo_preserves_names_and_evidence(monkeypatch, upload_env):
    files = main._demo_files()
    assert files
    captured = []

    def audit(paths):
        captured.extend(paths)
        assert [p.name for p in paths] == [p.name for p in files]
        assert len({p.parent for p in paths}) == len(files)
        assert [p.read_bytes() for p in paths] == [p.read_bytes() for p in files]
        return run_audit(paths, semantic=SemanticIndex(), gray=GrayZone())

    monkeypatch.setattr(main, "run_audit", audit)
    with ExitStack() as stack, TestClient(main.app) as client:
        response = client.post("/api/audit", files=[
            ("files", (p.name, stack.enter_context(p.open("rb")))) for p in files
        ])
    assert response.status_code == 200
    report = response.json()
    assert report["demo"] is False
    assert {d["name"] for d in report["documents"]} == {p.name for p in files}
    assert any(e["evidence_document"] == "receipt_hotel.pdf" for e in report["expenses"])
    assert captured and all(not p.exists() for p in upload_env)


@pytest.mark.parametrize("names", [
    ["receipt.pdf", "receipt.pdf"], ["Receipt.pdf", "receipt.pdf"],
    ["one/receipt.pdf", "two/receipt.pdf"],
])
def test_duplicate_names_rejected(names, upload_env):
    with TestClient(main.app) as client:
        response = client.post("/api/audit", files=[("files", (name, b"pdf")) for name in names])
    assert response.status_code == 400
    assert "Повтор имени" in response.json()["detail"]
    assert all(not p.exists() for p in upload_env)


@pytest.mark.parametrize("name", ["../.hidden", "bad:stream.pdf", "NUL.pdf", "bad.pdf."])
def test_invalid_names_rejected(name, upload_env):
    with TestClient(main.app) as client:
        response = client.post("/api/audit", files={"files": (name, b"x")})
    assert response.status_code == 400
    assert all(not p.exists() for p in upload_env)


@pytest.mark.parametrize("file_limit,total_limit,payloads,status", [
    (4, 8, [b"1234", b"1234"], 200),
    (4, 8, [b"12345"], 413),
    (4, 7, [b"1234", b"1234"], 413),
])
def test_size_boundaries(monkeypatch, upload_env, file_limit, total_limit, payloads, status):
    monkeypatch.setattr(main, "MAX_FILE_BYTES", file_limit)
    monkeypatch.setattr(main, "MAX_TOTAL_BYTES", total_limit)
    monkeypatch.setattr(main, "UPLOAD_CHUNK_BYTES", 2)
    with TestClient(main.app) as client:
        response = client.post("/api/audit", files=[
            ("files", (f"{index}.pdf", data)) for index, data in enumerate(payloads)
        ])
    assert response.status_code == status
    assert upload_env and all(not p.exists() for p in upload_env)


def test_copy_is_bounded_and_audit_runs_off_event_loop(monkeypatch, upload_env):
    event_thread = threading.get_ident()
    reads = []

    class BoundedFile(io.BytesIO):
        def read(self, size=-1):
            assert 0 < size <= main.UPLOAD_CHUNK_BYTES
            assert threading.get_ident() != event_thread
            reads.append(size)
            return super().read(size)

    def audit(paths):
        assert threading.get_ident() != event_thread
        assert paths[0].name == "receipt.pdf"
        assert paths[0].read_bytes() == b"1234567"
        return {}

    monkeypatch.setattr(main, "UPLOAD_CHUNK_BYTES", 3)
    monkeypatch.setattr(main, "run_audit", audit)
    stream = BoundedFile(b"1234567")
    upload = UploadFile(file=stream, filename=r"C:\customer\receipt.pdf")
    asyncio.run(main.audit_upload([upload]))
    assert len(reads) == 4
    assert stream.closed
    assert all(not p.exists() for p in upload_env)


@pytest.mark.parametrize("failure", ["audit", "copy"])
def test_failure_cleans_files_and_closes_uploads(monkeypatch, upload_env, failure):
    def fail(*args):
        raise RuntimeError("test failure")

    monkeypatch.setattr(main, "run_audit" if failure == "audit" else "_save_upload", fail)
    uploads = [UploadFile(file=io.BytesIO(b"x"), filename=f"{i}.pdf") for i in range(2)]
    with pytest.raises(RuntimeError, match="test failure"):
        asyncio.run(main.audit_upload(uploads))
    assert all(u.file.closed for u in uploads)
    assert upload_env and all(not p.exists() for p in upload_env)


def test_count_limit_and_limits_endpoint(monkeypatch, upload_env):
    monkeypatch.setattr(main, "MAX_FILES", 1)
    with TestClient(main.app) as client:
        limits = client.get("/api/upload/limits").json()
        assert limits == {"max_files": 1, "max_file_bytes": main.MAX_FILE_BYTES,
                          "max_total_bytes": main.MAX_TOTAL_BYTES}
        response = client.post("/api/audit", files=[
            ("files", ("a.pdf", b"x")), ("files", ("b.pdf", b"x")),
        ])
    assert response.status_code == 400
    assert all(not p.exists() for p in upload_env)


def test_empty_batch(upload_env):
    with pytest.raises(HTTPException) as error:
        asyncio.run(main.audit_upload([]))
    assert error.value.status_code == 400


def test_config_requires_positive_integer(monkeypatch):
    monkeypatch.setenv("AUDITOR_MAX_TEST", "17")
    assert main._positive_env("AUDITOR_MAX_TEST", 1) == 17
    for value in ("0", "-1", "invalid"):
        monkeypatch.setenv("AUDITOR_MAX_TEST", value)
        with pytest.raises(ValueError):
            main._positive_env("AUDITOR_MAX_TEST", 1)


def test_pdf_above_old_limit_is_accepted(upload_env):
    with TestClient(main.app) as client:
        response = client.post("/api/audit", files={"files": ("large.pdf", b"x" * (16 * 1024 * 1024))})
    assert response.status_code == 200
    assert all(not p.exists() for p in upload_env)


def test_demo_and_upload_share_audit_lock(monkeypatch, upload_env):
    calls = []

    def audit(paths):
        acquired = main.AUDIT_LOCK.acquire(blocking=False)
        if acquired:
            main.AUDIT_LOCK.release()
        assert not acquired, "Both entry points must hold the shared model lock"
        calls.append(paths)
        return {}

    monkeypatch.setattr(main, "run_audit", audit)
    with TestClient(main.app) as client:
        assert client.get("/api/audit/demo").status_code == 200
        assert client.post("/api/audit", files={"files": ("a.pdf", b"x")}).status_code == 200
    assert len(calls) == 2


def test_event_loop_remains_available_during_audit(monkeypatch, upload_env):
    started = threading.Event()
    release = threading.Event()

    def audit(paths):
        started.set()
        assert release.wait(timeout=5)
        return {}

    monkeypatch.setattr(main, "run_audit", audit)

    async def exercise():
        upload = UploadFile(file=io.BytesIO(b"x"), filename="a.pdf")
        task = asyncio.create_task(main.audit_upload([upload]))
        try:
            assert await asyncio.to_thread(started.wait, 2)
            assert not task.done()
        finally:
            release.set()
            await task

    asyncio.run(exercise())
    assert all(not p.exists() for p in upload_env)




def test_declared_body_limit_rejects_before_parsing(monkeypatch, upload_env):
    monkeypatch.setattr(main, "MAX_REQUEST_BYTES", 8)
    with TestClient(main.app) as client:
        response = client.post("/api/audit", content=b"x" * 9,
                               headers={"content-type": "multipart/form-data; boundary=test"})
    assert response.status_code == 413
    assert upload_env == []


def test_chunked_body_limit_closes_partial_spool(monkeypatch, upload_env):
    import starlette.formparsers as parser
    original = parser.SpooledTemporaryFile
    spools = []

    def spool(*args, **kwargs):
        file = original(*args, **kwargs)
        spools.append(file)
        return file

    monkeypatch.setattr(parser, "SpooledTemporaryFile", spool)
    prefix = b'--test\r\nContent-Disposition: form-data; name="files"; filename="a.pdf"\r\nContent-Type: application/pdf\r\n\r\nx'
    monkeypatch.setattr(main, "MAX_REQUEST_BYTES", len(prefix) + 2)
    messages = iter([
        {"type": "http.request", "body": prefix, "more_body": True},
        {"type": "http.request", "body": b"xxxx", "more_body": True},
    ])
    responses = []

    async def receive():
        return next(messages)

    async def send(message):
        responses.append(message)

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
             "method": "POST", "scheme": "http", "path": "/api/audit", "raw_path": b"/api/audit",
             "query_string": b"", "root_path": "",
             "headers": [(b"content-type", b"multipart/form-data; boundary=test")],
             "client": ("test", 123), "server": ("test", 80)}
    asyncio.run(main.app(scope, receive, send))
    assert responses[0]["status"] == 413
    assert spools and all(file.closed for file in spools)
    assert upload_env == []
