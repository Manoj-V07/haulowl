CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE IF NOT EXISTS phase1_temperatures (
    vehicle_id TEXT NOT NULL,
    profile_id TEXT NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    temp_c DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (vehicle_id, profile_id, observed_at)
);

SELECT create_hypertable('phase1_temperatures', 'observed_at', if_not_exists => TRUE);
