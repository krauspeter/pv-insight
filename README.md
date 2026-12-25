# pv-insight

> Reads a home PV system, makes the data visible and — later — forecasts when running the big
> appliances pays off.

[![CI](https://github.com/krauspeter/pv-insight/actions/workflows/ci.yml/badge.svg)](https://github.com/krauspeter/pv-insight/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-blue)
![License](https://img.shields.io/badge/license-MIT-green)

**Status:** early. The Modbus connection to the inverter (Sungrow SH10T) is verified with a read-only
probe. The data logger stores all values and survives outages of the inverter and the database. It has
been running on the author's installation since December 2026; the acceptance of v0.1 is in progress.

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

## Installation

Logger and database run with Docker Compose on a computer that is always on, for example a mini PC.
You need:

- Docker with the Compose plugin on a 64-bit Intel or AMD computer
- a Sungrow hybrid inverter of the SH series that answers Modbus TCP on port 502 in the home network

**Known limits:** tested on one SH10T only. Other models of the SH series may lack some registers;
values that the inverter does not deliver stay empty.

Get the files and create your settings:

```bash
git clone https://github.com/krauspeter/pv-insight.git
cd pv-insight
cp .env.example .env
```

Set at least `INVERTER_HOST` and `DATABASE_PASSWORD` in `.env`:

| Setting | Meaning | Default |
| --- | --- | --- |
| `INVERTER_HOST` | Address of the inverter in the home network | required |
| `DATABASE_PASSWORD` | Password of the database, only letters and digits. Choose it before the first start | required |
| `MODBUS_PORT` | Modbus TCP port of the inverter | `502` |
| `MODBUS_DEVICE_ID` | Modbus device ID of the inverter | `1` |
| `POLL_INTERVAL_SECONDS` | Seconds between two measurements, at least 30 | `30` |
| `HEARTBEAT_URL` | URL for the [alert](#alert-when-no-data-arrives) | none |

`LATITUDE` and `LONGITUDE` are for the planned forecast and not used yet. `DATABASE_URL` is only for
running the logger [without Compose](#run-the-logger-without-compose).

Check the connection to the inverter. This reads all values once and stores nothing:

```bash
docker compose run --rm --no-deps logger probe --host 192.0.2.10
```

`192.0.2.10` is a placeholder for the inverter's address. If that works, start everything. The logger
waits for the database and creates its table on its own:

```bash
docker compose up -d
docker compose logs -f logger
```

If Docker cannot find the image of the logger, this version is not published yet. Build it yourself:
`docker build -t ghcr.io/krauspeter/pv-insight:0.1.0 .`

Every 30 seconds there is a new row. `status` shows the latest one, how many rows the last 24 hours
have and the longest gap between them. It reads only the database, never the inverter:

```bash
docker compose exec logger pv-insight status --follow
```

`--follow` shows it again every 30 seconds until Ctrl+C; without it, the command shows it once and
ends with exit code 1 if there is no row from the last 2 minutes. For all columns, ask the database
directly:

```bash
docker compose exec database psql -U pv_insight -c "SELECT time, pv_power_w, house_consumption_w, grid_power_w, battery_power_w FROM measurements ORDER BY time DESC LIMIT 5"
```

The table also has the MPPT values, battery state, energy counters and the raw register words.

Positive power supplies the house: grid import and battery discharge are positive, feed-in and
charging are negative. This has been checked on the real inverter.

If the inverter or the database is gone for a while, the logger continues on its own afterwards.
Measurements taken without a database stay in memory for up to 24 hours and are written later; they
are lost if the logger itself ends before that. After a crash or a restart of the computer, both
start again on their own.

`docker compose stop` finishes the current cycle first. This can take up to a minute if neither the
inverter nor the database answers, so `compose.yaml` sets a longer `stop_grace_period`.

### Update

Make a [backup](docs/backup.md) first. `compose.yaml` contains the version of the logger, and the
logger applies changes to the database schema when it starts.

```bash
git pull
docker compose up -d
docker compose exec database psql -X -U pv_insight -c "ALTER EXTENSION timescaledb UPDATE"
```

The last command is needed if the update contains a new version of TimescaleDB, and changes nothing
otherwise.

### Backup

The measurements cannot be collected again. [docs/backup.md](docs/backup.md) describes how to dump and
restore the database.

### Alert when no data arrives

The logger can tell a monitoring service that measurements are being stored. If it goes silent, the
service raises the alert. This covers the inverter and the database, but also the whole server and the
internet connection. Without `HEARTBEAT_URL` nothing is sent. The call contains no measurements; the
service only sees when it arrives and from which internet address.

With [healthchecks.io](https://healthchecks.io):

1. Create a check with a simple schedule: period 5 minutes, grace time 10 minutes.
2. Choose how you want to be notified, for example by email or as a push message.
3. Set its ping URL as `HEARTBEAT_URL` in `.env` and run `docker compose up -d` again. Treat the URL like a password.
4. Wait until the check is shown as "up" after the first stored row. A check that has never been
   called does not raise an alert, and healthchecks.io does not report a mistyped URL as an error.
5. Test it once: stop the logger and wait for the alert.

The logger calls the URL about every 5 minutes, right after storing a row. The alert comes 15 minutes
after the last call, so about 10 to 15 minutes after the last row. Set `POLL_INTERVAL_SECONDS` to more
than a few minutes only together with a longer period.

## Probe without Docker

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

## Development

The database tests need Docker and are skipped without it.

```bash
pip install pre-commit && pre-commit install
pre-commit run --all-files
pytest   # also builds the image and starts the whole stack
```

### Run the logger without Compose

Start a database:

```bash
docker run -d --name pv-insight-db -p 127.0.0.1:5432:5432 \
  -e POSTGRES_USER=pv_insight -e POSTGRES_PASSWORD=change-me -e POSTGRES_DB=pv_insight \
  timescale/timescaledb:2.32.3-pg17
```

Copy `.env.example` to `.env`, fill in the inverter's address and start the logger. Ctrl+C stops it.

```bash
set -a; source .env; set +a
pv-insight logger
```

### Release

1. Set the new version in `pyproject.toml` and `compose.yaml` with a pull request; a test checks that
   they match.
2. After the merge, tag the commit on `main`:

   ```bash
   git tag v0.1.0
   git push origin v0.1.0
   ```

The tag runs all checks and publishes the image `ghcr.io/krauspeter/pv-insight:0.1.0`. GitHub makes a
new package private, so set its visibility to public once, after the very first release.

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

The author's instance runs on [`heimserver`](https://github.com/krauspeter/heimserver), a mini PC
with Docker, Mosquitto and Home Assistant.

## License

[MIT](LICENSE)
