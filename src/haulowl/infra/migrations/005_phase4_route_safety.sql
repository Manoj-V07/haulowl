CREATE TABLE IF NOT EXISTS driver_safety_hazards (
    hazard_id text PRIMARY KEY,
    observed_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL CHECK (expires_at > observed_at),
    location geography(Geometry, 4326) NOT NULL CHECK (ST_IsValid(location::geometry)),
    specs jsonb NOT NULL
);

CREATE INDEX IF NOT EXISTS driver_safety_location_idx ON driver_safety_hazards USING gist (location);
CREATE INDEX IF NOT EXISTS driver_safety_expiration_idx ON driver_safety_hazards (expires_at);
