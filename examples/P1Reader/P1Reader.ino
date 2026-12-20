//--    parserDSMR - Arduino P1Reader example
//--    Copyright (C) 2026  Willem Aandewiel (mrWheel)
//--
//--    This program is free software: you can redistribute it and/or modify
//--    it under the terms of the GNU General Public License as published by
//--    the Free Software Foundation, either version 3 of the License, or
//--    (at your option) any later version.
//--
//--    This program is distributed in the hope that it will be useful,
//--    but WITHOUT ANY WARRANTY; without even the implied warranty of
//--    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
//--    GNU General Public License for more details.
//--
//--    You should have received a copy of the GNU General Public License
//--    along with this program.  If not, see <https://www.gnu.org/licenses/>.

//-- ==========================================================================
//-- parserDSMR - DSMR/P1 telegram parser
//-- File: examples/P1Reader/P1Reader.ino
//-- Date: 2026-12-19 · Build: 1
//--
//-- Live P1 reader: waits for telegrams on the configured serial port and
//-- prints one line per OBIS field plus a per-telegram summary. Rejected
//-- candidates print their reason. No other application logic.
//--
//-- Hardware: a P1 interface board with signal conditioning and level
//-- shifting to 3.3 V, wired to the RX pin below. The meter's P1 port is
//-- an idle-high open-collector signal and most interface boards invert
//-- it; P1_INVERT_RX matches that. Never connect the P1 signal directly
//-- to a microcontroller pin without conditioning.
//--
//-- ESP8266: the adapter cannot apply pin selection or line inversion
//-- (see the platform notes in src/dsmr_uart_arduino.h). UART1 has no RX
//-- pin, so P1 is received on UART0 (Serial) and the console shares the
//-- port; use a non-inverting board, or configure Serial.begin() manually
//-- with the core's invert overload before passing the stream to the
//-- no-config begin().
//-- ==========================================================================

#include <stdio.h>

#include "dsmr_parser.h"
#include "dsmr_uart_arduino.h"

//-- Meter selection: switch these for another country and profile, for
//-- example "BE" and "be.emucs.2.1".
#define DSMR_COUNTRY "NL"
#define DSMR_PROFILE "nl.dsmr.5.0"

//-- Line settings; every built-in DSMR profile runs 115200 8N1.
#define P1_BAUD       115200u
#define P1_RX_PIN     16    //-- ESP32: any GPIO; ESP8266: fixed, see above
#define P1_INVERT_RX  true

#if defined(ESP8266)
  //-- UART1 has no RX pin on ESP8266: P1 arrives on UART0 (Serial).
  #define P1_STREAM Serial
#else
  #define P1_STREAM Serial1
#endif

static dsmrParser parser;
static uint8_t workspace[DSMR_DEFAULT_WORKSPACE_BYTES];
static dsmrUartArduino uart;

//-- The meters attached to the M-Bus interface; adjust to reality.
static const dsmrMbusDevice mbusDevices[] =
{
  { 1, DSMR_MBUS_DEVICE_GAS },
  { 2, DSMR_MBUS_DEVICE_WATER },
};

static const char *optionStateName(dsmrUartArduinoOptionState state)
{
  switch (state)
  {
    case DSMR_UART_ARDUINO_APPLIED: return "applied";
    case DSMR_UART_ARDUINO_DEFAULT: return "default";
    case DSMR_UART_ARDUINO_UNSUPPORTED: return "UNSUPPORTED";
    default: return "not attempted";
  }
}

static void printResult(const dsmrTelegramResult *result)
{
  for (uint16_t index = 0; index < result->fieldCount; index++)
  {
    const dsmrTelegramField *field = &result->fields[index];
    char valueText[32];

    dsmrFormatValue(&field->value, valueText, sizeof valueText);

    if (field->mbusChannel != 0u)
    {
      printf("ch%u %-12s %s %s\r\n", (unsigned)field->mbusChannel, field->obis, valueText,
             (field->unit != NULL) ? field->unit : "");
    }
    else
    {
      printf("    %-12s %s %s\r\n", field->obis, valueText,
             (field->unit != NULL) ? field->unit : "");
    }
  }

  printf("telegram: profile=%s version=%s meter=%s crc=%s\r\n",
         result->profileId,
         (result->reportedVersion != NULL) ? result->reportedVersion : "-",
         (result->meterIdentification != NULL) ? result->meterIdentification : "-",
         (result->crcStatus == DSMR_CRC_STATUS_VERIFIED) ? "verified" : "absent");
}

static void onEvent(const dsmrParser *parserInstance, const dsmrParserEvent *event, void *userData)
{
  (void)parserInstance;
  (void)userData;

  if (event->type == DSMR_EVENT_TELEGRAM)
  {
    printResult(event->result);
  }
  else
  {
    printf("rejected: %s (position %lu, obis %s)\r\n",
           dsmrDiagReasonToString(event->diagnostic->reason),
           (unsigned long)event->diagnostic->bytePosition,
           (event->diagnostic->obis != NULL) ? event->diagnostic->obis : "-");
  }
}

void setup()
{
  Serial.begin(115200);

  while (!Serial)
  {
    delay(10); //-- wait for the USB console on boards with native USB
  }

  printf("parserDSMR %s - P1Reader\r\n", dsmrParserVersion());

  const dsmrParserConfig config =
  {
    .countryCode = DSMR_COUNTRY,
    .profileId = DSMR_PROFILE,
    .mbusDevices = mbusDevices,
    .mbusDeviceCount = (uint8_t)(sizeof mbusDevices / sizeof mbusDevices[0]),
  };

  if (dsmrParserInit(&parser, &config, workspace, sizeof workspace) != DSMR_OK)
  {
    printf("parser init failed\r\n");
    return;
  }

  dsmrUartArduinoConfig line = {};
  line.baudRate = P1_BAUD;
  line.dataBits = 8;
  line.parity = 0;
  line.stopBits = 1;
  line.rxPin = -1;
  line.txPin = -1;

#if !defined(ESP8266)
  line.rxPin = P1_RX_PIN;
#endif

  line.invertRx = P1_INVERT_RX;

  uart.begin(P1_STREAM, &parser, &line, onEvent, NULL);

#if defined(ESP8266)
  printf("P1 line on Serial (UART0);");
#else
  printf("P1 line on Serial1 RX%d;", P1_RX_PIN);
#endif
  printf(" rxPin %s, invertRx %s\r\n",
         optionStateName(uart.optionState(DSMR_UART_ARDUINO_RX_PIN)),
         optionStateName(uart.optionState(DSMR_UART_ARDUINO_INVERT_RX)));
  printf("waiting for telegrams using profile %s\r\n", DSMR_PROFILE);
}

void loop()
{
  uart.poll();
}