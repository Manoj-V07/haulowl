"""Unit tests for MongoDB Atlas configuration, URI redaction, pooling, and health checks."""

from __future__ import annotations

import pytest

from haulowl.infra.mongodb_client import (
    MongoClientManager,
    MongoConfig,
    redact_mongo_uri,
    sanitize_mongo_error,
)


class _FakeAdmin:
    def __init__(self, *, fail_ping: Exception | None = None, hello_doc: dict | None = None):
        self.fail_ping = fail_ping
        self.hello_doc = hello_doc if hello_doc is not None else {"setName": "atlas-shard-0"}
        self.commands: list[str] = []

    def command(self, name: str):
        self.commands.append(name)
        if name == "ping" and self.fail_ping is not None:
            raise self.fail_ping
        if name == "hello":
            return self.hello_doc
        return {"ok": 1}


class _FakeMongoClient:
    def __init__(self, admin: _FakeAdmin):
        self.admin = admin
        self.closed = False
        self.databases: dict[str, dict] = {}

    def __getitem__(self, name: str):
        return self.databases.setdefault(name, {"name": name})

    def close(self):
        self.closed = True


def test_uri_redaction_and_error_sanitization():
    uri = "mongodb+srv://alice:SuperSecretPass123@cluster0.example.mongodb.net/?retryWrites=true"
    assert redact_mongo_uri(uri) == "mongodb+srv://<redacted>@cluster0.example.mongodb.net/?retryWrites=true"

    exc = RuntimeError(f"Authentication failed on {uri} with password SuperSecretPass123 for alice")
    sanitized = sanitize_mongo_error(exc, uri)
    assert "SuperSecretPass123" not in sanitized
    assert "alice" not in sanitized
    assert "<redacted>" in sanitized


def test_mongo_config_validation_and_repr_redaction(monkeypatch):
    with pytest.raises(ValueError, match="HAULOWL_MONGODB_URI must not be empty"):
        MongoConfig(uri="")

    with pytest.raises(ValueError, match="mongodb:// or mongodb\\+srv://"):
        MongoConfig(uri="https://cluster0.example.mongodb.net/")

    with pytest.raises(ValueError, match="HAULOWL_MONGODB_MIN_POOL_SIZE"):
        MongoConfig(uri="mongodb+srv://user:pass@cluster0.example.mongodb.net/", max_pool_size=5, min_pool_size=10)

    with pytest.raises(ValueError, match="connect_timeout_ms"):
        MongoConfig(uri="mongodb+srv://user:pass@cluster0.example.mongodb.net/", connect_timeout_ms=0)

    monkeypatch.setenv("HAULOWL_MONGODB_URI", "mongodb+srv://bob:Secret99@cluster0.example.mongodb.net/")
    monkeypatch.setenv("HAULOWL_MONGODB_DATABASE", "haulowl_test")
    monkeypatch.setenv("HAULOWL_MONGODB_MAX_POOL_SIZE", "25")
    monkeypatch.setenv("HAULOWL_MONGODB_MIN_POOL_SIZE", "2")
    cfg = MongoConfig.from_env()
    assert cfg.database == "haulowl_test"
    assert cfg.max_pool_size == 25
    assert cfg.min_pool_size == 2
    assert "Secret99" not in repr(cfg)
    assert "bob" not in repr(cfg)


def test_mongo_client_manager_ping_and_shutdown():
    admin = _FakeAdmin(hello_doc={"setName": "atlas-rs0"})
    fake_client = _FakeMongoClient(admin)
    created_configs: list[MongoConfig] = []

    def factory(cfg: MongoConfig):
        created_configs.append(cfg)
        return fake_client

    cfg = MongoConfig(uri="mongodb+srv://user:pass@cluster0.example.mongodb.net/", database="haulowl_dev")
    manager = MongoClientManager(cfg, client_factory=factory)

    health = manager.verify_connectivity()
    assert health["connected"] is True
    assert health["database"] == "haulowl_dev"
    assert health["replica_set"] == "atlas-rs0"
    assert health["supports_transactions"] is True
    assert health["error"] is None
    assert manager.database == {"name": "haulowl_dev"}
    assert len(created_configs) == 1
    assert admin.commands == ["ping", "hello"]

    manager.close()
    manager.close()
    assert fake_client.closed is True
    with pytest.raises(RuntimeError, match="closed"):
        _ = manager.client


def test_mongo_client_manager_ping_failure_sanitizes_credentials():
    secret_uri = "mongodb+srv://admin:TopSecret777@cluster0.example.mongodb.net/"
    admin = _FakeAdmin(fail_ping=TimeoutError(f"Timed out connecting to {secret_uri}"))
    fake_client = _FakeMongoClient(admin)
    manager = MongoClientManager(
        MongoConfig(uri=secret_uri, database="haulowl"),
        client_factory=lambda _: fake_client,
    )

    health = manager.ping()
    assert health["connected"] is False
    assert health["supports_transactions"] is False
    assert health["error"] is not None
    assert "TopSecret777" not in health["error"]
    assert "admin" not in health["error"]
    assert manager.last_health() == health

    with pytest.raises(ConnectionError) as exc_info:
        manager.verify_connectivity()
    assert "TopSecret777" not in str(exc_info.value)
