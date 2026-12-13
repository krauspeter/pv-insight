"""The single definition of all inverter registers, and how to decode them.

Addresses are 0-based, as used by pymodbus; Sungrow's document counts from 1. Where they
come from and what has been checked on the SH10T is recorded in docs/registers.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pv_insight.units import combine_u32, registers_to_ascii, to_signed16, to_signed32

Kind = Literal["u16", "s16", "u32", "s32", "ascii"]


@dataclass(frozen=True)
class RegisterSpec:
    """Description of one value to read from the inverter."""

    name: str
    address: int  # 0-based Modbus address
    count: int
    kind: Kind
    scale: float = 1  # negative where the inverter's sign differs from our sign rule
    unit: str = ""
    column: str | None = None  # database column; None: not stored
    unavailable: tuple[int, ...] | None = None  # words sent instead of a value

    def is_available(self, words: list[int]) -> bool:
        """False if the inverter answered, but has no value for this register."""
        return tuple(words) != self.unavailable


S32_UNAVAILABLE = (0xFFFF, 0x7FFF)  # 0x7FFFFFFF, low word first

# Never part of MEASUREMENTS: it must not be requested, stored or logged by accident.
SERIAL_NUMBER = RegisterSpec("Serial number", 4989, 10, "ascii")

DEVICE_TYPE = RegisterSpec("Device type code", 4999, 1, "u16")

# Everything the logger will store, sorted by address. Converted values follow the sign rule in
# CONTEXT.md: positive means "supplies the house".
MEASUREMENTS: tuple[RegisterSpec, ...] = (
    RegisterSpec("MPPT 1 voltage", 5010, 1, "u16", 0.1, "V", "mppt1_voltage_v"),
    RegisterSpec("MPPT 1 current", 5011, 1, "u16", 0.1, "A", "mppt1_current_a"),
    RegisterSpec("MPPT 2 voltage", 5012, 1, "u16", 0.1, "V", "mppt2_voltage_v"),
    RegisterSpec("MPPT 2 current", 5013, 1, "u16", 0.1, "A", "mppt2_current_a"),
    RegisterSpec("PV power (DC, total)", 5016, 2, "u32", 1, "W", "pv_power_w"),
    RegisterSpec("Battery power", 5213, 2, "s32", 1, "W", "battery_power_w"),
    RegisterSpec("Operating state (code)", 12999, 1, "u16", column="operating_state"),
    RegisterSpec("Power flow status (bits)", 13000, 1, "u16", column="power_flow_status"),
    RegisterSpec("PV yield today", 13001, 1, "u16", 0.1, "kWh", "pv_yield_today_kwh"),
    RegisterSpec("PV yield total", 13002, 2, "u32", 0.1, "kWh", "pv_yield_total_kwh"),
    RegisterSpec(
        "House consumption", 13007, 2, "s32", 1, "W", "house_consumption_w", S32_UNAVAILABLE
    ),
    # The inverter sends feed-in as positive. Not confirmed on the SH10T yet, see docs/registers.md.
    RegisterSpec("Grid power", 13009, 2, "s32", -1, "W", "grid_power_w", S32_UNAVAILABLE),
    RegisterSpec("Battery charge level", 13022, 1, "u16", 0.1, "%", "battery_charge_level_pct"),
    RegisterSpec(
        "Battery state of health", 13023, 1, "u16", 0.1, "%", "battery_state_of_health_pct"
    ),
    RegisterSpec("Battery temperature", 13024, 1, "s16", 0.1, "°C", "battery_temperature_c"),
    RegisterSpec(
        "Battery discharge today", 13025, 1, "u16", 0.1, "kWh", "battery_discharge_today_kwh"
    ),
    RegisterSpec(
        "Battery discharge total", 13026, 2, "u32", 0.1, "kWh", "battery_discharge_total_kwh"
    ),
    RegisterSpec("Grid import today", 13035, 1, "u16", 0.1, "kWh", "grid_import_today_kwh"),
    RegisterSpec("Grid import total", 13036, 2, "u32", 0.1, "kWh", "grid_import_total_kwh"),
    RegisterSpec("Battery charge today", 13039, 1, "u16", 0.1, "kWh", "battery_charge_today_kwh"),
    RegisterSpec("Battery charge total", 13040, 2, "u32", 0.1, "kWh", "battery_charge_total_kwh"),
    RegisterSpec("Feed-in today", 13044, 1, "u16", 0.1, "kWh", "feed_in_today_kwh"),
    RegisterSpec("Feed-in total", 13045, 2, "u32", 0.1, "kWh", "feed_in_total_kwh"),
)


def to_value(spec: RegisterSpec, words: list[int]) -> float | None:
    """Convert raw register words to the unit and sign of the target column.

    This is the only place that converts signs. `None` means that the inverter has no value.
    """
    if len(words) != spec.count:
        raise ValueError(f"expected {spec.count} registers, got {len(words)}")
    if not spec.is_available(words):
        return None

    number: int
    if spec.kind == "u16":
        number = words[0]
    elif spec.kind == "s16":
        number = to_signed16(words[0])
    elif spec.kind == "u32":
        number = combine_u32(words[0], words[1])
    elif spec.kind == "s32":
        number = to_signed32(combine_u32(words[0], words[1]))
    else:
        raise ValueError(f"{spec.name} is text, not a number")
    # Rounding removes floating-point noise such as 12.3 -> 12.3000000000002.
    return round(number * spec.scale, 3)


def decode(spec: RegisterSpec, words: list[int]) -> str:
    """Turn raw register words into human-readable text."""
    if spec.kind == "ascii":
        return registers_to_ascii(words)
    value = to_value(spec, words)
    if value is None:
        return "not available"
    number = f"{value:.1f}" if isinstance(value, float) else str(value)
    return f"{number} {spec.unit}".strip()
