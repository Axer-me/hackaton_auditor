from app.auditor import gray_zone
from app.auditor.semantic import SemanticIndex


def test_model_load_is_local_only(monkeypatch, tmp_path):
    import fastembed
    received = {}
    def factory(*args, **kwargs):
        received.update(kwargs)
        return object()
    monkeypatch.setattr(fastembed, "TextEmbedding", factory)
    monkeypatch.setenv("AUDITOR_MODEL_DIR", str(tmp_path))
    assert SemanticIndex().load()
    assert received["local_files_only"] is True


def test_busy_llm_is_not_entered_again(monkeypatch):
    def forbidden(*args):
        raise AssertionError("Concurrent inference")
    monkeypatch.setattr(gray_zone, "_llama_judge_locked", forbidden)
    gray_zone._INFERENCE_LOCK.acquire()
    try:
        assert gray_zone.llama_judge("first", "second") is None
    finally:
        gray_zone._INFERENCE_LOCK.release()


def test_proof_matching_requires_unique_exact_name():
    from app.auditor.audit import _find_evidence
    from app.auditor.extract import EvidenceDoc
    a = EvidenceDoc("receipt-10.pdf", 100, None, "", {})
    b = EvidenceDoc("receipt-1.pdf", 100, None, "", {})
    c = EvidenceDoc("receipt-1.png", 100, None, "", {})
    assert _find_evidence("receipt-1", [a]) is None
    assert _find_evidence("receipt-1", [a, b]) is b
    assert _find_evidence("receipt-1", [b, c]) is None
    assert _find_evidence("evidence/receipt-1.pdf", [a, b]) is b
