"""Credentialed CORS must require an explicit trusted origin."""
from app.core.config import BackendWebConfig


def test_backend_cors_defaults_to_local_frontend_origins(monkeypatch):
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    assert BackendWebConfig().cors_origins == [
        "http://localhost:9000",
        "http://127.0.0.1:9000",
    ]


def test_backend_cors_rejects_wildcard_when_credentials_are_enabled(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "*")
    assert BackendWebConfig().cors_origins == []
