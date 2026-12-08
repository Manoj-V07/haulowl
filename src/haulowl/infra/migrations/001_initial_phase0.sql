-- HaulOwl Phase 0 Initial Schema (PostgreSQL + PostGIS compatible)

CREATE EXTENSION IF NOT EXISTS postgis;

CREATE TABLE IF NOT EXISTS vehicle_profiles (
    profile_id TEXT PRIMARY KEY,
    vehicle_id TEXT NOT NULL,
    body_type TEXT NOT NULL,
    powertrain TEXT NOT NULL,
    profile_json JSONB NOT NULL,
    delivery_deadline TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_vehicle_profiles_vehicle_id
    ON vehicle_profiles (vehicle_id);

CREATE TABLE IF NOT EXISTS incidents (
    incident_id TEXT PRIMARY KEY,
    vehicle_id TEXT NOT NULL,
    incident_domain TEXT NOT NULL,
    status TEXT NOT NULL,
    severity_hint TEXT,
    summary TEXT NOT NULL,
    latitude DOUBLE PRECISION NOT NULL,
    longitude DOUBLE PRECISION NOT NULL,
    latest_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    opened_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    closed_at TIMESTAMPTZ
);

-- Enforce composite (vehicle_id, incident_domain) uniqueness for open incidents:
-- one truck can hold concurrent open incidents across different domains (e.g. breakdown + cargo),
-- while duplicate updates in the same domain correlate onto the same active incident.
CREATE UNIQUE INDEX IF NOT EXISTS uq_open_incident_vehicle_domain
    ON incidents (vehicle_id, incident_domain)
    WHERE status <> 'CLOSED';

CREATE TABLE IF NOT EXISTS resource_locks (
    lock_id TEXT PRIMARY KEY,
    provider_resource_id TEXT NOT NULL,
    incident_id TEXT NOT NULL,
    owner_token TEXT NOT NULL,
    window_start TIMESTAMPTZ NOT NULL,
    window_end TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_lock_window CHECK (window_end > window_start)
);

CREATE INDEX IF NOT EXISTS idx_resource_locks_lookup
    ON resource_locks (provider_resource_id, window_start, window_end, expires_at);

CREATE TABLE IF NOT EXISTS domain_events (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    vehicle_id TEXT,
    incident_id TEXT,
    payload JSONB NOT NULL,
    emitted_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
