#!/bin/sh
# parserDSMR - regenerate the Arduino-facing src/ directory
# Date: 2026-12-19 · Build: 1
#
# The authoritative parser sources live in components/parserDSMR/. The Arduino
# Library Manager serves the repository root as the library and compiles the
# root plus src/, so this script regenerates src/ from the component: the
# portable core .c/.h files and the public dsmr_parser.h header. The
# handwritten Arduino adapter files src/dsmr_uart_arduino.h and
# src/dsmr_uart_arduino.cpp are preserved and never touched here.
#
# Never edit the generated files in src/ directly; run this script instead.
# The release workflow regenerates src/ and fails when it differs from the
# committed copy, so the two can never drift apart.
set -eu

root=$(cd "$(dirname "$0")/.." && pwd)
component="$root/components/parserDSMR"

mkdir -p "$root/src"

# Remove previously generated top-level files; the handwritten Arduino
# adapter files and the library master header are preserved.
find "$root/src" -maxdepth 1 -type f \( -name '*.c' -o -name '*.h' \) \
  ! -name 'dsmr_uart_arduino.c' ! -name 'dsmr_uart_arduino.h' ! -name 'parserDSMR.h' -delete

for file in "$component"/src/*.c "$component"/src/*.h; do
  name=$(basename "$file")
  {
    printf '//-- AUTO-GENERATED FILE - do not edit.\n'
    printf '//-- Source: components/parserDSMR/src/%s - regenerate with scripts/generate-src.sh\n' "$name"
    cat "$file"
  } > "$root/src/$name"
done

# The public core header lives in the component's include/ directory.
{
  printf '//-- AUTO-GENERATED FILE - do not edit.\n'
  printf '//-- Source: components/parserDSMR/include/dsmr_parser.h - regenerate with scripts/generate-src.sh\n'
  cat "$component/include/dsmr_parser.h"
} > "$root/src/dsmr_parser.h"

echo "regenerated src/ from components/parserDSMR/:"
ls "$root/src"