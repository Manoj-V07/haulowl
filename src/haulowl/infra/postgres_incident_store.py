"""PostgreSQL implementation of the Phase 0 incident store contract."""

from datetime import datetime, timezone
from uuid import uuid4

from haulowl.schemas.incident import IncidentRecord
from haulowl.schemas.profile import VehicleShipmentProfile
from haulowl.infra.incident_store import ProfileOwnershipConflict


class PostgresIncidentStore:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def connect(self):
        from psycopg import connect
        from psycopg.rows import dict_row

        return connect(self.dsn, row_factory=dict_row, client_encoding="UTF8")

    def save_profile(self, profile):
        from psycopg.types.json import Jsonb

        with self.connect() as conn:
            result = conn.execute(
                """INSERT INTO vehicle_profiles
                   (profile_id, vehicle_id, body_type, powertrain, profile_json, delivery_deadline)
                   VALUES (%s, %s, %s, %s, %s, %s)
                   ON CONFLICT (profile_id) DO UPDATE SET
                       body_type = EXCLUDED.body_type, powertrain = EXCLUDED.powertrain,
                       profile_json = EXCLUDED.profile_json, delivery_deadline = EXCLUDED.delivery_deadline,
                       created_at = clock_timestamp()
                   WHERE vehicle_profiles.vehicle_id = EXCLUDED.vehicle_id""",
                (profile.profile_id, profile.vehicle_id, profile.body_type.value, profile.powertrain.value,
                 Jsonb(profile.model_dump(mode="json")), profile.delivery_deadline),
            )
            if result.rowcount == 0:
                raise ProfileOwnershipConflict("Profile ID already belongs to a different vehicle")

    def get_profile(self, vehicle_id):
        with self.connect() as conn:
            row = conn.execute(
                """SELECT profile_json FROM vehicle_profiles WHERE vehicle_id = %s
                   ORDER BY created_at DESC, profile_id DESC LIMIT 1""",
                (vehicle_id,),
            ).fetchone()
        return VehicleShipmentProfile.model_validate(row["profile_json"]) if row else None

    def list_profiles(self):
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT DISTINCT ON (vehicle_id) profile_json
                   FROM vehicle_profiles
                   ORDER BY vehicle_id, created_at DESC, profile_id DESC"""
            ).fetchall()
        return [VehicleShipmentProfile.model_validate(row["profile_json"]) for row in rows]

    def open_or_correlate_incident(
        self, *, vehicle_id, incident_domain, summary, latitude, longitude, timestamp,
        driver_report=None, fault_codes=None, payload_patch=None,
    ):
        from psycopg.types.json import Jsonb

        new_id = f"INC-{uuid4().hex[:10].upper()}"
        with self.connect() as conn:
            row = conn.execute(
                """INSERT INTO incidents
                   (incident_id, vehicle_id, incident_domain, status, summary, latitude, longitude,
                    opened_at, updated_at, latest_payload, driver_reports, fault_codes)
                   VALUES (%s, %s, %s, 'OPEN', %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (vehicle_id, incident_domain) WHERE status <> 'CLOSED'
                   DO UPDATE SET
                       summary = CASE WHEN EXCLUDED.updated_at >= incidents.updated_at
                           THEN COALESCE(NULLIF(EXCLUDED.summary, ''), incidents.summary)
                           ELSE incidents.summary END,
                       latitude = CASE WHEN EXCLUDED.updated_at >= incidents.updated_at
                           THEN COALESCE(EXCLUDED.latitude, incidents.latitude)
                           ELSE incidents.latitude END,
                       longitude = CASE WHEN EXCLUDED.updated_at >= incidents.updated_at
                           THEN COALESCE(EXCLUDED.longitude, incidents.longitude)
                           ELSE incidents.longitude END,
                       updated_at = GREATEST(incidents.updated_at, EXCLUDED.updated_at),
                       latest_payload = CASE WHEN EXCLUDED.updated_at >= incidents.updated_at
                           THEN incidents.latest_payload || EXCLUDED.latest_payload
                           ELSE incidents.latest_payload END,
                       driver_reports = ARRAY(
                           SELECT item FROM unnest(incidents.driver_reports || EXCLUDED.driver_reports)
                               WITH ORDINALITY AS report(item, pos)
                           GROUP BY item ORDER BY min(pos)
                       ),
                       fault_codes = ARRAY(
                           SELECT item FROM unnest(incidents.fault_codes || EXCLUDED.fault_codes)
                               WITH ORDINALITY AS fault(item, pos)
                           GROUP BY item ORDER BY min(pos)
                       )
                   RETURNING *""",
                (new_id, vehicle_id, incident_domain.value, summary, latitude, longitude, timestamp,
                 timestamp, Jsonb(payload_patch or {}), [driver_report] if driver_report else [],
                 list(dict.fromkeys(fault_codes or []))),
            ).fetchone()
        return IncidentRecord.model_validate(row), row["incident_id"] == new_id

    def get_incident(self, incident_id):
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM incidents WHERE incident_id = %s", (incident_id,)).fetchone()
        return IncidentRecord.model_validate(row) if row else None

    def list_open_incidents(self, vehicle_id=None):
        return self.list_incidents(vehicle_id=vehicle_id, include_closed=False)

    def list_incidents(self, vehicle_id=None, include_closed=True):
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM incidents
                   WHERE (%s OR status <> 'CLOSED')
                   AND (%s::text IS NULL OR vehicle_id = %s) ORDER BY opened_at""",
                (include_closed, vehicle_id, vehicle_id),
            ).fetchall()
        return [IncidentRecord.model_validate(row) for row in rows]

    def close_incident(self, incident_id, closed_at=None):
        stamp = closed_at or datetime.now(timezone.utc)
        with self.connect() as conn:
            row = conn.execute(
                """UPDATE incidents SET status = 'CLOSED', closed_at = %s, updated_at = %s
                   WHERE incident_id = %s RETURNING *""",
                (stamp, stamp, incident_id),
            ).fetchone()
        if row is None:
            raise KeyError(f"Unknown incident_id: {incident_id}")
        return IncidentRecord.model_validate(row)

    def set_recovery_status(self, incident_id, status):
        with self.connect() as conn:
            conn.execute(
                "UPDATE incidents SET status = %s WHERE incident_id = %s AND status <> 'CLOSED'",
                (status.value, incident_id),
            )

    def _prepare_dispatch_storage(self):
        # Existing Postgres deployments can opt into the dispatcher UI without rebuilding the database.
        if getattr(self, "_dispatch_storage_ready", False):
            return
        with self.connect() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(481276529)")
            conn.execute("""CREATE TABLE IF NOT EXISTS driver_trips (
                trip_id TEXT PRIMARY KEY, vehicle_id TEXT NOT NULL, status TEXT NOT NULL,
                assigned_at TIMESTAMPTZ NOT NULL, trip_json JSONB NOT NULL
            )""")
            conn.execute("""CREATE INDEX IF NOT EXISTS driver_trips_vehicle_order
                ON driver_trips (vehicle_id, assigned_at DESC)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS vehicle_routes_cache (
                vehicle_id TEXT PRIMARY KEY, route_json TEXT NOT NULL
            )""")
        self._dispatch_storage_ready = True

    def save_trip(self, trip):
        from psycopg.types.json import Jsonb

        self._prepare_dispatch_storage()
        with self.connect() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (trip["vehicle_id"],))
            if trip["status"] in ("ASSIGNED", "IN_PROGRESS"):
                cancellation = {"status": "CANCELLED", "cancelled_at": datetime.now(timezone.utc).isoformat()}
                conn.execute(
                    """UPDATE driver_trips SET status = 'CANCELLED', trip_json = trip_json || %s
                       WHERE vehicle_id = %s AND trip_id <> %s AND status IN ('ASSIGNED', 'IN_PROGRESS')""",
                    (Jsonb(cancellation), trip["vehicle_id"], trip["trip_id"]),
                )
            conn.execute(
                """INSERT INTO driver_trips (trip_id, vehicle_id, status, assigned_at, trip_json)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (trip_id) DO UPDATE SET status = EXCLUDED.status, trip_json = EXCLUDED.trip_json""",
                (trip["trip_id"], trip["vehicle_id"], trip["status"], trip["assigned_at"], Jsonb(trip)),
            )
        return trip

    def get_active_trip(self, vehicle_id):
        self._prepare_dispatch_storage()
        with self.connect() as conn:
            row = conn.execute(
                """SELECT trip_json FROM driver_trips WHERE vehicle_id = %s
                   AND status IN ('ASSIGNED', 'IN_PROGRESS')
                   ORDER BY assigned_at DESC, trip_id DESC LIMIT 1""",
                (vehicle_id,),
            ).fetchone()
        return row["trip_json"] if row else None

    def list_trips(self, vehicle_id=None, limit=20):
        self._prepare_dispatch_storage()
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT trip_json FROM driver_trips WHERE (%s::text IS NULL OR vehicle_id = %s)
                   ORDER BY assigned_at DESC, trip_id DESC LIMIT %s""",
                (vehicle_id, vehicle_id, limit),
            ).fetchall()
        return [row["trip_json"] for row in rows]

    def save_route_cache(self, vehicle_id, route_json):
        self._prepare_dispatch_storage()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO vehicle_routes_cache (vehicle_id, route_json) VALUES (%s, %s)
                   ON CONFLICT (vehicle_id) DO UPDATE SET route_json = EXCLUDED.route_json""",
                (vehicle_id, route_json),
            )

    def list_route_caches(self):
        self._prepare_dispatch_storage()
        with self.connect() as conn:
            rows = conn.execute("SELECT vehicle_id, route_json FROM vehicle_routes_cache").fetchall()
        return {row["vehicle_id"]: row["route_json"] for row in rows}
