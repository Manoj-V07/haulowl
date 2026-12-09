CREATE TABLE IF NOT EXISTS corridor_resources (
    resource_id TEXT PRIMARY KEY,
    location GEOGRAPHY(POINT, 4326) NOT NULL,
    specs JSONB NOT NULL,
    available BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE INDEX IF NOT EXISTS ix_corridor_resources_location
    ON corridor_resources USING GIST (location);
