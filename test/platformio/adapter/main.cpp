//--    parserDSMR - PlatformIO ESP-IDF adapter availability test source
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
//-- File: test/platformio/adapter/main.cpp
//-- Date: 2026-12-20 · Build: 1
//--
//-- Adapter availability test: verifies that the packaged ESP-IDF UART
//-- adapter compiles and links through lib_deps under the ESP-IDF
//-- framework. scripts/run-pio-tests.sh assembles a temporary project
//-- around this source; it is not built from the repository directly.
//-- ==========================================================================

#include <stdio.h>

#include "esp_err.h"
#include "dsmr_parser.h"
#include "dsmr_uart_esp32.h"

static dsmrParser parser;
static uint8_t workspace[DSMR_DEFAULT_WORKSPACE_BYTES];
static dsmrUart uart;

static void onEvent(const dsmrParser *parserInstance, const dsmrParserEvent *event, void *userData)
{
  (void)parserInstance;
  (void)event;
  (void)userData;
}

extern "C" void app_main(void)
{
  dsmrParserConfig config = {};
  config.countryCode = "NL";
  config.profileId = "nl.dsmr.5.0";

  if (dsmrParserInit(&parser, &config, workspace, sizeof workspace) != DSMR_OK)
  {
    printf("parser init failed\r\n");
    return;
  }

  dsmrUartConfig uartConfig = {};
  uartConfig.uartPort = UART_NUM_1;
  uartConfig.rxPin = 18;
  uartConfig.txPin = -1;
  uartConfig.requestGpio = -1;
  uartConfig.requestActiveHigh = true;
  uartConfig.invertRx = true;

  esp_err_t err = dsmrUartStart(&uart, &parser, &uartConfig, onEvent, NULL);
  printf("dsmrUartStart: %s\r\n", esp_err_to_name(err));

  dsmrUartStop(&uart);
}