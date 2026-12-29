"""MongoDB Atlas client configuration, connection pooling, health checks, and URI redaction."""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional
from urllib.parse import urlparse

log = logging.getLogger(__name__)

_URI_CREDENTIALS_RE = re.compile(r"(mongodb(?:\+srv)?://)([^/@\s]+)@", re.IGNORECASE)
_ANY_URI_RE = re.compile(r"mongodb(?:\+srv)?://[^\s'\"]+", re.IGNORECASE)


def redact_mongo_uri(uri: str) -> str:
    """Strip credentials from a MongoDB URI so secrets never appear in logs or responses."""
    if not uri:
        return ""
    return _URI_CREDENTIALS_RE.sub(r"\1<redacted>@", uri)


def sanitize_mongo_error(exc: Exception, uri: Optional[str] = None) -> str:
    """Return a short, credential-free error summary for logs and health endpoints."""
    message = str(exc)
    if uri:
        message = message.replace(uri, redact_mongo_uri(uri))
        parsed = urlparse(uri)
        if parsed.password:
            message = message.replace(parsed.password, "<redacted>")
        if parsed.username:
            message = message.replace(parsed.username, "<redacted>")
    message = _URI_CREDENTIALS_RE.sub(r"\1<redacted>@", message)
    message = _ANY_URI_RE.sub(lambda m: redact_mongo_uri(m.group(0)), message)
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__


@dataclass(frozen=True)
class MongoConfig:
    """Validated MongoDB Atlas connection and pool configuration."""

    uri: str
    database: str = "haulowl"
    max_pool_size: int = 50
    min_pool_size: int = 1
    connect_timeout_ms: int = 5000
    server_selection_timeout_ms: int = 5000
    socket_timeout_ms: int = 10000
    app_name: str = "haulowl"

    def __post_init__(self) -> None:
        if not self.uri or not self.uri.strip():
            raise ValueError("HAULOWL_MONGODB_URI must not be empty")
        if not (self.uri.startswith("mongodb://") or self.uri.startswith("mongodb+srv://")):
            raise ValueError("HAULOWL_MONGODB_URI must start with mongodb:// or mongodb+srv://")
        if not self.database or not self.database.strip():
            raise ValueError("HAULOWL_MONGODB_DATABASE must not be empty")
        if self.max_pool_size < 1:
            raise ValueError("HAULOWL_MONGODB_MAX_POOL_SIZE must be >= 1")
        if self.min_pool_size < 0 or self.min_pool_size > self.max_pool_size:
            raise ValueError("HAULOWL_MONGODB_MIN_POOL_SIZE must be between 0 and max_pool_size")
        for label, value in (
            ("connect_timeout_ms", self.connect_timeout_ms),
            ("server_selection_timeout_ms", self.server_selection_timeout_ms),
            ("socket_timeout_ms", self.socket_timeout_ms),
        ):
            if value <= 0:
                raise ValueError(f"{label} must be positive")

    def __repr__(self) -> str:
        return (
            f"MongoConfig(uri={redact_mongo_uri(self.uri)!r}, database={self.database!r}, "
            f"max_pool_size={self.max_pool_size}, min_pool_size={self.min_pool_size})"
        )

    @classmethod
    def from_env(cls, *, uri: Optional[str] = None, database: Optional[str] = None) -> "MongoConfig":
        """Load MongoDB configuration from environment variables."""
        resolved_uri = (uri if uri is not None else os.getenv("HAULOWL_MONGODB_URI", "")).strip()
        resolved_db = (
            database if database is not None else os.getenv("HAULOWL_MONGODB_DATABASE", "haulowl")
        ).strip()
        return cls(
            uri=resolved_uri,
            database=resolved_db or "haulowl",
            max_pool_size=int(os.getenv("HAULOWL_MONGODB_MAX_POOL_SIZE", "50")),
            min_pool_size=int(os.getenv("HAULOWL_MONGODB_MIN_POOL_SIZE", "1")),
            connect_timeout_ms=int(os.getenv("HAULOWL_MONGODB_CONNECT_TIMEOUT_MS", "5000")),
            server_selection_timeout_ms=int(
                os.getenv("HAULOWL_MONGODB_SERVER_SELECTION_TIMEOUT_MS", "5000")
            ),
            socket_timeout_ms=int(os.getenv("HAULOWL_MONGODB_SOCKET_TIMEOUT_MS", "10000")),
        )


def _default_client_factory(config: MongoConfig) -> Any:
    from pymongo import MongoClient

    return MongoClient(
        config.uri,
        maxPoolSize=config.max_pool_size,
        minPoolSize=config.min_pool_size,
        connectTimeoutMS=config.connect_timeout_ms,
        serverSelectionTimeoutMS=config.server_selection_timeout_ms,
        socketTimeoutMS=config.socket_timeout_ms,
        appname=config.app_name,
        retryWrites=True,
        w="majority",
        tz_aware=True,
    )


class MongoClientManager:
    """Thread-safe pooled MongoDB Atlas client manager with health checks and graceful shutdown."""

    def __init__(
        self,
        config: MongoConfig,
        *,
        client_factory: Optional[Callable[[MongoConfig], Any]] = None,
    ) -> None:
        self.config = config
        self._client_factory = client_factory or _default_client_factory
        self._lock = threading.RLock()
        self._client: Any = None
        self._closed = False
        self._last_health: Optional[dict[str, Any]] = None

    @classmethod
    def from_env(
        cls,
        *,
        uri: Optional[str] = None,
        database: Optional[str] = None,
        client_factory: Optional[Callable[[MongoConfig], Any]] = None,
    ) -> "MongoClientManager":
        """Construct a manager directly from environment configuration."""
        return cls(MongoConfig.from_env(uri=uri, database=database), client_factory=client_factory)

    @property
    def client(self) -> Any:
        """Return the active pooled MongoClient, initializing it lazily on first use."""
        with self._lock:
            if self._closed:
                raise RuntimeError("MongoClientManager is closed")
            if self._client is None:
                self._client = self._client_factory(self.config)
            return self._client

    @property
    def database(self) -> Any:
        """Return the configured MongoDB database handle."""
        return self.client[self.config.database]

    def ping(self) -> dict[str, Any]:
        """Verify MongoDB connectivity and return non-sensitive health metadata."""
        started = time.perf_counter()
        try:
            admin = self.client.admin
            admin.command("ping")
            latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
            replica_set: Optional[str] = None
            supports_transactions = False
            try:
                hello = admin.command("hello")
                replica_set = hello.get("setName")
                supports_transactions = bool(replica_set or hello.get("msg") == "isdbgrid")
            except Exception:
                # Non-fatal if hello is restricted; ping already succeeded.
                pass
            status = {
                "connected": True,
                "database": self.config.database,
                "latency_ms": latency_ms,
                "replica_set": replica_set,
                "supports_transactions": supports_transactions,
                "error": None,
            }
        except Exception as exc:
            latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
            sanitized = sanitize_mongo_error(exc, self.config.uri)
            log.warning("mongodb_ping_failed database=%s error=%s", self.config.database, sanitized)
            status = {
                "connected": False,
                "database": self.config.database,
                "latency_ms": latency_ms,
                "replica_set": None,
                "supports_transactions": False,
                "error": sanitized,
            }
        with self._lock:
            self._last_health = status
        return dict(status)

    def verify_connectivity(self) -> dict[str, Any]:
        """Verify Atlas connectivity and raise ConnectionError if unreachable."""
        status = self.ping()
        if not status["connected"]:
            raise ConnectionError(
                f"Unable to reach MongoDB database '{self.config.database}': {status['error']}"
            )
        return status

    def last_health(self) -> Optional[dict[str, Any]]:
        """Return the most recent health check result without issuing a network round-trip."""
        with self._lock:
            return dict(self._last_health) if self._last_health is not None else None

    def close(self) -> None:
        """Gracefully close the pooled MongoClient; safe to call multiple times."""
        with self._lock:
            self._closed = True
            client = self._client
            self._client = None
        if client is not None:
            try:
                client.close()
            except Exception as exc:
                log.warning(
                    "mongodb_close_error database=%s error=%s",
                    self.config.database,
                    sanitize_mongo_error(exc, self.config.uri),
                )
