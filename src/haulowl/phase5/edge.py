"""Durable in-cab telemetry spooling and passive guidance from cached route geometry."""

import argparse
import asyncio
import os
import sqlite3
import sys
from datetime import timezone
from urllib.parse import quote

import httpx
from pydantic import Field, model_validator

from haulowl.phase3.models import StopModel
from haulowl.phase4.guidance import advance_hysteresis
from haulowl.phase4.models import GPSFix, NavigationPolicy, NavigationState
from haulowl.schemas.events import TelemetryTick


class TelemetryBatch(StopModel):
    ticks: list[TelemetryTick] = Field(min_length=1, max_length=100)
    live_tail: bool = True

    @model_validator(mode="after")
    def ordered_vehicle_ticks(self):
        if any(tick.timestamp.utcoffset() is None for tick in self.ticks):
            raise ValueError("Explicit timestamp offsets are required")
        if len({tick.vehicle_id for tick in self.ticks}) != 1 or any(
            first.timestamp >= second.timestamp for first, second in zip(self.ticks, self.ticks[1:])
        ):
            raise ValueError("Batch must contain one vehicle in strictly increasing observation order")
        return self


class CachedNavigation(StopModel):
    state: NavigationState
    policy: NavigationPolicy


class EdgeSpool:
    def __init__(self, path, vehicle_id, *, capacity=100_000):
        if capacity <= 0:
            raise ValueError("Spool capacity must be positive")
        self.vehicle_id, self.capacity = vehicle_id, capacity
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=FULL;
            CREATE TABLE IF NOT EXISTS edge_ticks (
                vehicle TEXT NOT NULL, stamp TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(vehicle,stamp)
            );
            CREATE TABLE IF NOT EXISTS edge_navigation (
                vehicle TEXT PRIMARY KEY, cache TEXT NOT NULL
            );
        """)

    @staticmethod
    def stamp(tick):
        return tick.timestamp.astimezone(timezone.utc).isoformat(timespec="microseconds")

    def enqueue(self, tick):
        if tick.vehicle_id != self.vehicle_id or tick.timestamp.utcoffset() is None:
            raise ValueError("Telemetry must match the spool vehicle and specify a timestamp offset")
        stamp, data = self.stamp(tick), tick.model_dump_json(exclude_unset=True)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            existing = self.db.execute(
                "SELECT payload FROM edge_ticks WHERE vehicle=? AND stamp=?", (self.vehicle_id, stamp),
            ).fetchone()
            if existing:
                if TelemetryTick.model_validate_json(existing[0]).model_dump(exclude_unset=True) != tick.model_dump(
                    exclude_unset=True,
                ):
                    raise ValueError("The timestamp was already queued with different telemetry")
                return False
            if self.count() >= self.capacity:
                raise OverflowError("Telemetry spool is full")
            self.db.execute("INSERT INTO edge_ticks VALUES (?,?,?)", (self.vehicle_id, stamp, data))
        return True

    def count(self):
        return self.db.execute("SELECT count(*) FROM edge_ticks WHERE vehicle=?", (self.vehicle_id,)).fetchone()[0]

    def pending(self, limit=100):
        return [TelemetryTick.model_validate_json(payload) for payload, in self.db.execute(
            "SELECT payload FROM edge_ticks WHERE vehicle=? ORDER BY stamp LIMIT ?", (self.vehicle_id, limit),
        )]

    def acknowledge(self, ticks):
        with self.db:
            self.db.executemany("DELETE FROM edge_ticks WHERE vehicle=? AND stamp=?",
                                [(self.vehicle_id, self.stamp(tick)) for tick in ticks])

    def cache(self, navigation):
        if navigation.state.vehicle_id != self.vehicle_id:
            raise ValueError("The navigation cache belongs to another vehicle")
        with self.db:
            self.db.execute("""
                INSERT INTO edge_navigation VALUES(?,?)
                ON CONFLICT(vehicle) DO UPDATE SET cache=excluded.cache
                """, (self.vehicle_id, navigation.model_dump_json()))

    def cached(self):
        row = self.db.execute("SELECT cache FROM edge_navigation WHERE vehicle=?", (self.vehicle_id,)).fetchone()
        return CachedNavigation.model_validate_json(row[0]) if row else None

    def close(self):
        self.db.close()


class EdgeClient:
    def __init__(self, client, spool, *, fleet_token="", driver_token=""):
        self.client, self.spool = client, spool
        self.fleet = {"Authorization": f"Bearer {fleet_token}"} if fleet_token else {}
        self.driver = {"Authorization": f"Bearer {driver_token}"} if driver_token else {}
        self.sync_lock = asyncio.Lock()

    def observe(self, tick):
        """Keep the current fix locally even when connectivity is unavailable."""
        if not self.spool.enqueue(tick) or tick.location is None:
            return None
        cached = self.spool.cached()
        if not cached:
            return None
        prior = cached.state.last_sample_at
        if prior is None or (tick.timestamp - prior).total_seconds() >= cached.policy.min_sample_seconds:
            fix = GPSFix(at=tick.timestamp, location=tick.location)
            cached.state.last_sample_at = fix.at
            advance_hysteresis(cached.state, fix, fix.location, prior, cached.policy)
            self.spool.cache(cached)
        return {
            "route_id": cached.state.route.route_id, "off_route": cached.state.confirmed_deviation,
            "lateral_offset_m": cached.state.last_offset_m, "source": "cached_geometry",
        }

    async def synchronize(self):
        async with self.sync_lock:
            received = 0
            while ticks := self.spool.pending():
                payload = {"ticks": [tick.model_dump(mode="json", exclude_unset=True) for tick in ticks],
                           "live_tail": self.spool.count() == len(ticks)}
                response = await self.client.post("/telemetry/batch", json=payload, headers=self.fleet)
                response.raise_for_status()
                dispositions = response.json()["dispositions"]
                if len(dispositions) != len(ticks) or any(
                    item not in {"processed", "stale", "duplicate_or_out_of_order"} for item in dispositions
                ):
                    raise ValueError("The server did not acknowledge the submitted telemetry batch")
                self.spool.acknowledge(ticks)
                received += len(ticks)
            if self.driver:
                vehicle = quote(self.spool.vehicle_id, safe="")
                response = await self.client.get(f"/driver/{vehicle}/navigation/offline", headers=self.driver)
                if response.status_code not in (404, 409):
                    response.raise_for_status()
                    self.spool.cache(CachedNavigation.model_validate(response.json()))
            return received


async def run(args):
    spool = EdgeSpool(args.spool, args.vehicle)
    try:
        async with httpx.AsyncClient(base_url=args.server, timeout=5) as http:
            edge = EdgeClient(http, spool, fleet_token=os.getenv("HAULOWL_FLEET_INGEST_TOKEN", ""),
                              driver_token=os.getenv("HAULOWL_EDGE_DRIVER_TOKEN", ""))

            async def upload():
                while True:
                    try:
                        await edge.synchronize()
                    except (httpx.HTTPError, ValueError) as exc:
                        print(f"Telemetry upload pending: {type(exc).__name__}", file=sys.stderr)
                    await asyncio.sleep(2)

            worker = asyncio.create_task(upload())
            try:
                while line := await asyncio.to_thread(sys.stdin.readline):
                    edge.observe(TelemetryTick.model_validate_json(line))
                await edge.synchronize()
            finally:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
    finally:
        spool.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vehicle", required=True)
    parser.add_argument("--server", required=True)
    parser.add_argument("--spool", required=True)
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
