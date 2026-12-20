//--    parserDSMR - Arduino AdvancedParser example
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
//-- File: examples/AdvancedParser/AdvancedParser.ino
//-- Date: 2026-12-19 · Build: 1
//--
//-- Advanced parser demonstration without any wiring. One stored DSMR 4.2
//-- telegram (fixture F1 of the shared test set) is fed through three
//-- passes that show: the application label table next to the built-in
//-- default names, dsmrParserSetFieldLabel on a live instance,
//-- dsmrParserApplyConfig swapping the M-Bus table and the profileId (the
//-- automatic nl.dsmr.4 profile), the M-Bus type mismatch diagnostic and
//-- direct lookup of one value by OBIS code inside the event callback.
//-- ==========================================================================

#include <stdio.h>
#include <string.h>

#include "dsmr_parser.h"

static dsmrParser parser;
static uint8_t workspace[DSMR_DEFAULT_WORKSPACE_BYTES];

//-- Fixture F1 of the shared test set: a synthetic Dutch DSMR 4.2
//-- single-phase telegram with a valid CRC-16/ARC trailer and one M-Bus
//-- gas reading on channel 1.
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

//-- Application labels; fields without a label keep their built-in
//-- default name. Another program may label the same OBIS codes
//-- differently.
static const dsmrFieldLabel fieldLabels[] =
{
  { "1-0:1.8.1", "energyDeliveredTariff1" },
  { "1-0:1.8.2", "energyDeliveredTariff2" },
  { "0-0:96.14.0", "tariffIndicator" },
};

//-- Pass 1 declares gas on channel 1 and water on channel 2; pass 3
//-- declares a heat meter on channel 1, which contradicts the gas type
//-- the telegram publishes.
static const dsmrMbusDevice gasWaterDevices[] =
{
  { 1, DSMR_MBUS_DEVICE_GAS },
  { 2, DSMR_MBUS_DEVICE_WATER },
};

static const dsmrMbusDevice heatOnCh1Devices[] =
{
  { 1, DSMR_MBUS_DEVICE_HEAT },
};

static void printResult(const dsmrTelegramResult *result)
{
  for (uint16_t index = 0; index < result->fieldCount; index++)
  {
    const dsmrTelegramField *field = &result->fields[index];
    char valueText[32];

    dsmrFormatValue(&field->value, valueText, sizeof valueText);

    //-- Your label, else the built-in default, else "?" for unknown
    //-- fields; unknown codes are data, never a fault.
    const char *name = (field->name != NULL) ? field->name
                    : ((field->classification == DSMR_FIELD_CLASS_UNKNOWN) ? "?" : "-");

    if (field->mbusChannel != 0u)
    {
      printf("  ch%u %-12s %-24s = %s %s\r\n", (unsigned)field->mbusChannel, field->obis,
             name, valueText, (field->unit != NULL) ? field->unit : "");
    }
    else
    {
      printf("      %-12s %-24s = %s %s\r\n", field->obis, name, valueText,
             (field->unit != NULL) ? field->unit : "");
    }
  }

  printf("  summary: profile=%s version=%s crc=%s fields=%u\r\n",
         result->profileId,
         (result->reportedVersion != NULL) ? result->reportedVersion : "-",
         (result->crcStatus == DSMR_CRC_STATUS_VERIFIED) ? "verified" : "absent",
         (unsigned)result->fieldCount);

  //-- Direct lookup by OBIS code; the result view is only valid inside
  //-- this callback, so the lookup happens here.
  const dsmrTelegramField *power = NULL;

  if ((dsmrResultFindFieldByObis(result, "1-0:1.7.0", &power) == DSMR_OK) &&
      (power->value.kind == DSMR_VALUE_NUMBER) && !power->value.protocolInvalid)
  {
    double kW = (double)power->value.mantissa / 1000.0;
    printf("  lookup 1-0:1.7.0 -> %.3f kW\r\n", kW);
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
    printf("  rejected: %s (position %lu, obis %s)\r\n",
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

  printf("parserDSMR %s - AdvancedParser\r\n", dsmrParserVersion());

  dsmrParserConfig config = {};
  config.countryCode = "NL";
  config.profileId = "nl.dsmr.4.2";
  config.mbusDevices = gasWaterDevices;
  config.mbusDeviceCount = (uint8_t)(sizeof gasWaterDevices / sizeof gasWaterDevices[0]);
  config.fieldLabels = fieldLabels;
  config.fieldLabelCount = (uint8_t)(sizeof fieldLabels / sizeof fieldLabels[0]);

  if (dsmrParserInit(&parser, &config, workspace, sizeof workspace) != DSMR_OK)
  {
    printf("parser init failed\r\n");
    return;
  }

  printf("\r\n[pass 1] application labels + gas/water declaration\r\n");
  dsmrParserFeed(&parser, (const uint8_t *)telegram, strlen(telegram), 1000u, onEvent, NULL);

  printf("\r\n[pass 2] dsmrParserSetFieldLabel renames 1-0:1.8.1 on the live instance\r\n");
  dsmrParserSetFieldLabel(&parser, "1-0:1.8.1", "gridImportTar1");
  dsmrParserFeed(&parser, (const uint8_t *)telegram, strlen(telegram), 2000u, onEvent, NULL);

  printf("\r\n[pass 3] ApplyConfig: channel 1 declared heat + profile nl.dsmr.4\r\n");
  config.mbusDevices = heatOnCh1Devices;
  config.mbusDeviceCount = (uint8_t)(sizeof heatOnCh1Devices / sizeof heatOnCh1Devices[0]);
  config.profileId = "nl.dsmr.4";

  if (dsmrParserApplyConfig(&parser, &config) != DSMR_OK)
  {
    printf("  applyConfig failed\r\n");
    return;
  }

  dsmrParserFeed(&parser, (const uint8_t *)telegram, strlen(telegram), 3000u, onEvent, NULL);

  printf("\r\nAdvancedParser run complete; no P1 connection is used.\r\n");
}

void loop()
{
  delay(1000);
}