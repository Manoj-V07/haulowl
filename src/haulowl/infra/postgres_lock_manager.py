"""Transaction-scoped PostgreSQL reservations for the Phase 0 lock contract."""

import asyncio
from datetime import timedelta
from uuid import uuid4

from haulowl.infra.observed import observed

from .lock_manager import ResourceLockConflictError, ResourceLockLease
from .postgres_incident_store import PostgresIncidentStore


class PostgresResourceLockManager:
    def __init__(self, dsn):
        self.database = PostgresIncidentStore(dsn)

    @observed("lease.acquire", kind="lock")
    async def acquire(
        self, *, provider_resource_id, incident_id, window_start, window_end, ttl_seconds, now, owner_token=None,
    ):
        if window_end <= window_start or ttl_seconds <= 0:
            raise ValueError("Invalid reservation window or TTL")
        return await asyncio.to_thread(
            self.reserve, provider_resource_id, incident_id, window_start, window_end, ttl_seconds, now, owner_token,
        )

    def reserve(self, resource, incident, start, end, ttl, now, owner_token):
        lease = ResourceLockLease(
            uuid4().hex, resource, incident, owner_token or uuid4().hex, start, end, now + timedelta(seconds=ttl),
        )
        with self.database.connect() as connection:
            connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (resource,))
            connection.execute(
                "DELETE FROM resource_locks WHERE provider_resource_id = %s AND expires_at <= %s",
                (resource, now),
            )
            if connection.execute(
                """SELECT 1 FROM resource_locks WHERE provider_resource_id = %s
                   AND window_start < %s AND %s < window_end""", (resource, end, start),
            ).fetchone():
                raise ResourceLockConflictError(f"Resource {resource} is already reserved")
            connection.execute(
                """INSERT INTO resource_locks
                   (lock_id, provider_resource_id, incident_id, owner_token, window_start, window_end, expires_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (lease.lock_id, resource, incident, lease.owner_token, start, end, lease.expires_at),
            )
        return lease

    @observed("lease.release", kind="lock")
    async def release(self, lock_id, owner_token):
        def delete():
            with self.database.connect() as connection:
                return connection.execute(
                    "DELETE FROM resource_locks WHERE lock_id = %s AND owner_token = %s",
                    (lock_id, owner_token),
                ).rowcount == 1

        return await asyncio.to_thread(delete)

    async def active(self, now):
        def read():
            with self.database.connect() as connection:
                rows = connection.execute(
                    """SELECT lock_id, provider_resource_id, incident_id, owner_token, window_start, window_end, expires_at
                       FROM resource_locks WHERE expires_at > %s""", (now,),
                ).fetchall()
            return [ResourceLockLease(**row) for row in rows]

        return await asyncio.to_thread(read)
