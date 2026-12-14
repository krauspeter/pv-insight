# pv-insight

> Reads a home PV system, makes the data visible and — later — forecasts when running the big
> appliances pays off.

[![CI](https://github.com/krauspeter/pv-insight/actions/workflows/ci.yml/badge.svg)](https://github.com/krauspeter/pv-insight/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-blue)
![License](https://img.shields.io/badge/license-MIT-green)

**Status:** early. The Modbus connection to the inverter (Sungrow SH10T) is verified with a read-only
probe. The data logger stores all values and survives outages of the inverter and the database; the
container image is still missing.

## The problem

A PV system with battery storage produces more energy on good days than the house uses. The surplus is
fed into the grid at a low tariff, because nobody knows when the washing machine, the dishwasher or
the dryer should run.

## What it does

Modbus collector → time series → dashboard → forecast → recommendation via MQTT.

The project delivers data and recommendations. Notifications on the phone are the job of Home
Assistant, which runs on the platform [`heimserver`](https://github.com/krauspeter/heimserver).

## Features

| Version | Feature | Status |
| --- | --- | --- |
| – | Read-only Modbus TCP probe | ✅ done |
| v0.1 | Data logger (every 30 s) | 🚧 in progress |
| v0.2 | Grafana dashboards: right now, energy balance, surplus heatmap | ⏳ planned |
| v0.3 | Demo mode without an inverter | ⏳ planned |
| v0.4 | Surplus forecast from weather data, simple baseline | ⏳ planned |
| v0.5 | Recommendation via MQTT and Home Assistant package | ⏳ planned |
| v1.0 | ML forecast that beats the baseline | ⏳ planned |

Details and decisions: [roadmap](docs/roadmap.md).

## Architecture

Target picture; today the part from the inverter to the database exists.

```
 inverter ──Modbus TCP──► collector ──► database ──► Grafana
            (read-only)                    │
                                           ▼
 weather API ───────────────────────► ML forecast ──► recommendation
                                                           │ MQTT
                                                           ▼
                                           Home Assistant (repo heimserver)
```

Decisions are documented as [Architecture Decision Records](docs/adr/). Next steps and open questions
are in the [roadmap](docs/roadmap.md), the state of the Modbus values in
[registers.md](docs/registers.md).

## Demo mode

Coming soon: a Compose stack that starts without a real inverter and shows an example year.

## Quick start (probe)

Python 3.12 or newer, in the same network as the inverter:

```bash
python -m venv .venv
source .venv/bin/activate   # Windows, Git Bash: source .venv/Scripts/activate
pip install -e ".[dev]"
pv-insight probe --host 192.0.2.10
```

`192.0.2.10` is a placeholder for the inverter's address. The probe shows every value that the
logger stores with its raw register words. It reads the serial number only with `--show-serial`; do not
publish that output.

## Quick start (logger)

The logger is still in development; a ready-made Compose setup follows with v0.1. Start a database
(needs Docker):

```bash
docker run -d --name pv-insight-db -p 127.0.0.1:5432:5432 \
  -e POSTGRES_USER=pv_insight -e POSTGRES_PASSWORD=change-me -e POSTGRES_DB=pv_insight \
  timescale/timescaledb:2.32.3-pg17
```

Copy `.env.example` to `.env`, fill in the inverter's address and start the logger. It creates its
table on its own:

```bash
set -a; source .env; set +a
pv-insight logger
```

Every 30 seconds there is a new row:

```bash
docker exec pv-insight-db psql -U pv_insight -c "SELECT time, pv_power_w, house_consumption_w, grid_power_w, battery_power_w FROM measurements ORDER BY time DESC LIMIT 5"
```

The table also has the MPPT values, battery state, energy counters and the raw register words.

Stop the logger with Ctrl+C; it finishes the current cycle first. If the inverter or the database is
gone for a while, the logger continues on its own afterwards. Measurements taken without a database
stay in memory for up to 24 hours and are written later; they are lost if the logger itself ends
before that. The database has to be there when the logger starts.

Stopping can take up to a minute if neither the inverter nor the database answers. `docker stop`
waits only 10 seconds by default, so a container needs a longer `stop_grace_period`.

Positive power supplies the house: grid import and battery discharge are positive, feed-in and
charging are negative. On the real inverter, only the sign of grid import has been confirmed
so far.

## Development

The database tests need Docker and are skipped without it.

```bash
pip install pre-commit && pre-commit install
pre-commit run --all-files
```

## Privacy

- The repo contains no serial numbers, MAC addresses, real IP addresses, postal codes or coordinates.
  `.env.example` only has placeholders.
- The planned demo data uses real PV production with shifted dates ("example year"). The household
  consumption is synthetic, so it does not show when somebody is at home.

## Safety

- The inverter is only read, never written ([ADR 0001](docs/adr/0001-modbus-read-only.md)).
- Modbus TCP is unencrypted: use it only in the home network and never forward the port to the
  internet.

## In production

The author's instance will run on [`heimserver`](https://github.com/krauspeter/heimserver), a mini PC
with Docker, Mosquitto and Home Assistant.

## License

[MIT](LICENSE)
