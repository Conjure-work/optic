"""deployed_commit() reads build-info/commit when no platform variable is set (the `railway up` clean-clone case)."""
from pathlib import Path

import app.main as m

PLATFORM_VARS = ("RAILWAY_GIT_COMMIT_SHA", "SOURCE_VERSION", "FLY_MACHINE_VERSION")


def _setup(monkeypatch, tmp_path, content):
    for name in PLATFORM_VARS:
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "app").mkdir(exist_ok=True)
    (tmp_path / "build-info").mkdir(exist_ok=True)
    if content is not None:
        (tmp_path / "build-info" / "commit").write_bytes(content)
    monkeypatch.setattr(m, "__file__", str(tmp_path / "app" / "main.py"))
    monkeypatch.setattr(m, "_BUILD_INFO_CACHE", m._UNREAD)


def test_env_var_wins_over_file(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, b"abcdef0123456789\n")
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "facfcda1234567890")
    assert m.deployed_commit() == "facfcda12345"


def test_file_used_when_env_absent(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, b"abcdef0123456789abcdef\n")
    assert m.deployed_commit() == "abcdef012345"


def test_invalid_file_content_ignored(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, b"not a commit; rm -rf\n")
    assert m.deployed_commit() == "dev"


def test_absent_file_gives_dev(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, None)
    assert m.deployed_commit() == "dev"


def test_health_exposes_the_file_commit(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    _setup(monkeypatch, tmp_path, b"0123456789abcdef\n")
    assert TestClient(m.app).get("/api/health").json()["commit"] == "0123456789ab"


def test_dockerfile_copies_build_info_and_file_is_ignored():
    root = Path(__file__).resolve().parent.parent
    assert "COPY build-info ./build-info" in (root / "Dockerfile").read_text()
    assert "build-info/commit" in (root / ".gitignore").read_text().split()
