# Inverter registers

Input registers (function code 0x04) of the Sungrow SH10T that the probe reads. The logger stores PV
power, battery power, house consumption, grid power and battery charge level; the other values follow
with [#9](https://github.com/krauspeter/pv-insight/issues/9). Addresses are 0-based, as used by
pymodbus; Sungrow's document counts from 1. In 32-bit values the low word comes first.

The source of truth for addresses, scaling and columns is the register table in
[`registers.py`](../src/pv_insight/registers.py). This page records where the addresses come from and
what has been checked.

| Address | Value | Type | Checked on the inverter |
| --- | --- | --- | --- |
| 4989 | Serial number | ASCII, 10 registers | Only read with `--show-serial`; never log or commit the value |
| 4999 | Device type code | u16 | Answers (only shown by the probe, not stored) |
| 5010, 5012 | MPPT 1 and 2 voltage | u16, 0.1 V | Answers, zero at night; daytime check is open |
| 5011, 5013 | MPPT 1 and 2 current | u16, 0.1 A | Answers, zero at night; daytime check is open |
| 5016 | PV power (DC, total) | u32, W | Plausible at night (zero); daytime check is open |
| 5213 | Battery power | s32, W | Answers, zero while the battery was idle; value and sign are open |
| 12999 | Operating state | u16, code | Answers with 0, "running" according to the hints below |
| 13000 | Power flow status | u16, bit field | Bits 3 (house consumes) and 5 (grid import) confirmed at night, the others are open |
| 13001 | PV yield today | u16, 0.1 kWh | ✅ matches the inverter's web UI |
| 13002 | PV yield total | u32, 0.1 kWh | ✅ matches the manufacturer's app |
| 13007 | House consumption | s32, W | Plausible |
| 13009 | Grid power | s32, W | ✅ negative while importing; the check while feeding in is open |
| 13022 | Battery charge level | u16, 0.1 % | ✅ matches the manufacturer's app |
| 13023 | Battery state of health | u16, 0.1 % | Plausible |
| 13024 | Battery temperature | s16, 0.1 °C | Plausible |
| 13025, 13026 | Battery discharge today, total | u16 / u32, 0.1 kWh | ✅ matches the manufacturer's app |
| 13035, 13036 | Grid import today, total | u16 / u32, 0.1 kWh | ✅ matches the manufacturer's app |
| 13039, 13040 | Battery charge today, total | u16 / u32, 0.1 kWh | ✅ matches the manufacturer's app |
| 13044, 13045 | Feed-in today, total | u16 / u32, 0.1 kWh | ✅ matches the manufacturer's app |

The checks are based on readings at night in November and December 2026. The SH10T answers every
register planned for the logger, so nothing has to be removed from the plan for v0.1.

The sign of grid power while importing follows from the situation: PV and battery delivered nothing,
so the house could only be supplied by the grid.

The probe reads these registers in three blocks (4999–5017, 5213–5214, 12999–13046); the SH10T
accepts all three. If an inverter refuses a block, the probe says so and reads its values one by one to
find the missing register.

## Hints from an open-source integration

Taken on 2026-12-13 from the register list of
[mkaiser/Sungrow-SHx-Inverter-Modbus-Home-Assistant](https://github.com/mkaiser/Sungrow-SHx-Inverter-Modbus-Home-Assistant).
The table above says what has been confirmed on the SH10T; everything else here is still a hint.

- **13009 grid power:** positive while exporting, negative while importing.
- **5213 battery power:** negative while charging, positive while discharging. It replaces **13021**,
  whose sign depends on the firmware. On the SH10T, 13021 answered with an unsigned value.
- **13000** is the power flow status. The operating state ("running state") is at **12999**.
- **Power flow status bits:** 0 PV produces, 1 battery charges, 2 battery discharges, 3 house
  consumes, 4 feed-in, 5 grid import, 7 negative house consumption.
- **Feed-in and battery charge** exist twice: in total (used here, so that they match grid power and
  battery power) and only the share from PV (13004, 13005 and 13011, 13012).
- **Value not available:** some registers answer with a marker instead of an error, 0x7FFFFFFF for
  13007 and 13009. The probe shows "not available", the logger stores such a value as empty.
  At night no register of the SH10T answered with a marker.

In the database, positive always means "supplies the house" (see [CONTEXT.md](../CONTEXT.md)). Grid
power is therefore inverted when reading, battery power from 5213 is not. The conversion is part of the
register table, so probe and logger show the same sign; the probe prints the raw words next to it.

## To do

- Get the manual "Communication Protocol of Residential Hybrid Inverter" from Sungrow. Do not commit
  it, it is not ours to publish.
- Read the values during the day, while exporting and while charging and discharging the battery, and
  settle the remaining signs ([#16](https://github.com/krauspeter/pv-insight/issues/16)).
  Until then the logger should store raw values as well, so that nothing is lost
  ([#9](https://github.com/krauspeter/pv-insight/issues/9)).
- Decode the operating state (12999) and the remaining bits of the power flow status (13000).
