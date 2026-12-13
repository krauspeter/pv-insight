# pv-insight

Makes the energy flows of a home PV system with battery storage visible and forecasts when running
big appliances pays off.

## Language

**Surplus**:
Power that would otherwise be fed into the grid: what is left after the house and the battery have
taken their share. It is zero while the battery still absorbs everything the house does not use.
_Avoid_: excess, PV minus consumption

**Net PV power**:
PV production minus house consumption, regardless of what the battery does. It is negative when the
house uses more than the PV system produces. (German: PV-Überhang)
_Avoid_: surplus

**Grid power**:
Power exchanged with the public grid. Positive means import, negative means feed-in.
_Avoid_: export power

**Battery power**:
Power exchanged with the battery. Positive means discharging, negative means charging.

**Power balance**:
House consumption ≈ PV production + battery power + grid power. Everything that supplies the house
counts as positive; small differences come from conversion losses.

**Surplus window**:
A continuous period in which the expected surplus is strong and long enough to run a big appliance,
given as start, end and expected power. A day can have none.
_Avoid_: time slot, green phase

**Recommendation**:
The surplus windows forecast for a day. It says when running appliances pays off, not which
appliance to run.
_Avoid_: schedule, appliance plan
