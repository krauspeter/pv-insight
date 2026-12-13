# 0002 – Store the time series in TimescaleDB

- **Status:** accepted
- **Date:** 2026-12-13

## Context

The collector reads the inverter every 30–60 s (ADR 0001). The values are needed by Grafana, by the
demo mode and later by the forecast. At one row per 30 s that is about one million rows per year, so
the amount of data does not limit the choice.

More important are the typical queries: hourly and daily values, gaps in the data, and joining PV
values with weather data. The database runs on the author's mini PC and in the demo stack, so it has
to start with Docker Compose and need little maintenance.

## Options

1. **TimescaleDB** – PostgreSQL with an extension for time series; plain SQL plus ready-made
   functions for time buckets, gap filling and continuously updated aggregates; but one more
   extension to understand and to update.
2. **PostgreSQL without an extension** – the simplest option and enough for this amount of data; but
   we would build gap filling and aggregates ourselves.
3. **InfluxDB** – made for time series and common around Home Assistant; but it has its own data
   model, and the query language changed between major versions.
4. **SQLite** – one file, no server; but Grafana needs an extra plugin, and several services writing
   at the same time are impractical.

## Decision

We choose **option 1**, because the time series functions save us code, not because of the amount of
data. The database runs in its own container and is not shared with other projects on the server.

## Consequences

- Collector, Grafana and forecast all use SQL.
- The data can move to plain PostgreSQL if needed, but queries that use TimescaleDB functions would
  have to be rewritten.
- Updates have two parts: the PostgreSQL version and the extension version.
- The recorded data cannot be collected again, so the database needs a backup.
