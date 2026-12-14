# CLAUDE.md

Guidance for Claude Code when working in this repository.

## Project

`pv-insight` reads a Sungrow hybrid inverter via Modbus TCP, stores the values as time series, shows
them in Grafana and, later, forecasts the PV surplus from weather data. Results leave the project via
MQTT and as a Home Assistant package; it does not send notifications to phones itself. In production
it runs on the platform in the `heimserver` repo. See `README.md`, `docs/adr/`
and `docs/roadmap.md` (current state, next steps, open questions).

Peter, the author, is an experienced embedded developer (C/C++) learning Python backends and ML.
Explain new concepts briefly in German, so that Peter can explain them in interviews. Repo content
(code, ADRs, README, commits) is English.

## Layout

- `src/pv_insight/` – the Python package; `cli.py` is the command-line program with one subcommand
  per task, e.g. `pv-insight probe`; `registers.py` is the only place that defines registers
- `tests/` – tests for the package; `simulated_inverter.py` is a Modbus TCP server for tests.
  Database tests start TimescaleDB in Docker; without Docker they are skipped, in CI they fail.
  `pytest -m "not compose"` leaves out the slow test of the whole stack, as the pre-commit hook does
- `src/pv_insight/migrations/` – numbered SQL scripts; never change a released one, add a new one
- `ml/`, `demo/`, `dashboards/` – planned, see the README in each folder
- `docs/adr/` – decisions
- `docs/roadmap.md` – state and next steps; update it after every finished step
- `Dockerfile`, `compose.yaml` – image and example setup for users; `tests/test_compose.py` starts them
- `docs/backup.md` – dump and restore; a test runs the commands in its `bash` blocks
- `docs/registers.md` – what is known about the inverter's registers

## Commands

Windows + Git Bash. Activate the venv first: `source .venv/Scripts/activate`

```bash
pip install -e ".[dev]"
ruff check . && ruff format --check .
mypy src
pytest
pre-commit run --all-files
```

Local Python is 3.14, CI uses 3.12. Give Peter one command per code block and say clearly which
commands run on the PC and which on the server.

## Rules

- Small steps, each with tests. CI must stay green.
- Type hints everywhere (`mypy --strict`).
- Never commit secrets; config via `.env`, document new keys in `.env.example`.
- No personal data or device data in code, tests or demo data: no serial numbers, MAC addresses, real
  IP addresses, postal codes or coordinates. Use placeholders (e.g. `192.0.2.10`).
- Private notes (`*-projektstand.md`) are git-ignored. Never copy device or location data from them.
- Inverter access is **read-only** (ADR 0001) unless explicitly decided otherwise in an ADR. Poll
  sparingly, never switch port 502 off, and leave port 516 and the installer's gateway alone.
- Topics listed as open in `docs/roadmap.md` are Peter's decision: ask, do not decide.
- Say openly what could not be checked.
- Commit messages: Conventional Commits (`feat:`, `fix:`, `docs:`, `ci:`, `chore:`, `test:`).

## Agent skills

### Issue tracker

Specs and tickets live in GitHub Issues of `krauspeter/pv-insight`. See `docs/agents/issue-tracker.md`.

### Triage labels

The five default labels, unchanged. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `CONTEXT.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
