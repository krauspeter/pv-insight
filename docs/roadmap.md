# Roadmap

As of 2026-12-13. Update this file after every finished step.

## Goal

Read the inverter, store the values as time series, show them in Grafana and forecast from weather
data when running big appliances pays off ("Tomorrow from 11 am the washing machine pays off"). The
recommendation goes to Home Assistant via MQTT; this project does not send anything to phones itself.

## Decided

| Topic | Decision |
| --- | --- |
| Repo | Own public repo, split from [`heimserver`](https://github.com/krauspeter/heimserver) on 2026-12-13 with the history of `collector/` |
| Inverter access | Read-only ([ADR 0001](adr/0001-modbus-read-only.md)) |
| Demo mode | Own Compose stack that runs without an inverter |
| Demo data | Real PV production with shifted dates ("example year"), synthetic consumption |
| Privacy | No serial numbers, MAC addresses, real IP addresses, postal codes or coordinates in the repo |
| Deploy | CI builds an image and pushes it to GHCR; `heimserver` uses it with a fixed version |
| Home Assistant | The package is written here and copied to `heimserver`, the same way as AquaPilot |
| Operation | Collector, database and Grafana run on the home server; ML training runs on a separate PC that is woken via Wake-on-LAN |

## Next steps

1. ~~Set up the repo, CI green~~ (2026-12-13)
2. Choose the database and write an ADR
3. Logger (every 30–60 s, read-only) as a container, with Dockerfile and GHCR workflow
4. Add it to `heimserver` and start it there – from then on training data is collected
5. Clarify the open questions in [registers.md](registers.md) with daytime values and the manual
6. Grafana dashboards, demo data, demo mode
7. From about March 2027: weather history (Open-Meteo), a simple baseline model, then the ML model

Steps 2 to 4 come first on purpose: every day without the logger is missing in the training data.

## Open questions

- Database: TimescaleDB, InfluxDB or SQLite; schema and sampling rate
- MQTT topics and Home Assistant discovery
- Release and version scheme of the images
- Package structure: keep `collector/` as its own package or move it into a package `pv_insight`
- How the demo data is generated
- Usable capacity of the battery storage (needed for the forecast)
