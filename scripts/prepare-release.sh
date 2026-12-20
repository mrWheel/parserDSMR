#!/bin/sh
# parserDSMR - prepare a new release version
# Date: 2026-12-20 · Build: 1
#
# Usage: ./scripts/prepare-release.sh X.Y.Z
#
# Synchronises every version field with the single authoritative source
# (PROG_VERSION in components/parserDSMR/src/dsmr_parser.c), verifies
# that they all agree, bumps the Date/Build and fileVersion headers of
# the files it edits, and regenerates the Arduino-facing src/ directory:
#
#   components/parserDSMR/src/dsmr_parser.c    PROG_VERSION "vX.Y.Z"
#   components/parserDSMR/idf_component.yml    version: "X.Y.Z"
#   library.properties                         version=X.Y.Z
#   library.json                               "version": "X.Y.Z"
#   components/parserDSMR/examples/*/main/idf_component.yml   ^X.Y.Z
#   README.md, components/parserDSMR/README.md, PUBLISHING.md install lines
#
# It refuses to run on a dirty tree or on a version that is not greater
# than the current one; PlatformIO never allows a published name/version
# combination to be reused. Tagging and publication stay separate,
# explicitly approved steps; this script publishes nothing.
set -eu

root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"

usage()
{
  echo "Usage: $0 X.Y.Z" >&2
  exit 2
}

[ $# -eq 1 ] || usage
new_version=$1

# Validate X.Y.Z without leading zeros or suffixes.
echo "$new_version" | grep -Eq '^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$' || usage

parser_c=components/parserDSMR/src/dsmr_parser.c
manifest=components/parserDSMR/idf_component.yml
lib_properties=library.properties
library_json=library.json

# The authoritative source: PROG_VERSION in the parser source.
current=$(grep -Eo 'PROG_VERSION = "v[0-9.]+"' "$parser_c" | grep -Eo '[0-9][0-9.]*')

[ -n "$current" ] || { echo "Cannot read PROG_VERSION from $parser_c" >&2; exit 1; }

if [ "$new_version" = "$current" ]; then
  echo "Version $current is already set; nothing to do." >&2
  exit 1
fi

# A release version must be greater than the current one.
highest=$(printf '%s\n%s\n' "$current" "$new_version" | sort -V | tail -1)
[ "$highest" = "$new_version" ] || { echo "Version $new_version is not greater than the current $current." >&2; exit 1; }

# Keep the release diff reviewable.
[ -z "$(git status --porcelain)" ] || { echo "Working tree is dirty; commit or stash first." >&2; exit 1; }

today=$(date +%Y-%m-%d)

# Replace a text pattern in a file portably (macOS and GNU sed).
replace_in()
{
  _file=$1
  _pattern=$2
  _replacement=$3
  _tmp=$(mktemp)
  sed -E "s|$_pattern|$_replacement|g" "$_file" > "$_tmp" && mv "$_tmp" "$_file"
}

# Bump the "Date: YYYY-MM-DD · Build: N" header of a source or manifest.
bump_header()
{
  _file=$1
  _build=$(grep -Eo 'Build: [0-9]+' "$_file" | head -1 | grep -Eo '[0-9]+')
  [ -n "$_build" ] || return 0
  replace_in "$_file" "Date: [0-9]{4}-[0-9]{2}-[0-9]{2} · Build: [0-9]+" "Date: $today · Build: $((_build + 1))"
}

# Bump the "fileVersion: [n] DD-MM-YYYY - hh:mm" header of a document.
bump_fileversion()
{
  _file=$1
  _n=$(grep -Eo 'fileVersion: \[[0-9]+\]' "$_file" | head -1 | grep -Eo '[0-9]+')
  [ -n "$_n" ] || return 0
  _now=$(date +%H:%M)
  replace_in "$_file" "fileVersion: \[[0-9]+\] [0-9]{2}-[0-9]{2}-[0-9]{4} - [0-9]{2}:[0-9]{2}" \
    "fileVersion: [$((_n + 1))] $today - $_now"
}

# 1. The authoritative source.
replace_in "$parser_c" 'PROG_VERSION = "v[0-9.]+"' "PROG_VERSION = \"v$new_version\""
bump_header "$parser_c"

# 2. The ESP Component Registry manifest.
replace_in "$manifest" 'version: "[0-9.]+"' "version: \"$new_version\""
bump_header "$manifest"

# 3. The Arduino and PlatformIO manifests.
replace_in "$lib_properties" 'version=[0-9.]+' "version=$new_version"
replace_in "$library_json" '"version": "[0-9.]+"' "\"version\": \"$new_version\""

# 4. The example manifests.
for example_manifest in components/parserDSMR/examples/*/main/idf_component.yml; do
  replace_in "$example_manifest" '"\^[0-9.]+"' "\"^$new_version\""
done

# 5. The install lines and document headers.
for doc in README.md components/parserDSMR/README.md PUBLISHING.md; do
  replace_in "$doc" "parserDSMR\\^[0-9.]+" "parserDSMR^$new_version"
  bump_fileversion "$doc"
done

# 6. Regenerate the Arduino-facing source directory so it can never drift.
./scripts/generate-src.sh >/dev/null

# Verify every field agrees with the requested version.
fail=0
check()
{
  grep -q "$1" "$2" || { echo "MISMATCH: $2 does not contain: $1" >&2; fail=1; }
}

check "PROG_VERSION = \"v$new_version\"" "$parser_c"
check "version: \"$new_version\"" "$manifest"
check "version=$new_version" "$lib_properties"
check "\"version\": \"$new_version\"" "$library_json"

for example_manifest in components/parserDSMR/examples/*/main/idf_component.yml; do
  check "\"^$new_version\"" "$example_manifest"
done

[ $fail -eq 0 ] || { echo "Version fields are inconsistent." >&2; exit 1; }

echo "Release version prepared: $new_version (was $current)"
echo "Updated: $parser_c, $manifest, $lib_properties, $library_json,"
echo "         example manifests and the documentation install lines."
echo "Regenerated: src/ (from the component sources)"
echo
git diff --stat
echo
echo "Next steps (separate, explicitly approved): commit, tag v$new_version,"
echo "publish to the ESP Component Registry and the PlatformIO Registry."