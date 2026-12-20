#!/bin/sh
# parserDSMR - stage and pack the PlatformIO library package
# Date: 2026-12-20 · Build: 1
#
# Stages a clean, self-contained PlatformIO library directory from the
# authoritative sources and packs it with pio pkg pack:
#
#   library.json   - PlatformIO manifest (copy of the repository root one)
#   src/           - regenerated portable core + handwritten Arduino adapter
#                    + a guarded copy of the ESP-IDF UART adapter (the
#                    ESP-IDF framework build compiles src/ recursively;
#                    Arduino builds skip the guarded copy)
#   examples/      - PlatformIO example projects built from the Arduino
#                    sketches (Arduino framework environments)
#   LICENSE        - GPL-3.0-or-later
#   README.md      - the component README
#
# The package is source-only; the ESP-IDF component with its CMakeLists,
# adapter/ and include/ trees stays in the repository and is published to
# the ESP Component Registry separately.
#
# Set PIO to a PlatformIO Core executable; it defaults to the project venv.
set -eu

root=$(cd "$(dirname "$0")/.." && pwd)
component="$root/components/parserDSMR"
stage="${TMPDIR:-/tmp}/parserdsr-pio/parserDSMR"
pio=${PIO:-$HOME/.venvs/parserdsr-pio/bin/pio}

rm -rf "$stage"
mkdir -p "$stage"

# Regenerate the shared core so the package can never drift from the
# component sources.
"$root/scripts/generate-src.sh" >/dev/null

cp -R "$root/src" "$stage/src"
cp "$root/library.json" "$stage/library.json"

# The ESP-IDF UART adapter ships as a guarded copy under src/ so the
# PlatformIO ESP-IDF framework build (which compiles src/ recursively via
# lib_deps) includes it, while Arduino builds skip it through the guard.
# The authoritative adapter stays in the component directory; the package
# itself is source-only (no CMakeLists, no separate include/ tree).
mkdir -p "$stage/src/espidf"
cp "$component/include/dsmr_uart_esp32.h" "$stage/src/dsmr_uart_esp32.h"
{
  echo '#ifndef ARDUINO'
  echo ''
  cat "$component/adapter/dsmr_uart_esp32.c"
  echo ''
  echo '#endif //-- ARDUINO'
} > "$stage/src/espidf/dsmr_uart_esp32.c"

cp "$root/LICENSE" "$stage/LICENSE"
cp "$component/README.md" "$stage/README.md"

# Stage the PlatformIO example projects from the Arduino sketches. The
# examples build against the library they ship with (file://../..).
for example in BasicParser P1Reader AdvancedParser; do
  mkdir -p "$stage/examples/$example/src"
  cp "$root/examples/$example/$example.ino" "$stage/examples/$example/src/$example.ino"
  cat > "$stage/examples/$example/platformio.ini" <<EOF
; $example - parserDSMR PlatformIO example (Arduino framework).
; Build:   pio run -e esp32dev        (or esp32-s3 / nodemcuv2)
; Upload:  pio run -e esp32dev -t upload
; Monitor: pio device monitor
[env:esp32dev]
platform = espressif32
board = esp32dev
framework = arduino
monitor_speed = 115200
lib_deps = file://../..

[env:esp32-s3]
platform = espressif32
board = esp32-s3-devkitc-1
framework = arduino
monitor_speed = 115200
lib_deps = file://../..

[env:nodemcuv2]
platform = espressif8266
board = nodemcuv2
framework = arduino
monitor_speed = 115200
lib_deps = file://../..
EOF
done

echo "staged PlatformIO package at: $stage"

# Pack from the staged directory. The tarball — the publishable artifact —
# lands in the repository's dist/ folder; the staged directory itself stays
# outside the repository tree so arduino-lint never sees its .ino examples.
mkdir -p "$root/dist/platformio"
(cd "$stage" && "$pio" pkg pack)
mv "$stage"/parserDSMR-*.tar.gz "$root/dist/platformio/"
ls -la "$root/dist/platformio/"