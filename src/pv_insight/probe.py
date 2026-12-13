"""Read-only Modbus TCP probe for the Sungrow hybrid inverter.

Reads every value the logger will store once and prints it with its raw register words, to
check which registers the inverter answers and to compare the values with the manufacturer's
app. It only uses "read input registers" (function code 0x04) - it never writes anything.

Usage (Git Bash, venv active):
    pv-insight probe --host 192.0.2.10
"""

from __future__ import annotations

import argparse

from pymodbus.client import ModbusTcpClient

from pv_insight.reader import read_values
from pv_insight.registers import DEVICE_TYPE, MEASUREMENTS, SERIAL_NUMBER, decode


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--host", required=True, help="IP address of the inverter")
    parser.add_argument("--port", type=int, default=502, help="Modbus TCP port (default 502)")
    parser.add_argument("--device-id", type=int, default=1, help="Modbus unit/slave id (default 1)")
    parser.add_argument("--timeout", type=float, default=5.0, help="timeout in seconds")
    parser.add_argument(
        "--show-serial",
        action="store_true",
        help="also read and show the serial number (do not publish that output)",
    )


def run(args: argparse.Namespace) -> int:
    print(f"Connecting to {args.host}:{args.port} (device ID {args.device_id}) ...")
    client = ModbusTcpClient(args.host, port=args.port, timeout=args.timeout, retries=0)
    if not client.connect():
        print("ERROR: No TCP connection. Is the IP correct? Is Modbus TCP enabled on the inverter?")
        return 2

    print("TCP connection established. Reading registers (read-only) ...")
    print("Signs are shown as the inverter sends them.\n")
    specs = [DEVICE_TYPE, *MEASUREMENTS]
    try:
        readings = read_values(client, specs, args.device_id)
        if args.show_serial:
            # Read on its own, so that no other block ever contains the serial number.
            readings = read_values(client, [SERIAL_NUMBER], args.device_id) + readings
    finally:
        client.close()

    ok = 0
    for reading in readings:
        label = f"{reading.spec.name:<26} [{reading.spec.address}]"
        if reading.words is None:
            print(f"  {label:<35} no answer / not supported ({reading.error})")
            continue
        if not reading.spec.is_available(reading.words):
            print(f"  {label:<35} {'not available':<14} raw={reading.words}")
            continue
        print(f"  {label:<35} {decode(reading.spec, reading.words):<14} raw={reading.words}")
        ok += 1

    print(f"\n{ok} of {len(readings)} values read.")
    if ok == 0:
        print("Connected, but no answer: check the device ID (--device-id) or the port.")
        return 1
    return 0
