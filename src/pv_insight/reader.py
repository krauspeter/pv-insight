"""Read values from the inverter in a few blocks (read-only, see ADR 0001)."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass

from pymodbus.client import ModbusTcpClient
from pymodbus.constants import ExcCodes
from pymodbus.exceptions import ModbusException

from pv_insight.registers import RegisterSpec, to_value

logger = logging.getLogger(__name__)

MAX_BLOCK_SIZE = 125  # Modbus limit for one request
# Reading up to this many unneeded registers is cheaper than another request.
MAX_GAP = 16


@dataclass(frozen=True)
class Reading:
    """Raw register words of one value, or the reason why there are none."""

    spec: RegisterSpec
    words: list[int] | None
    error: str = ""

    @property
    def value(self) -> float | None:
        """Converted value; `None` if there is no answer or the inverter has no value."""
        return None if self.words is None else to_value(self.spec, self.words)


def group_into_blocks(specs: Sequence[RegisterSpec]) -> list[list[RegisterSpec]]:
    """Put values whose registers are close together into the same block."""
    blocks: list[list[RegisterSpec]] = []
    for spec in sorted(specs, key=lambda spec: spec.address):
        if blocks:
            first, last = blocks[-1][0], blocks[-1][-1]
            gap = spec.address - (last.address + last.count)
            size = spec.address + spec.count - first.address
            if gap <= MAX_GAP and size <= MAX_BLOCK_SIZE:
                blocks[-1].append(spec)
                continue
        blocks.append([spec])
    return blocks


def read_values(
    client: ModbusTcpClient,
    specs: Sequence[RegisterSpec],
    device_id: int,
    *,
    split_refused: bool,
) -> list[Reading]:
    """Read all values once, sorted by address.

    The inverter refuses a whole block if it does not know one register in it. With
    `split_refused` the values of such a block are then read one by one, to find out which of
    them is missing; this costs many requests, so it is not for repeated use. There is no
    second attempt if the inverter is busy or does not answer at all, to keep the load on it
    low. This needs a client with `retries=0`.
    """
    readings: list[Reading] = []
    for block in group_into_blocks(specs):
        readings.extend(_read_block(client, block, device_id, split_refused))
    return readings


def _read_block(
    client: ModbusTcpClient, block: list[RegisterSpec], device_id: int, split_refused: bool
) -> list[Reading]:
    start = block[0].address
    count = block[-1].address + block[-1].count - start
    try:
        response = client.read_input_registers(start, count=count, device_id=device_id)
    except (ModbusException, OSError) as exc:
        # Start the next request on a new connection, so that it cannot get a late answer.
        client.close()
        return [Reading(spec, None, str(exc)) for spec in block]

    if response.isError():
        busy = response.exception_code == ExcCodes.DEVICE_BUSY
        if len(block) == 1 or busy or not split_refused:
            return [Reading(spec, None, str(response)) for spec in block]
        logger.warning(
            "Inverter refused registers %d-%d as one block, reading the values one by one (%s)",
            start,
            start + count - 1,
            response,
        )
        return [
            reading
            for spec in block
            for reading in _read_block(client, [spec], device_id, split_refused)
        ]

    words = list(response.registers)
    if len(words) != count:
        client.close()  # whatever else arrives on this connection cannot be trusted
        error = f"{len(words)} registers instead of {count}"
        return [Reading(spec, None, error) for spec in block]
    return [
        Reading(spec, words[spec.address - start : spec.address - start + spec.count])
        for spec in block
    ]
