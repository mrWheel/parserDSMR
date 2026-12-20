//--    parserDSMR - PlatformIO build-matrix test source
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
//-- File: test/platformio/matrix/main.cpp
//-- Date: 2026-12-20 · Build: 1
//--
//-- Build-matrix test source: compiles and links the packaged library for
//-- every supported framework/platform combination. scripts/run-pio-tests.sh
//-- assembles a temporary project around this source with an absolute
//-- lib_deps path; it is not built from the repository directly.
//-- ==========================================================================

#include <stdio.h>

#ifdef ARDUINO
#include <Arduino.h> //-- PlatformIO does not inject this into .cpp sources
#endif

#include "dsmr_parser.h"

static dsmrParser parser;
static uint8_t workspace[DSMR_DEFAULT_WORKSPACE_BYTES];

static void runParserCheck(void)
{
  dsmrParserConfig config = {};
  config.countryCode = "NL";
  config.profileId = "nl.dsmr.5.0";

  if (dsmrParserInit(&parser, &config, workspace, sizeof workspace) != DSMR_OK)
  {
    printf("parser init failed\r\n");
    return;
  }

#ifdef ARDUINO
  printf("parserDSMR %s on arduino\r\n", dsmrParserVersion());
#else
  printf("parserDSMR %s on espidf\r\n", dsmrParserVersion());
#endif
}

#ifdef ARDUINO
void setup(void)
{
  runParserCheck();
}

void loop(void)
{
  delay(1000);
}
#else
extern "C" void app_main(void) //-- C linkage: the C startup code references the plain symbol
{
  runParserCheck();
}
#endif