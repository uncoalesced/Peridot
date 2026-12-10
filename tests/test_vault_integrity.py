"""A18: vault / cache / ledger integrity. The embedder is faked; no models load."""
import importlib
import json
import sqlite3
import sys
import types
from pathlib import Path

import numpy as np
import pytest


def _vec(text: str) -> np.ndarray:
    v = np.zeros(384, dtype=np.float32)
    for i, word in enumerate(("alpha", "beta", "gamma")):
        if word in text.lower():
            v[i] = 1.0
    if not v.any():
        v[10] = 1.0
    return v


class FakeEmbedder:
    max_seq_length = 256

    def embed_documents(self, texts):
        return np.stack([_vec(t) for t in texts]).astype(np.float32)

    def embed_query(self, text):
        return _vec(text).reshape(1, -1)


@pytest.fixture
def vm(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "core_system.memory.embedder", types.SimpleNamespace(embedder=FakeEmbedder()))
    from core_system.memory import turbovec_index
    monkeypatch.setattr(turbovec_index, "TURBOVEC_NATIVE", False)
    module = importlib.reload(importlib.import_module("core_system.memory.vault"))
    monkeypatch.setattr(module, "STORAGE_PATH", tmp_path / "storage")
    monkeypatch.setattr(module, "INPUT_PATH", tmp_path / "input")
    monkeypatch.setattr(module, "PROCESSED_PATH", tmp_path / "processed")
    (tmp_path / "input").mkdir()
    return module


def _fake_pdf(monkeypatch, vm, text):
    class Page:
        def extract_text(self, *a, **k):
            return text

    monkeypatch.setitem(sys.modules, "pypdf", types.SimpleNamespace(PdfReader=lambda p: types.SimpleNamespace(pages=[Page()])))


def _pdf(tmp_path, name="a.pdf"):
    p = tmp_path / "input" / name
    p.write_bytes(b"%PDF-fake")
    return p


def test_reingest_same_name_leaves_one_copy(vm, tmp_path, monkeypatch):
    _fake_pdf(monkeypatch, vm, "alpha " * 40)
    vault = vm.PersistentVault()
    assert vault.ingest_file(_pdf(tmp_path)) == 1
    assert vault.ingest_file(_pdf(tmp_path)) == 1  # same name again (collision in processed/)
    assert len(vault.index.list_ids()) == 1
    assert len(vault.metadata) == 1
    assert len(list((tmp_path / "processed").iterdir())) == 2  # timestamp suffix, nothing overwritten


def test_zero_chunk_pdf_is_parked(vm, tmp_path, monkeypatch):
    _fake_pdf(monkeypatch, vm, "   ")
    vault = vm.PersistentVault()
    pdf = _pdf(tmp_path, "scan.pdf")
    assert vault.ingest_file(pdf) == 0
    assert not pdf.exists() and (tmp_path / "processed" / "no_text" / "scan.pdf").exists()


def test_save_failure_removes_added_ids(vm, tmp_path, monkeypatch):
    _fake_pdf(monkeypatch, vm, "alpha " * 40)
    vault = vm.PersistentVault()
    monkeypatch.setattr(vault, "save_vault", lambda: (_ for _ in ()).throw(OSError("disk full")))
    pdf = _pdf(tmp_path)
    assert vault.ingest_file(pdf) == 0
    assert vault.index.list_ids() == [] and vault.metadata == {}
    assert pdf.exists()  # not moved when unsaved


def test_crash_between_index_and_metadata_recovers(vm, tmp_path):
    vault = vm.PersistentVault()
    vault.add_documents(["alpha one"], source="a.pdf")
    vault.save_vault()
    # Simulated crash: index saved with a second doc, metadata write never happened.
    vault.add_documents(["beta two"], source="b.pdf")
    vault.index.save(str(vault.index_dir))

    reloaded = vm.PersistentVault()
    assert set(reloaded.index.list_ids()) == set(reloaded.metadata) == {"[SOURCE DOC: a.pdf]_chunk_0"}
    assert reloaded.search(_vec("alpha"), top_k=1) == ["[SOURCE DOC: a.pdf]\nalpha one"]
    assert list(reloaded.vault_path.glob("turbovec_index.corrupt-*"))  # old index kept aside


def test_corrupt_index_rebuilt_from_metadata(vm):
    vault = vm.PersistentVault()
    vault.add_documents(["alpha one", "beta two"], source="a.pdf")
    vault.save_vault()
    (vault.index_dir / "metadata.json").write_text("{not json")
    reloaded = vm.PersistentVault()
    assert len(reloaded.index.list_ids()) == 2
    assert reloaded.search(_vec("beta"), top_k=1) == ["[SOURCE DOC: a.pdf]\nbeta two"]


def test_irrelevant_query_returns_nothing_and_each_hit_is_filtered(vm):
    vault = vm.PersistentVault()
    vault.add_documents(["alpha text"], source="a.pdf")
    vault.add_documents(["beta text"], source="b.pdf")
    assert vault.search(_vec("zzz unrelated"), top_k=2) is None  # both beyond 1.1
    # Mixed: the near hit is kept, the far hit is dropped (not just the first checked).
    assert vault.search(_vec("beta"), top_k=2) == ["[SOURCE DOC: b.pdf]\nbeta text"]


def test_chunk_size_fits_embedder(vm, monkeypatch):
    vault = vm.PersistentVault()
    words, overlap = vault._chunk_params()
    assert (words, overlap) == (150, 30)  # 256 // 1.7
    chunks = vault.chunk_and_tag_text("w " * 1000, "x.pdf")
    assert all(len(c.split("\n", 1)[1].split()) <= words for c in chunks)
    monkeypatch.setattr(vm.embedder, "max_seq_length", 128, raising=False)
    assert vault._chunk_params()[0] < words
    monkeypatch.setattr(vm.embedder, "max_seq_length", None, raising=False)
    assert vault._chunk_params() == (150, 30)


def test_stale_chunk_size_flags_reingest(vm):
    vault = vm.PersistentVault()
    vault.add_documents(["alpha"], source="a.pdf", chunk_words=400)
    vault.save_vault()
    assert vm.PersistentVault().reingest_needed is True


def test_list_ids_after_delete(vm):
    vault = vm.PersistentVault()
    vault.add_documents(["alpha"], source="a.pdf")
    assert vault.delete_by_source("a.pdf") == 1
    assert vault.index.list_ids() == []
    assert json.loads(vault.meta_file.read_text()) == {}


def test_ephemeral_cache_lru_and_scoping(monkeypatch):
    monkeypatch.setitem(sys.modules, "core_system.memory.embedder", types.SimpleNamespace(embedder=FakeEmbedder()))
    from core_system.memory import ephemeral_cache as ec
    ec = importlib.reload(ec)
    monkeypatch.setattr(ec, "MAX_ENTRIES", 3)
    cache = ec.EphemeralCache()
    cache.add("alpha", "A")
    cache.add("beta", "B")
    cache.add("gamma", "G")
    assert cache.search("alpha") == "A"          # alpha becomes most recent
    cache.add("zzz other", "Z")                  # evicts least recent = beta
    assert cache.search("beta") is None
    assert cache.search("alpha") == "A" and cache.search("gamma") == "G"
    assert len(cache.responses) == 3
    # Another model or system prompt never sees the entry.
    assert cache.search("alpha", model="other-model") is None
    assert cache.search("alpha", system_hash=ec.system_prompt_hash("different")) is None
    cache.add("alpha", "A2", model="m", system_hash="h")
    assert cache.search("alpha", model="m", system_hash="h") == "A2"
    for i in range(10):  # churn: rebuilt index stays bounded
        cache.add(f"gamma {i}", str(i))
    assert cache.index.size <= 3 + 3


def test_chat_ledger_secure_delete_and_retention(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "core_system.prompting.constitution", types.SimpleNamespace(
        is_storable_answer=lambda b: True, parse_kernel_response=lambda c: ("", c)))
    from core_system.memory import chat_ledger
    monkeypatch.setattr(chat_ledger, "STORAGE_PATH", tmp_path)
    ledger = chat_ledger.ChatLedger()
    conn = ledger._connect()
    try:
        assert conn.execute("PRAGMA secure_delete").fetchone()[0] == 1
    finally:
        conn.close()
    old = ledger.create_session("old")
    new = ledger.create_session("new")
    ledger.add_message(old, "user", "secret text")
    with sqlite3.connect(ledger.db_path) as c:
        c.execute("UPDATE sessions SET updated_at = 1 WHERE session_id = ?", (old,))
    assert ledger.delete_sessions_older_than(0) == 0  # off
    assert ledger.delete_sessions_older_than(30) == 1
    assert ledger.get_session(old) is None and ledger.get_session(new)
    assert ledger.delete_session(new) is True
    wal = Path(str(ledger.db_path) + "-wal")
    assert not wal.exists() or wal.stat().st_size == 0  # TRUNCATE checkpoint


def test_stability_ledger_throttles_and_is_atomic(tmp_path):
    from core_system import telemetry
    led = object.__new__(telemetry.StabilityLedger)
    led._initialize(tmp_path)
    led.log_inference()                 # first write goes through
    led.log_inference()                 # throttled (< 5 s)
    on_disk = json.loads(led.ledger_file.read_text())
    assert on_disk["total_inferences"] == 1
    led.flush()
    assert json.loads(led.ledger_file.read_text())["total_inferences"] == 2
    assert not list(tmp_path.glob("*.tmp"))
