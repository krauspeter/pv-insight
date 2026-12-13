# 0001 – Access the inverter read-only via Modbus TCP

- **Status:** accepted
- **Date:** 2026-12-13

## Context

The inverter offers its values in the home network via Modbus TCP on port 502. The protocol has no
encryption and no authentication: every device in the network that reaches the port can read
registers and also write them. Writing can change how the inverter and the battery behave.

We are not the only client. The installer's energy management gateway (gridBox) uses the same
interface, so too many requests or a changed setting could disturb it.

## Options

1. **Read-only via port 502** – simple, works today, cannot change the system; but the traffic is
   unencrypted.
2. **Modbus over TLS (port 516)** – encrypted; but more setup (certificates), and it has not been
   tested with this inverter.
3. **Read and write** – would allow direct control of the battery; but a mistake has real
   consequences and can conflict with the gateway.

## Decision

We choose **option 1**:

- Only "read input registers" (function code 0x04). There is no write function in the code.
- Poll sparingly: one cycle every 30–60 s.
- Port 502 on the inverter is never switched off, because the gateway needs it.
- The inverter's whitelist stays off on purpose, so that the gateway is not locked out.

Write commands need their own ADR first. TLS (port 516) is a possible later extension.

## Consequences

- A bug in this project can deliver wrong numbers, but it cannot change the inverter's settings.
- Recommendations go to people (via MQTT and Home Assistant), not to the inverter.
- Values and requests are readable in the home network; port 502 must never be reachable from the
  internet.
- Changes faster than the polling interval are not visible in the data.
