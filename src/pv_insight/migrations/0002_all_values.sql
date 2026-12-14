-- All values the inverter answers, and the raw register words of the cycle.
-- Rows from before this migration keep their values; the new columns are empty there.

ALTER TABLE measurements
    -- The inverted sign of the lowest 32-bit value does not fit into an integer.
    ALTER COLUMN grid_power_w TYPE bigint,
    ADD COLUMN mppt1_voltage_v             real,
    ADD COLUMN mppt1_current_a             real,
    ADD COLUMN mppt2_voltage_v             real,
    ADD COLUMN mppt2_current_a             real,
    ADD COLUMN battery_state_of_health_pct real,
    ADD COLUMN battery_temperature_c       real,
    ADD COLUMN operating_state             integer,
    ADD COLUMN power_flow_status           integer,
    ADD COLUMN pv_yield_today_kwh          real,
    ADD COLUMN pv_yield_total_kwh          double precision,
    ADD COLUMN grid_import_today_kwh       real,
    ADD COLUMN grid_import_total_kwh       double precision,
    ADD COLUMN feed_in_today_kwh           real,
    ADD COLUMN feed_in_total_kwh           double precision,
    ADD COLUMN battery_charge_today_kwh    real,
    ADD COLUMN battery_charge_total_kwh    double precision,
    ADD COLUMN battery_discharge_today_kwh real,
    ADD COLUMN battery_discharge_total_kwh double precision,
    ADD COLUMN raw_words                   jsonb;

COMMENT ON COLUMN measurements.raw_words IS
    'Register address -> words as sent by the inverter, low word first, e.g. {"13009": [2200, 0]}';
