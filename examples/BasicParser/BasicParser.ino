//--    parserDSMR - Arduino BasicParser example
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
//-- File: examples/BasicParser/BasicParser.ino
//-- Date: 2026-12-19 · Build: 1
//--
//-- Basic parser demonstration without any wiring: one stored DSMR 4.2
//-- telegram (fixture F1 of the shared test set, with a valid CRC-16/ARC
//-- trailer) is fed directly to the parser, validated, and every decoded
//-- field is printed to the serial monitor. The M-Bus gas meter on channel
//-- 1 is declared so its reading is labelled and type-checked.
//-- ==========================================================================

#include <stdio.h>
#include <string.h>

#include "dsmr_parser.h"

static dsmrParser parser;
static uint8_t workspace[DSMR_DEFAULT_WORKSPACE_BYTES];

//-- Fixture F1 of the shared test set: a synthetic Dutch DSMR 4.2
//-- single-phase telegram, anonymized, with an independently computed
//-- CRC-16/ARC trailer. The same telegram is used by the host tests and
//-- the stored_telegram example.
static const char telegram[] =
  "/EID18SE210031234\r\n"
  "\r\n"
  "1-3:0.2.8(42)\r\n"
  "0-0:96.1.1(1E2DC7000000A1B2C3D4E5F60718293A)\r\n"
  "0-0:1.0.0(180611100000S)\r\n"
  "1-0:1.8.1(000123.456*kWh)\r\n"
  "1-0:1.8.2(000000.000*kWh)\r\n"
  "1-0:2.8.1(000012.345*kWh)\r\n"
  "1-0:2.8.2(000000.000*kWh)\r\n"
  "0-0:96.14.0(0001)\r\n"
  "1-0:1.7.0(000.123*kW)\r\n"
  "1-0:2.7.0(000.000*kW)\r\n"
  "0-0:96.7.21(00004)\r\n"
  "0-0:96.7.9(00002)\r\n"
  "1-0:99.97.0(2)(0-0:96.7.19)(180611235959S)(0000000002)(1)(2)(180612085859S)(0000000003)(2)(2)\r\n"
  "0-0:96.13.1()\r\n"
  "0-0:96.13.0()\r\n"
  "0-1:24.1.0(001)\r\n"
  "0-1:24.2.1(000012.345*m3)\r\n"
  "!90A6\r\n";

//-- The gas meter attached to M-Bus channel 1 of this telegram.
static const dsmrMbusDevice mbusDevices[] =
{
  { 1, DSMR_MBUS_DEVICE_GAS },
};

static void printResult(const dsmrTelegramResult *result)
{
  printf("telegram: profile=%s version=%s meter=%s crc=%s fields=%u\r\n",
         result->profileId,
         (result->reportedVersion != NULL) ? result->reportedVersion : "-",
         (result->meterIdentification != NULL) ? result->meterIdentification : "-",
         (result->crcStatus == DSMR_CRC_STATUS_VERIFIED) ? "verified" : "absent",
         (unsigned)result->fieldCount);

  for (uint16_t index = 0; index < result->fieldCount; index++)
  {
    const dsmrTelegramField *field = &result->fields[index];
    char valueText[32];

    dsmrFormatValue(&field->value, valueText, sizeof valueText);

    if (field->mbusChannel != 0u)
    {
      printf("  ch%u %-12s %s %s\r\n", (unsigned)field->mbusChannel, field->obis, valueText,
             (field->unit != NULL) ? field->unit : "");
    }
    else
    {
      printf("      %-12s %s %s\r\n", field->obis, valueText,
             (field->unit != NULL) ? field->unit : "");
    }
  }

  //-- Retrieve one value by OBIS code: the current power delivered.
  const dsmrTelegramField *power = NULL;

  if ((dsmrResultFindFieldByObis(result, "1-0:1.7.0", &power) == DSMR_OK) &&
      (power->value.kind == DSMR_VALUE_NUMBER) && !power->value.protocolInvalid)
  {
    double kW = (double)power->value.mantissa / 1000.0;
    printf("  current power delivered: %.3f kW\r\n", kW);
  }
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
    printf("rejected: %s (position %lu)\r\n",
           dsmrDiagReasonToString(event->diagnostic->reason),
           (unsigned long)event->diagnostic->bytePosition);
  }
}

void setup()
{
  Serial.begin(115200);

  while (!Serial)
  {
    delay(10); //-- wait for the USB console on boards with native USB
  }

  printf("parserDSMR %s - BasicParser\r\n", dsmrParserVersion());

  const dsmrParserConfig config =
  {
    .countryCode = "NL",
    .profileId = "nl.dsmr.4.2",
    .mbusDevices = mbusDevices,
    .mbusDeviceCount = (uint8_t)(sizeof mbusDevices / sizeof mbusDevices[0]),
  };

  if (dsmrParserInit(&parser, &config, workspace, sizeof workspace) != DSMR_OK)
  {
    printf("parser init failed\r\n");
    return;
  }

  dsmrParserFeed(&parser, (const uint8_t *)telegram, strlen(telegram), millis(), onEvent, NULL);
}

void loop()
{
  delay(1000);
}