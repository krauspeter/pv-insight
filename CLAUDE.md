# CLAUDE.md

Guidance for Claude Code when working in this repository.

## Project

`pv-insight` reads a Sungrow hybrid inverter via Modbus TCP, stores the values as time series, shows
them in Grafana and, later, forecasts the PV surplus from weather data. Results leave the project via
MQTT and as a Home Assistant package; it does not send notifications to phones itself. In production
it runs on the platform in the `heimserver` repo. See `README.md` and `docs/adr/`.

Peter, the author, is an experienced embedded developer (C/C++) learning Python backends and ML.
Explain new concepts briefly in German, so that Peter can explain them in interviews. Repo content
(code, ADRs, README, commits) is English.

## Layout

- `collector/` – Modbus collector (own Python package)
- `ml/`, `demo/`, `dashboards/` – planned, see the README in each folder
- `docs/adr/` – decisions

## Commands

Windows + Git Bash. Activate the venv first: `source .venv/Scripts/activate`

```bash
pip install -e "collector[dev]"
ruff check . && ruff format --check .
mypy collector/src
pytest
pre-commit run --all-files
```

## Rules

- Small steps, each with tests. CI must stay green.
- Type hints everywhere (`mypy --strict`).
- Never commit secrets; config via `.env`, document new keys in `.env.example`.
- No personal data or device data in code, tests or demo data: no serial numbers, MAC addresses, real
  IP addresses, postal codes or coordinates. Use placeholders (e.g. `192.0.2.10`).
- Inverter access is **read-only** (ADR 0001) unless explicitly decided otherwise in an ADR.
- Commit messages: Conventional Commits (`feat:`, `fix:`, `docs:`, `ci:`, `chore:`, `test:`).
