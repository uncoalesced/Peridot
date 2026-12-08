"""A19: downloads are verified (size, sha256), fsynced, and never 'complete' by absence of a length."""
import hashlib
import io

import pytest

from core_system import modelfit as mf

DATA = bytes(range(256)) * 40


class _Resp(io.BytesIO):
    def __init__(self, body, status=200, length=True):
        super().__init__(body)
        self.status = status
        self.headers = {"Content-Length": str(len(body))} if length else {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _serve(monkeypatch, bodies, length=True):
    """urlopen stub: each call returns the next scripted body; honours Range like a server."""
    calls = []

    def fake(req, timeout=0):
        rng = req.headers.get("Range")
        calls.append(rng)
        body = bodies[min(len(calls) - 1, len(bodies) - 1)]
        if rng:
            start = int(rng.split("=")[1].split("-")[0])
            return _Resp(body[start:], 206, length)
        return _Resp(body, 200, length)

    monkeypatch.setattr(mf.urllib.request, "urlopen", fake)
    return calls


def test_correct_file_passes(monkeypatch, tmp_path):
    _serve(monkeypatch, [DATA])
    d = mf.download("http://x/f", tmp_path / "f", expected_size=len(DATA), sha256=hashlib.sha256(DATA).hexdigest())
    assert d.read_bytes() == DATA and not (tmp_path / "f.part").exists()


def test_truncated_without_content_length_is_retried(monkeypatch, tmp_path):
    calls = _serve(monkeypatch, [DATA[:100], DATA], length=False)
    d = mf.download("http://x/f", tmp_path / "f", expected_size=len(DATA))
    assert d.read_bytes() == DATA and calls == [None, "bytes=100-"]


def test_truncated_twice_is_rejected(monkeypatch, tmp_path):
    _serve(monkeypatch, [DATA[:100]], length=False)
    with pytest.raises(OSError):
        mf.download("http://x/f", tmp_path / "f", expected_size=len(DATA))
    assert not (tmp_path / "f").exists()


def test_no_length_and_no_expected_size_is_not_complete(monkeypatch, tmp_path):
    _serve(monkeypatch, [DATA], length=False)
    with pytest.raises(OSError):
        mf.download("http://x/f", tmp_path / "f")
    assert not (tmp_path / "f").exists()


def test_sha_mismatch_rejected(monkeypatch, tmp_path):
    bad = b"\x00" * len(DATA)
    _serve(monkeypatch, [bad])
    with pytest.raises(OSError, match="sha256"):
        mf.download("http://x/f", tmp_path / "f", expected_size=len(DATA), sha256=hashlib.sha256(DATA).hexdigest())
    assert not (tmp_path / "f").exists() and not (tmp_path / "f.part").exists()


def test_sha_mismatch_then_good_retry(monkeypatch, tmp_path):
    _serve(monkeypatch, [b"\x00" * len(DATA), DATA])
    d = mf.download("http://x/f", tmp_path / "f", expected_size=len(DATA), sha256=hashlib.sha256(DATA).hexdigest())
    assert d.read_bytes() == DATA


def test_existing_wrong_size_is_redownloaded(monkeypatch, tmp_path):
    (tmp_path / "f").write_bytes(b"short")
    _serve(monkeypatch, [DATA])
    assert mf.download("http://x/f", tmp_path / "f", expected_size=len(DATA)).read_bytes() == DATA


def test_existing_right_size_kept(monkeypatch, tmp_path):
    (tmp_path / "f").write_bytes(DATA)
    calls = _serve(monkeypatch, [b"never"])
    mf.download("http://x/f", tmp_path / "f", expected_size=len(DATA))
    assert calls == []


def test_fsync_before_replace(monkeypatch, tmp_path):
    order = []
    monkeypatch.setattr(mf.os, "fsync", lambda fd: order.append("fsync"))
    real = mf.os.replace
    monkeypatch.setattr(mf.os, "replace", lambda a, b: (order.append("replace"), real(a, b)))
    _serve(monkeypatch, [DATA])
    mf.download("http://x/f", tmp_path / "f", expected_size=len(DATA))
    assert order == ["fsync", "replace"]


def test_repo_files_use_tree_size_and_lfs_oid(monkeypatch, tmp_path):
    tree = [{"type": "file", "path": "m.gguf", "size": 134, "lfs": {"oid": hashlib.sha256(DATA).hexdigest(), "size": len(DATA)}}]
    monkeypatch.setattr(mf, "_get_json", lambda url, timeout=20: tree)
    _serve(monkeypatch, [b"\x01" * len(DATA)])
    with pytest.raises(OSError, match="sha256"):
        mf.download_repo_files("org/repo", ["m.gguf"], tmp_path)
    _serve(monkeypatch, [DATA])
    assert mf.download_repo_files("org/repo", ["m.gguf"], tmp_path)[0].read_bytes() == DATA
