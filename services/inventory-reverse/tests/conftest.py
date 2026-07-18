from __future__ import annotations

import importlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("INVENTORY_DB_PATH", str(tmp_path / "app.sqlite3"))
    monkeypatch.setenv("INVENTORY_EXPORT_DIR", str(tmp_path / "exports"))
    app_module = importlib.import_module("inventory_reverse.app")
    app_module = importlib.reload(app_module)
    with TestClient(app_module.app) as test_client:
        yield test_client
