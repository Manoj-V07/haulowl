CREATE TABLE IF NOT EXISTS driver_corridor_pois (
    poi_id text PRIMARY KEY,
    location geography(Point, 4326) NOT NULL,
    specs jsonb NOT NULL,
    CHECK (specs ? 'poi_id' AND specs->>'poi_id' = poi_id),
    CHECK (specs ? 'kind' AND specs->>'kind' IN ('energy', 'dining', 'parking'))
);

CREATE INDEX IF NOT EXISTS driver_corridor_pois_location_idx
    ON driver_corridor_pois USING gist (location);
