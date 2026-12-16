"""Command-line program of pv-insight: one subcommand per task."""

from __future__ import annotations

import argparse

from pv_insight import logger, probe, status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pv-insight", description="Tools for a home PV system")
    subcommands = parser.add_subparsers(dest="command", required=True)

    probe_parser = subcommands.add_parser(
        "probe", help="read known values from the inverter once (read-only)"
    )
    probe.add_arguments(probe_parser)
    probe_parser.set_defaults(run=probe.run)

    logger_parser = subcommands.add_parser(
        "logger", help="store measurements in the database until stopped (settings: .env.example)"
    )
    logger_parser.set_defaults(run=logger.run)

    status_parser = subcommands.add_parser(
        "status", help="show the latest stored row and gaps of the last 24 hours (database only)"
    )
    status.add_arguments(status_parser)
    status_parser.set_defaults(run=status.run)

    args = parser.parse_args(argv)
    code: int = args.run(args)
    return code
