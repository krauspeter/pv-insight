# Inverter registers

Input registers (function code 0x04) that the probe reads from the Sungrow SH10T. Addresses are
0-based, as used by pymodbus; Sungrow's document counts from 1. In 32-bit values the low word comes
first.

The source of truth for addresses and scaling is the register table in
[`probe.py`](../collector/src/collector/probe.py). This page records what has been checked.

| Address | Value | Type | Checked on the inverter |
| --- | --- | --- | --- |
| 4989 | Serial number | ASCII, 10 registers | Never log or commit the value |
| 4999 | Device type code | u16 | – |
| 5016 | PV power (DC, total) | u32, W | Plausible at night (zero); daytime check is open |
| 13000 | Operating state | u16 | Meaning is open, possibly a bit field |
| 13001 | PV yield today | u16, 0.1 kWh | ✅ matches the inverter's web UI |
| 13007 | House consumption | s32, W | Plausible |
| 13009 | Grid power | s32, W | Sign is open: export or import? |
| 13021 | Battery power | u16, W | Unsigned, so the direction must come from another register or bit |
| 13022 | Battery charge level | u16, 0.1 % | Plausible |

Based on one reading at night in November 2026.

## Hints from an open-source integration

Taken on 2026-12-13 from the register list of
[mkaiser/Sungrow-SHx-Inverter-Modbus-Home-Assistant](https://github.com/mkaiser/Sungrow-SHx-Inverter-Modbus-Home-Assistant).
**Not checked on the SH10T yet.**

- **13009 grid power:** positive while exporting, negative while importing.
- **13021 battery power:** the sign depends on the firmware. The integration uses **5213** (s32, W)
  instead: negative while charging, positive while discharging.
- **13000** is the power flow status. The operating state ("running state") is at **12999**.

In the database, positive always means "supplies the house" (see [CONTEXT.md](../CONTEXT.md)). Grid
power therefore has to be inverted when reading, battery power from 5213 does not.

## To do

- Get the manual "Communication Protocol of Residential Hybrid Inverter" from Sungrow. Do not commit
  it, it is not ours to publish.
- Read the values during the day, while exporting and while charging the battery, and settle the
  signs. Until then the logger should store raw values as well, so that nothing is lost.
- Decode the operating state (12999) and the power flow status (13000).
- Check with the probe which of the registers planned for the logger the SH10T answers.
