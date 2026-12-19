<!--
 fileVersion: [1] 19-12-2026 - 22:26
    parserDSMR live_uart example - reads a live P1 port and prints one line per OBIS field
-->

# live_uart — read a live P1 port

This example does nothing other than wait for DSMR/P1 telegrams on the UART
and display the parsed data. For every accepted telegram it prints one line
per OBIS field — the OBIS code, the value and the unit, with the M-Bus
channel prefixed as `ch<n>` where present — followed by a short summary line
with the profile, the reported telegram version, the meter identification
and the CRC status. Rejected candidates are printed with their reason (CRC
mismatch, invalid version, syntax error, timeout, ...). It contains no other
application logic.

## Hardware

- An ESP32-S3 (or ESP32) board running this example.
- A P1 interface board that provides signal conditioning and level shifting
  to 3.3 V. The meter's P1 port is an idle-high open-collector signal and
  most interface boards invert it, so `DSMR_EXAMPLE_INVERT_RX` defaults to
  `true`; set it to `false` when your board passes the signal through
  unchanged. Never connect the P1 signal directly to a microcontroller pin
  without conditioning.
- Wire the interface board's signal output to the configured RX pin
  (default GPIO 20). The P1 port transmits only from the meter's side; the
  TX pin (default GPIO 21) is passed to the UART driver but is not required.
- The meter's request signal is driven externally by default
  (`DSMR_EXAMPLE_REQUEST_GPIO` is `-1`). Set it to a GPIO number to let the
  adapter drive the request line; the adapter always initialises reception
  before activating the request signal, so a meter that starts streaming
  immediately is never missed.

## Configuration

Edit the defines at the top of `main/app_main.c`:

| Define | Default | Meaning |
|---|---|---|
| `DSMR_EXAMPLE_COUNTRY` / `DSMR_EXAMPLE_PROFILE` | `"NL"` / `"nl.dsmr.5.0"` | country code and profile; for example `"BE"` with `"be.emucs.2.1"` |
| `DSMR_EXAMPLE_UART` | `UART_NUM_1` | UART port connected to the interface board |
| `DSMR_EXAMPLE_RX_PIN` / `DSMR_EXAMPLE_TX_PIN` | `20` / `21` | UART pins |
| `DSMR_EXAMPLE_REQUEST_GPIO` | `-1` | request GPIO; `-1` = driven externally |
| `DSMR_EXAMPLE_INVERT_RX` | `true` | set when the interface board inverts the P1 signal |

The M-Bus device table in `main/app_main.c` declares the meters attached to
the P1 port — gas on channel 1 and water on channel 2 by default. Adjust it
to the devices you actually have: a published device type that contradicts
the declaration produces an `M-Bus device type mismatch` diagnostic on an
otherwise accepted telegram.

## Build and flash

```sh
idf.py set-target esp32s3
idf.py build
idf.py -p PORT flash monitor
```

## Sample output

```text
waiting for telegrams on nl.dsmr.5.0 using profile NL
    1-0:1.8.1    1189.755 kWh
    1-0:1.7.0    2.906 kW
    0-0:96.14.0  1
ch1 0-1:24.2.1   12345.678 m3
telegram: profile=nl.dsmr.5.0 version=50 meter=453030383420123456 crc=verified
rejected: CRC mismatch (position 1042, obis -)
```

Lines beginning with `ch<n>` carry an M-Bus channel. A `(unknown)` mark on
a line means the active profile does not define that OBIS code; the value is
kept as raw data and is never reported as a fault.