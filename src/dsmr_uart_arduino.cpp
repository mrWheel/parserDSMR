//--    parserDSMR - Arduino UART adapter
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
//-- File: src/dsmr_uart_arduino.cpp - Arduino UART adapter
//-- Date: 2026-12-19 · Build: 1
//--
//-- Architecture-specific line configuration is isolated below with the
//-- ESP32 / ESP8266 conditionals. The polling path is platform-independent.
//-- ==========================================================================

#ifdef ARDUINO

#include "dsmr_uart_arduino.h"

//-- Set when the running ESP32 core exposes setRxInvert()/setTxInvert().
#if defined(ESP32) && defined(ESP_ARDUINO_VERSION_MAJOR) && (ESP_ARDUINO_VERSION_MAJOR >= 3)
  #define DSMR_UART_ARDUINO_INVERT_SUPPORTED 1
#else
  #define DSMR_UART_ARDUINO_INVERT_SUPPORTED 0
#endif

//-- Map the config fields onto the SERIAL_<data><parity><stop> enumerator
//-- shared by the ESP32 and ESP8266 cores. Zero fields mean the default
//-- (115200 baud is handled by the caller; 8N1 is the default here).
static uint32_t serialConfigFrom(uint32_t dataBits, uint32_t parity, uint32_t stopBits)
{
  uint32_t data = (dataBits == 0u) ? 8u : dataBits;
  uint32_t even = (parity == 1u) ? 1u : 0u;
  uint32_t odd = (parity == 2u) ? 1u : 0u;
  uint32_t stop2 = (stopBits == 1u) ? 1u : 0u;

  if (data == 5u)
  {
    if (even) return stop2 ? SERIAL_5E2 : SERIAL_5E1;
    if (odd) return stop2 ? SERIAL_5O2 : SERIAL_5O1;
    return stop2 ? SERIAL_5N2 : SERIAL_5N1;
  }

  if (data == 6u)
  {
    if (even) return stop2 ? SERIAL_6E2 : SERIAL_6E1;
    if (odd) return stop2 ? SERIAL_6O2 : SERIAL_6O1;
    return stop2 ? SERIAL_6N2 : SERIAL_6N1;
  }

  if (data == 7u)
  {
    if (even) return stop2 ? SERIAL_7E2 : SERIAL_7E1;
    if (odd) return stop2 ? SERIAL_7O2 : SERIAL_7O1;
    return stop2 ? SERIAL_7N2 : SERIAL_7N1;
  }

  if (even) return stop2 ? SERIAL_8E2 : SERIAL_8E1;
  if (odd) return stop2 ? SERIAL_8O2 : SERIAL_8O1;
  return stop2 ? SERIAL_8N2 : SERIAL_8N1;
}

//-- Report one field as applied, default (nothing requested) or unsupported.
static dsmrUartArduinoOptionState fieldState(bool requested, bool applied)
{
  if (!requested)
  {
    return DSMR_UART_ARDUINO_DEFAULT;
  }

  return applied ? DSMR_UART_ARDUINO_APPLIED : DSMR_UART_ARDUINO_UNSUPPORTED;
}

dsmrUartArduino::dsmrUartArduino()
  : stream_(nullptr), parser_(nullptr), callback_(nullptr), userData_(nullptr), active_(false)
{
  for (uint8_t index = 0; index < DSMR_UART_ARDUINO_FIELD_COUNT; index++)
  {
    fieldStates_[index] = DSMR_UART_ARDUINO_NOT_ATTEMPTED;
  }
}

bool dsmrUartArduino::begin(Stream &stream, dsmrParser *parser, dsmrEventCallback callback, void *userData)
{
  if (parser == nullptr)
  {
    return false;
  }

  //-- The application configured the stream itself: nothing to apply.
  for (uint8_t index = 0; index < DSMR_UART_ARDUINO_FIELD_COUNT; index++)
  {
    fieldStates_[index] = DSMR_UART_ARDUINO_DEFAULT;
  }

  stream_ = &stream;
  parser_ = parser;
  callback_ = callback;
  userData_ = userData;
  active_ = true;

  return true;
}

bool dsmrUartArduino::begin(HardwareSerial &serial, dsmrParser *parser, const dsmrUartArduinoConfig *config,
                            dsmrEventCallback callback, void *userData)
{
  if (parser == nullptr)
  {
    return false;
  }

  uint32_t baud = 115200u;
  uint32_t dataBits = 0u;
  uint32_t parity = 0u;
  uint32_t stopBits = 0u;
  int8_t rxPin = -1;
  int8_t txPin = -1;
  bool invertRx = false;
  bool invertTx = false;

  if (config != nullptr)
  {
    baud = (config->baudRate == 0u) ? 115200u : config->baudRate;
    dataBits = config->dataBits;
    parity = config->parity;
    stopBits = config->stopBits;
    rxPin = config->rxPin;
    txPin = config->txPin;
    invertRx = config->invertRx;
    invertTx = config->invertTx;
  }

  uint32_t serialConfig = serialConfigFrom(dataBits, parity, stopBits);

#if defined(ESP32)
  serial.begin(baud, serialConfig, rxPin, txPin, false);

  bool invertApplied = false;

#if DSMR_UART_ARDUINO_INVERT_SUPPORTED
  if (invertRx)
  {
    invertApplied = serial.setRxInvert(true);
  }

  if (invertTx)
  {
    invertApplied = serial.setTxInvert(true) && invertApplied;
  }
#endif //-- DSMR_UART_ARDUINO_INVERT_SUPPORTED

  fieldStates_[DSMR_UART_ARDUINO_BAUD] = DSMR_UART_ARDUINO_APPLIED;
  fieldStates_[DSMR_UART_ARDUINO_DATA_BITS] = fieldState(dataBits != 0u, true);
  fieldStates_[DSMR_UART_ARDUINO_PARITY] = fieldState(parity != 0u, true);
  fieldStates_[DSMR_UART_ARDUINO_STOP_BITS] = fieldState(stopBits != 0u, true);
  fieldStates_[DSMR_UART_ARDUINO_RX_PIN] = fieldState(rxPin >= 0, true);
  fieldStates_[DSMR_UART_ARDUINO_TX_PIN] = fieldState(txPin >= 0, true);
  fieldStates_[DSMR_UART_ARDUINO_INVERT_RX] = fieldState(invertRx, invertApplied);
  fieldStates_[DSMR_UART_ARDUINO_INVERT_TX] = fieldState(invertTx, invertApplied);

#elif defined(ESP8266)
  //-- ESP8266 core: begin(baud, config) only. The RX pin is fixed; TX pin
  //-- remapping and line inversion need the core's own begin() overload and
  //-- are reported unsupported here (see the platform notes in the header).
  serial.begin(baud, (SerialConfig)serialConfig);

  fieldStates_[DSMR_UART_ARDUINO_BAUD] = DSMR_UART_ARDUINO_APPLIED;
  fieldStates_[DSMR_UART_ARDUINO_DATA_BITS] = fieldState(dataBits != 0u, true);
  fieldStates_[DSMR_UART_ARDUINO_PARITY] = fieldState(parity != 0u, true);
  fieldStates_[DSMR_UART_ARDUINO_STOP_BITS] = fieldState(stopBits != 0u, true);
  fieldStates_[DSMR_UART_ARDUINO_RX_PIN] = fieldState(rxPin >= 0, false);
  fieldStates_[DSMR_UART_ARDUINO_TX_PIN] = fieldState(txPin >= 0, false);
  fieldStates_[DSMR_UART_ARDUINO_INVERT_RX] = fieldState(invertRx, false);
  fieldStates_[DSMR_UART_ARDUINO_INVERT_TX] = fieldState(invertTx, false);

#else
  //-- Other Arduino platforms: baud rate and serial config only.
  serial.begin(baud, serialConfig);

  fieldStates_[DSMR_UART_ARDUINO_BAUD] = DSMR_UART_ARDUINO_APPLIED;
  fieldStates_[DSMR_UART_ARDUINO_DATA_BITS] = fieldState(dataBits != 0u, true);
  fieldStates_[DSMR_UART_ARDUINO_PARITY] = fieldState(parity != 0u, true);
  fieldStates_[DSMR_UART_ARDUINO_STOP_BITS] = fieldState(stopBits != 0u, true);
  fieldStates_[DSMR_UART_ARDUINO_RX_PIN] = fieldState(rxPin >= 0, false);
  fieldStates_[DSMR_UART_ARDUINO_TX_PIN] = fieldState(txPin >= 0, false);
  fieldStates_[DSMR_UART_ARDUINO_INVERT_RX] = fieldState(invertRx, false);
  fieldStates_[DSMR_UART_ARDUINO_INVERT_TX] = fieldState(invertTx, false);
#endif

  stream_ = &serial;
  parser_ = parser;
  callback_ = callback;
  userData_ = userData;
  active_ = true;

  return true;
}

void dsmrUartArduino::poll()
{
  if (!active_)
  {
    return;
  }

  //-- Read byte by byte through the portable Stream::read() interface; the
  //-- ESP32 core's Stream base class has no bulk read. The buffer keeps the
  //-- per-feed copying small and bounded; nothing is allocated.
  uint8_t buffer[128];
  size_t buffered = 0;

  while (stream_->available() > 0)
  {
    int next = stream_->read();

    if (next < 0)
    {
      break;
    }

    buffer[buffered++] = (uint8_t)next;

    if (buffered == sizeof buffer)
    {
      dsmrParserFeed(parser_, buffer, buffered, millis(), callback_, userData_);
      buffered = 0;
    }
  }

  if (buffered > 0)
  {
    dsmrParserFeed(parser_, buffer, buffered, millis(), callback_, userData_);
  }

  dsmrParserTick(parser_, millis(), callback_, userData_);
}

dsmrUartArduinoOptionState dsmrUartArduino::optionState(dsmrUartArduinoField field) const
{
  if (field < DSMR_UART_ARDUINO_BAUD || field >= DSMR_UART_ARDUINO_FIELD_COUNT)
  {
    return DSMR_UART_ARDUINO_NOT_ATTEMPTED;
  }

  return fieldStates_[field];
}

#endif //-- ARDUINO