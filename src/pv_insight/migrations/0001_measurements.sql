-- One row per cycle. Empty means "not measured", never zero.
-- Positive power supplies the house: grid import and battery discharge (see CONTEXT.md).

CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE measurements (
    time                     timestamptz PRIMARY KEY,
    pv_power_w               bigint, -- the inverter sends an unsigned 32-bit value
    house_consumption_w      integer,
    grid_power_w             integer,
    battery_power_w          integer,
    battery_charge_level_pct real
);

-- About 86,000 rows per chunk at one row every 30 s.
SELECT create_hypertable('measurements', by_range('time', INTERVAL '30 days'));
