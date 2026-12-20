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
//-- File: src/dsmr_uart_arduino.h - Arduino UART adapter
//-- Date: 2026-12-19 · Build: 1
//--
//-- Arduino-facing adapter around the shared parser API. The adapter polls
//-- a serial stream from loop(); it starts no task, thread or interrupt of
//-- its own, never blocks and allocates nothing. Telegram handling, CRC
//-- validation and recovery are the shared parser's job.
//--
//-- Platform notes (see optionState() for the per-field outcome):
//--   ESP32 (core 3.x):  full support - baud rate, data bits, parity, stop
//--                       bits, RX/TX pins and separate RX/TX inversion.
//--   ESP8266 (core 3.x): baud rate, data bits, parity and stop bits only.
//--                       The RX pin is fixed and pin remapping plus line
//--                       inversion are not exposed through this adapter;
//--                       configure the stream manually with the core's
//--                       begin() overload and pass it to the no-config
//--                       begin(). UART1 has no RX pin: receive P1 on UART0
//--                       (Serial) and expect the console to share the port.
//--   Other platforms:   baud rate and serial config only.
//-- ==========================================================================

#ifndef DSMR_UART_ARDUINO_H
#define DSMR_UART_ARDUINO_H

#ifndef ARDUINO
#error "dsmr_uart_arduino.h is the Arduino UART adapter and requires the Arduino framework. ESP-IDF applications use dsmr_uart_esp32.h instead."
#endif

#include <Arduino.h>
#include <Stream.h>

#include "dsmr_parser.h"

//-- Line configuration applied by dsmrUartArduino::begin(). Fields left at
//-- their default (0 / -1) keep the platform default. What a platform can
//-- actually apply is reported per field through optionState(); unsupported
//-- options are never silently ignored.
struct dsmrUartArduinoConfig
{
  uint32_t baudRate;   //-- 0 = 115200
  uint32_t dataBits;   //-- 0 = 8 (5, 6, 7 or 8)
  uint32_t parity;     //-- 0 = none, 1 = even, 2 = odd
  uint32_t stopBits;   //-- 0 = 1, 1 = 2
  int8_t   rxPin;      //-- -1 = platform default; ESP8266: unsupported
  int8_t   txPin;      //-- -1 = platform default; ESP8266: unsupported
  bool     invertRx;   //-- invert the received P1 signal; ESP8266: unsupported
  bool     invertTx;   //-- invert the transmitted signal; ESP8266: unsupported
};

//-- The configurable fields of dsmrUartArduinoConfig, in struct order.
typedef enum
{
  DSMR_UART_ARDUINO_BAUD = 0,
  DSMR_UART_ARDUINO_DATA_BITS,
  DSMR_UART_ARDUINO_PARITY,
  DSMR_UART_ARDUINO_STOP_BITS,
  DSMR_UART_ARDUINO_RX_PIN,
  DSMR_UART_ARDUINO_TX_PIN,
  DSMR_UART_ARDUINO_INVERT_RX,
  DSMR_UART_ARDUINO_INVERT_TX,
  DSMR_UART_ARDUINO_FIELD_COUNT
} dsmrUartArduinoField;

//-- Outcome of applying one configuration field on the running platform.
typedef enum
{
  DSMR_UART_ARDUINO_NOT_ATTEMPTED = 0,  //-- begin() has not run yet
  DSMR_UART_ARDUINO_APPLIED,            //-- the field was applied to the line
  DSMR_UART_ARDUINO_DEFAULT,            //-- the field held its default value
  DSMR_UART_ARDUINO_UNSUPPORTED         //-- the platform cannot apply it
} dsmrUartArduinoOptionState;

//-- Arduino UART adapter for parserDSMR. One adapter belongs to one stream
//-- and one parser instance, used from a single task (loop()).
class dsmrUartArduino
{
public:
  dsmrUartArduino();

  //-- Attach the adapter to a stream the application configured itself. The
  //-- line keeps exactly the settings the application gave it.
  bool begin(Stream &stream, dsmrParser *parser, dsmrEventCallback callback, void *userData);

  //-- Attach the adapter to a HardwareSerial and (re)configure the line from
  //-- config. Pass config = nullptr to keep the stream as the application
  //-- configured it. Returns false when the parser pointer is NULL.
  bool begin(HardwareSerial &serial, dsmrParser *parser, const dsmrUartArduinoConfig *config,
             dsmrEventCallback callback, void *userData);

  //-- Poll the stream: feed every waiting byte to the parser and apply the
  //-- parser timeouts with millis(). Call this from loop(); it never blocks.
  void poll();

  //-- Per-field outcome of the last begin() call.
  dsmrUartArduinoOptionState optionState(dsmrUartArduinoField field) const;

private:
  Stream *stream_;
  dsmrParser *parser_;
  dsmrEventCallback callback_;
  void *userData_;
  bool active_;
  dsmrUartArduinoOptionState fieldStates_[DSMR_UART_ARDUINO_FIELD_COUNT];
};

#endif //-- DSMR_UART_ARDUINO_H