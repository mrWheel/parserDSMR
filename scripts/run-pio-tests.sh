#!/bin/sh
# parserDSMR - run the PlatformIO build matrix and adapter tests
# Date: 2026-12-20 · Build: 1
#
# Builds the test sources under test/platformio/ against the staged
# PlatformIO package. PlatformIO resolves file:// library paths reliably
# only as absolute paths, so this script assembles temporary project
# directories with an absolute lib_deps path and runs every environment.
# Used locally and by the CI workflow.
#
# Set PIO to a PlatformIO Core executable; it defaults to "pio" on PATH.
set -eu

root=$(cd "$(dirname "$0")/.." && pwd)
pio=${PIO:-pio}

# Stage and pack the package so the tests always run against current sources.
"$root/scripts/package-platformio.sh" >/dev/null
package="${TMPDIR:-/tmp}/parserdsr-pio/parserDSMR"

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
failed=0

# --- build matrix: every supported framework/platform combination ---
mkdir -p "$work/matrix/src"
cp "$root/test/platformio/matrix/main.cpp" "$work/matrix/src/main.cpp"
cat > "$work/matrix/platformio.ini" <<EOF
[env:esp32dev-arduino]
platform = espressif32
board = esp32dev
framework = arduino
lib_deps = file://$package

[env:esp32s3-arduino]
platform = espressif32
board = esp32-s3-devkitc-1
framework = arduino
lib_deps = file://$package

[env:nodemcuv2-arduino]
platform = espressif8266
board = nodemcuv2
framework = arduino
lib_deps = file://$package

[env:esp32dev-espidf]
platform = espressif32
board = esp32dev
framework = espidf
lib_deps = file://$package

[env:esp32s3-espidf]
platform = espressif32
board = esp32-s3-devkitc-1
framework = espidf
lib_deps = file://$package
EOF

for env in esp32dev-arduino esp32s3-arduino nodemcuv2-arduino esp32dev-espidf esp32s3-espidf; do
  echo "=== matrix: $env ==="
  (cd "$work/matrix" && "$pio" run -e "$env") || failed=1
done

# --- ESP-IDF adapter availability through lib_deps ---
mkdir -p "$work/adapter/src"
cp "$root/test/platformio/adapter/main.cpp" "$work/adapter/src/main.cpp"
cat > "$work/adapter/platformio.ini" <<EOF
[env:esp32dev-espidf]
platform = espressif32
board = esp32dev
framework = espidf
lib_deps = file://$package
EOF

echo "=== adapter: esp32dev-espidf ==="
(cd "$work/adapter" && "$pio" run -e esp32dev-espidf) || failed=1

# --- the staged BasicParser example builds standalone ---
echo "=== staged example: BasicParser ==="
(cd "$package/examples/BasicParser" && "$pio" run -e esp32dev) || failed=1

if [ "$failed" -ne 0 ]; then
  echo "PlatformIO tests FAILED" >&2
  exit 1
fi

echo "All PlatformIO tests passed."