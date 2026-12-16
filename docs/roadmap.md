# Roadmap

As of 2026-12-16. Update this file after every finished step.

## Goal

Read the inverter, store the values as time series, show them in Grafana and forecast from weather
data when running big appliances pays off ("Tomorrow from 11 am to 2 pm there is surplus"). The
recommendation goes to Home Assistant via MQTT; this project does not send recommendations to phones
itself.

This is a portfolio project first: others should understand it and start it quickly. The author's own
installation shows that it works in real life. Terms such as surplus and surplus window are defined in
[CONTEXT.md](../CONTEXT.md).

## Milestones

| Version | Content | Done when |
| --- | --- | --- |
| **v0.1** Logger | Broad set of values every 30 s, TimescaleDB, simulated inverter for tests, alert on outage, backup. Spec: [#3](https://github.com/krauspeter/pv-insight/issues/3) | One week without a gap over 15 minutes, daily energy matches the inverter's counters, signs checked on the inverter, a backup restored once |
| **v0.2** Dashboards | "Right now", energy balance (self-consumption, self-sufficiency), surplus heatmap | All three load automatically from the repo |
| **v0.3** Demo mode | Example year plus simulated inverter | Starts with one `docker compose up`, without an inverter |
| **v0.4** Baseline forecast | PV production, house consumption and battery in three steps, without ML | Surplus windows for tomorrow exist; error and hit rate are measured |
| **v0.5** Home Assistant | Recommendation and live values via MQTT, Home Assistant package | The recommendation arrives in Home Assistant |
| **v1.0** ML forecast | Gradient boosting for the PV production step | Error (MAE) at least 10 % lower than the baseline, hit rate of the windows not worse |

The logger comes first on purpose: every day without it is missing in the data.

## Decided

| Topic | Decision |
| --- | --- |
| Repo | Own public repo, split from [`heimserver`](https://github.com/krauspeter/heimserver) on 2026-12-13 with the history of `collector/` |
| Inverter access | Read-only ([ADR 0001](adr/0001-modbus-read-only.md)) |
| Database | TimescaleDB ([ADR 0002](adr/0002-timescaledb.md)); one row per cycle, one column per value plus the raw register words, UTC, missing values stay empty |
| Sampling | Every 30 s, configurable; raw measurements are kept without a time limit |
| Signs | Positive means "supplies the house" (grid import, battery discharge), see [CONTEXT.md](../CONTEXT.md) |
| Package | One Python package `pv_insight` with subcommands; ML libraries as an optional extra |
| Backup | Same pattern as TopStack: nightly dump, encrypted copy outside the house; scripts live in `heimserver` |
| Monitoring | Heartbeat to healthchecks.io, alert after 15 minutes without a measurement |
| Demo mode | Own Compose stack that runs without an inverter; preloaded example year, then live values from the simulated inverter |
| Demo data | Real PV production with shifted dates, averaged to 15 minutes and shifted slightly in time, because the exact curve hints at the location. Consumption is synthetic; battery and grid are recalculated |
| Surplus window | At least 2 kW for 2 hours, configurable |
| Recommendation | Calculated at 19:00 for the next day, updated at 07:00. Windows only, no planning per appliance |
| Evaluation | Tested on later days the model has not seen, with the weather forecast of that time |
| Weather | Open-Meteo; the location is rounded to about 10 km and only set in `.env` |
| Training | By hand on a separate PC; the model is trained on private data and stays out of the repo |
| Home Assistant | Entities via MQTT discovery; the package is written here and copied to `heimserver`, the same way as AquaPilot. The family starts with v0.5 and sees plain words, no numbers or charts |
| Language | Code, output and dashboards English; Home Assistant texts German |
| Releases | One Git tag per version; CI builds the image and pushes it to GHCR; `heimserver` uses it with a fixed version |
| Operation | Logger, database and Grafana run in the Compose stack of `heimserver`; Grafana with login, only in the home network |
| Privacy | No serial numbers, MAC addresses, real IP addresses, postal codes or coordinates in the repo |

Not planned: writing to the inverter, electricity prices, an own app.

## Next steps

Done for v0.1: the image `v0.1.0` is published; logger, database and a nightly local dump are part of
the stack of `heimserver` ([#13](https://github.com/krauspeter/pv-insight/issues/13)); an encrypted
copy of the backup goes to Cloudflare R2 ([#15](https://github.com/krauspeter/pv-insight/issues/15)).

1. Start logger and database on the home server
   ([#14](https://github.com/krauspeter/pv-insight/issues/14)): from then on, real data is collected
2. Acceptance of v0.1 ([#16](https://github.com/krauspeter/pv-insight/issues/16)): one week without a
   gap over 15 minutes, compare the daily energy with the inverter's counters, check the signs,
   restore a backup once

`pv-insight status` shows the latest row and the longest gap of the last 24 hours, to watch the
logger during that week. It came after `v0.1.0`, so on the server it needs a newer image first.

## Open questions

- v0.1: the signs of battery power and of grid power while feeding in ([registers.md](registers.md))
- v0.3: format, resolution and period of the historical data from the manufacturer's portal
- v0.3: usable capacity and maximum charging power of the battery storage
- v0.4: whether Open-Meteo offers archived forecasts for the period we need
