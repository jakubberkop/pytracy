#!/bin/bash
# Builds the Tracy CLI tools used by tests/test_capture.py from a Tracy
# checkout (defaults to the one cloned by setup.py during the last build).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TRACY_SRC="${TRACY_SRC:-$REPO_ROOT/build/temp.linux-x86_64-cpython-313/tracy}"

if [ ! -d "$TRACY_SRC" ]; then
	TRACY_SRC="$REPO_ROOT/build/temp.linux-x86_64-cpython-311/tracy"
fi

if [ ! -d "$TRACY_SRC" ]; then
	echo "No Tracy checkout found. Cloning v0.14.1..." >&2
	TRACY_SRC="$REPO_ROOT/build/tools/tracy-src"
	git clone --depth 1 --branch v0.14.1 https://github.com/wolfpld/tracy "$TRACY_SRC"
fi

echo "Using Tracy source: $TRACY_SRC"

cmake -S "$TRACY_SRC/capture" -B "$REPO_ROOT/build/tools/capture" -DCMAKE_BUILD_TYPE=Release
cmake --build "$REPO_ROOT/build/tools/capture" -j "$(nproc)"

cmake -S "$TRACY_SRC/csvexport" -B "$REPO_ROOT/build/tools/csvexport" -DCMAKE_BUILD_TYPE=Release
cmake --build "$REPO_ROOT/build/tools/csvexport" -j "$(nproc)"

echo "Done:"
echo "  $REPO_ROOT/build/tools/capture/tracy-capture-daemon"
echo "  $REPO_ROOT/build/tools/csvexport/tracy-csvexport"
