import socket
import struct
import sys
import threading

import pytest
from pymodbus.constants import ExcCodes
from simulated_inverter import SimulatedInverter

from pv_insight.cli import main

# struct linger has two shorts on Windows and two ints elsewhere.
LINGER_FORMAT = "hh" if sys.platform == "win32" else "ii"


def run_probe(inverter: SimulatedInverter, *options: str) -> int:
    return main(["probe", "--host", inverter.host, "--port", str(inverter.port), *options])


def line_for(output: str, address: int) -> str:
    """The output line of one value, with runs of spaces collapsed."""
    (line,) = [line for line in output.splitlines() if f"[{address}]" in line]
    return " ".join(line.split())


def test_probe_shows_converted_values_and_raw_words(capsys: pytest.CaptureFixture[str]) -> None:
    words = {
        "mppt1_voltage_v": [4001],
        "mppt1_current_a": [52],
        "mppt2_voltage_v": [3999],
        "mppt2_current_a": [48],
        "pv_power_w": [0x1170, 0x0001],  # low word first: 0x00011170
        "battery_power_w": [0xFA24, 0xFFFF],
        "operating_state": [64],
        "power_flow_status": [13],
        "pv_yield_today_kwh": [123],
        "pv_yield_total_kwh": [0x86A0, 0x0001],
        "house_consumption_w": [0xFFF6, 0xFFFF],
        "grid_power_w": [0xFF38, 0xFFFF],
        "battery_charge_level_pct": [875],
        "battery_state_of_health_pct": [990],
        "battery_temperature_c": [0xFFDD],
        "battery_discharge_today_kwh": [31],
        "battery_discharge_total_kwh": [0x0001, 0x0001],
        "grid_import_today_kwh": [42],
        "grid_import_total_kwh": [0x0002, 0x0001],
        "battery_charge_today_kwh": [53],
        "battery_charge_total_kwh": [0x0003, 0x0001],
        "feed_in_today_kwh": [64],
        "feed_in_total_kwh": [0x0004, 0x0001],
    }
    with SimulatedInverter(words) as inverter:
        code = run_probe(inverter)

    output = capsys.readouterr().out
    assert code == 0
    assert [" ".join(line.split()) for line in output.splitlines() if "raw=" in line] == [
        "Device type code [4999] 0 raw=[0]",
        "MPPT 1 voltage [5010] 400.1 V raw=[4001]",
        "MPPT 1 current [5011] 5.2 A raw=[52]",
        "MPPT 2 voltage [5012] 399.9 V raw=[3999]",
        "MPPT 2 current [5013] 4.8 A raw=[48]",
        "PV power (DC, total) [5016] 70000 W raw=[4464, 1]",
        "Battery power [5213] -1500 W raw=[64036, 65535]",
        "Operating state (code) [12999] 64 raw=[64]",
        "Power flow status (bits) [13000] 13 raw=[13]",
        "PV yield today [13001] 12.3 kWh raw=[123]",
        "PV yield total [13002] 10000.0 kWh raw=[34464, 1]",
        "House consumption [13007] -10 W raw=[65526, 65535]",
        "Grid power [13009] 200 W raw=[65336, 65535]",  # the inverter sends import as negative
        "Battery charge level [13022] 87.5 % raw=[875]",
        "Battery state of health [13023] 99.0 % raw=[990]",
        "Battery temperature [13024] -3.5 °C raw=[65501]",
        "Battery discharge today [13025] 3.1 kWh raw=[31]",
        "Battery discharge total [13026] 6553.7 kWh raw=[1, 1]",
        "Grid import today [13035] 4.2 kWh raw=[42]",
        "Grid import total [13036] 6553.8 kWh raw=[2, 1]",
        "Battery charge today [13039] 5.3 kWh raw=[53]",
        "Battery charge total [13040] 6553.9 kWh raw=[3, 1]",
        "Feed-in today [13044] 6.4 kWh raw=[64]",
        "Feed-in total [13045] 6554.0 kWh raw=[4, 1]",
    ]


def test_probe_reads_neighbouring_registers_in_a_few_blocks() -> None:
    with SimulatedInverter() as inverter:
        run_probe(inverter)

    assert [(request.address, request.count) for request in inverter.requests] == [
        (4999, 19),  # device type to PV power
        (5213, 2),  # battery power
        (12999, 48),  # operating state to total feed-in
    ]


def test_unanswered_register_is_shown_and_does_not_hide_its_neighbours(
    capsys: pytest.CaptureFixture[str],
) -> None:
    words = {"battery_charge_level_pct": [875], "battery_temperature_c": [215]}
    with SimulatedInverter(words, unanswered={"battery_state_of_health_pct"}) as inverter:
        code = run_probe(inverter)

    output = capsys.readouterr().out
    assert code == 0
    assert line_for(output, 13023).startswith("Battery state of health [13023] no answer")
    assert line_for(output, 13022) == "Battery charge level [13022] 87.5 % raw=[875]"
    assert line_for(output, 13024) == "Battery temperature [13024] 21.5 °C raw=[215]"
    assert "23 of 24 values read." in output


def test_serial_number_is_neither_requested_nor_shown_by_default(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with SimulatedInverter() as inverter:
        run_probe(inverter)

    assert all(request.address > 4998 for request in inverter.requests)
    output = capsys.readouterr().out
    assert "FAKE-SERIAL" not in output
    assert "Serial number" not in output


def test_serial_number_is_shown_on_request(capsys: pytest.CaptureFixture[str]) -> None:
    with SimulatedInverter() as inverter:
        run_probe(inverter, "--show-serial")

    assert "FAKE-SERIAL" in line_for(capsys.readouterr().out, 4989)


def test_probe_only_uses_read_input_registers() -> None:
    # One unanswered register, so that the single reads after a refused block are covered too.
    with SimulatedInverter(unanswered={"battery_temperature_c"}) as inverter:
        run_probe(inverter, "--show-serial")

    assert {request.function_code for request in inverter.requests} == {0x04}


def test_silent_inverter_is_reported(capsys: pytest.CaptureFixture[str]) -> None:
    with SimulatedInverter() as inverter:
        code = run_probe(inverter, "--device-id", "2", "--timeout", "0.1")

    assert code == 1
    assert "0 of 24 values read." in capsys.readouterr().out
    assert len(inverter.requests) == 3  # one per block, no retries


def test_marker_for_an_unavailable_value_is_not_shown_as_a_measurement(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with SimulatedInverter({"house_consumption_w": [0xFFFF, 0x7FFF]}) as inverter:
        run_probe(inverter)

    output = capsys.readouterr().out
    assert line_for(output, 13007) == "House consumption [13007] not available raw=[65535, 32767]"
    assert "23 of 24 values read." in output


def test_refused_block_is_reported(
    capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    # 13015 lies between two values, so no single value would explain the extra requests.
    with SimulatedInverter(unknown_addresses={13015}) as inverter:
        run_probe(inverter)

    assert "24 of 24 values read." in capsys.readouterr().out
    assert "refused registers 12999-13046" in caplog.text


def test_busy_inverter_gets_no_extra_requests() -> None:
    with SimulatedInverter(unknown_addresses={13015}, refusal=ExcCodes.DEVICE_BUSY) as inverter:
        run_probe(inverter)

    assert len(inverter.requests) == 3


def test_reset_connection_does_not_stop_the_probe(capsys: pytest.CaptureFixture[str]) -> None:
    def reset_every_connection(listener: socket.socket) -> None:
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:
                return  # listener closed, the test is over
            with connection:
                connection.recv(1024)
                # Linger time 0: close() sends a reset instead of a normal end.
                connection.setsockopt(
                    socket.SOL_SOCKET, socket.SO_LINGER, struct.pack(LINGER_FORMAT, 1, 0)
                )

    with socket.create_server(("127.0.0.1", 0)) as listener:
        threading.Thread(target=reset_every_connection, args=(listener,), daemon=True).start()
        port = listener.getsockname()[1]
        code = main(["probe", "--host", "127.0.0.1", "--port", str(port), "--timeout", "1"])

    assert code == 1
    assert "0 of 24 values read." in capsys.readouterr().out
