"""Simulated inverter: a real Modbus TCP server, for tests only."""

from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass
from types import TracebackType
from typing import Self, cast

from pymodbus.constants import ExcCodes
from pymodbus.pdu import ModbusPDU
from pymodbus.server import ModbusTcpServer
from pymodbus.simulator import DataType, SimData, SimDevice

from pv_insight.registers import MEASUREMENTS, SERIAL_NUMBER

FIRST_ADDRESS = 4989
LAST_ADDRESS = 13100
DEVICE_ID = 1
FAKE_SERIAL = "FAKE-SERIAL"

# A different value for every measurement, including negative ones.
EXAMPLE_WORDS = {
    "mppt1_voltage_v": [4001],
    "mppt1_current_a": [52],
    "mppt2_voltage_v": [3999],
    "mppt2_current_a": [48],
    "pv_power_w": [0x1170, 0x0001],  # low word first: 0x00011170
    "battery_power_w": [0xFA24, 0xFFFF],
    "operating_state": [64],
    "power_flow_status": [13],
    "pv_yield_today_kwh": [123],
    "pv_yield_total_kwh": [0xFFFF, 0x0FFF],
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
    "feed_in_today_kwh": [65],
    "feed_in_total_kwh": [0x0004, 0x0001],
}


@dataclass(frozen=True)
class Request:
    function_code: int
    address: int
    count: int


class SimulatedInverter:
    """Answers every register with zero unless told otherwise, and records all requests.

    Use it as a context manager. Values are raw register words, so that a test states
    exactly what the inverter sends. Addresses come from the register definition.
    """

    def __init__(
        self,
        words: dict[str, list[int]] | None = None,
        unanswered: set[str] | None = None,
        unknown_addresses: set[int] | None = None,
        refusal: ExcCodes = ExcCodes.ILLEGAL_ADDRESS,
        answer_delay_s: float = 0,
        short_answers: bool = False,
        host: str = "127.0.0.1",
        port: int = 0,
    ) -> None:
        """`words` and `unanswered` use the column names of the register definition.

        `unknown_addresses` are refused as well; use it for registers between the values.
        With `short_answers` the last register of every answer is missing.
        """
        self._refusal = refusal
        self._answer_delay_s = answer_delay_s
        self.short_answers = short_answers
        self._parallel_requests = 0
        self.max_parallel_requests = 0
        self.host = host
        self.port = port  # 0: a free one, known once the server is running
        self.requests: list[Request] = []

        specs = {spec.column: spec for spec in MEASUREMENTS}
        self._memory = [0] * (LAST_ADDRESS - FIRST_ADDRESS + 1)
        serial = FAKE_SERIAL.encode().ljust(2 * SERIAL_NUMBER.count, b"\0")
        self._store(
            SERIAL_NUMBER.address,
            [int.from_bytes(serial[i : i + 2], "big") for i in range(0, len(serial), 2)],
        )
        for column, values in (words or {}).items():
            assert len(values) == specs[column].count, f"wrong number of words for {column}"
            self._store(specs[column].address, values)
        self._unanswered = {
            address
            for column in unanswered or set()
            for address in range(specs[column].address, specs[column].address + specs[column].count)
        }
        self._unanswered |= unknown_addresses or set()

        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)

    def __enter__(self) -> Self:
        self._thread.start()
        self.switch_on()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.switch_off()
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(5)
        self._loop.close()

    def switch_on(self) -> None:
        """Start to accept connections, after `switch_off` on the same port as before."""
        self._server = asyncio.run_coroutine_threadsafe(self._start(), self._loop).result(5)

    def switch_off(self) -> None:
        """Refuse connections and close the open ones, like an inverter without network."""
        asyncio.run_coroutine_threadsafe(self._server.shutdown(), self._loop).result(5)

    def _store(self, address: int, words: list[int]) -> None:
        start = address - FIRST_ADDRESS
        self._memory[start : start + len(words)] = words

    async def _start(self) -> ModbusTcpServer:
        registers = SimData(FIRST_ADDRESS, values=self._memory, datatype=DataType.REGISTERS)
        server = ModbusTcpServer(
            SimDevice(DEVICE_ID, simdata=registers, action=self._before_answer),
            address=(self.host, self.port),
            ignore_missing_devices=True,  # a wrong device ID gets silence, not an error
            trace_pdu=self._record,
        )
        await server.serve_forever(background=True)
        listener = cast(asyncio.Server, server.transport)
        self.port = listener.sockets[0].getsockname()[1]
        return server

    def _record(self, sending: bool, pdu: ModbusPDU) -> ModbusPDU:
        if not sending:
            self.requests.append(Request(pdu.function_code, pdu.address, pdu.count))
        elif self.short_answers:
            pdu.registers = pdu.registers[:-1]
        return pdu

    async def _before_answer(
        self,
        function_code: int,
        start_address: int,
        address: int,
        count: int,
        registers: list[int],
        new_values: list[int] | list[bool] | None,
    ) -> ExcCodes | None:
        self._parallel_requests += 1
        self.max_parallel_requests = max(self.max_parallel_requests, self._parallel_requests)
        await asyncio.sleep(self._answer_delay_s)
        self._parallel_requests -= 1
        if self._unanswered.isdisjoint(range(address, address + count)):
            return None
        return self._refusal


if __name__ == "__main__":  # in a container, see compose.test.yaml
    with SimulatedInverter(EXAMPLE_WORDS, host="0.0.0.0", port=502):
        threading.Event().wait()
