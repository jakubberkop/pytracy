#!/bin/bash
# Builds the Tracy CLI tools used by tests/test_capture.py from a Tracy
# checkout. Prefers the vendored checkout at ./tracy (scripts/vendor_tracy.sh),
# then a checkout created by setup.py during a previous build, and clones
# one as a last resort.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ -d "$REPO_ROOT/tracy" ]; then
	TRACY_SRC="$REPO_ROOT/tracy"
elif [ -d "$REPO_ROOT/build/tools/tracy-src" ]; then
	TRACY_SRC="$REPO_ROOT/build/tools/tracy-src"
else
	# Checkouts left behind by setup.py builds (per-interpreter build dirs).
	TRACY_SRC="$(ls -d "$REPO_ROOT"/build/temp.*/tracy 2>/dev/null | head -n1 || true)"
fi

if [ -z "${TRACY_SRC:-}" ] || [ ! -d "$TRACY_SRC" ]; then
	echo "No Tracy checkout found. Cloning v0.14.1..." >&2
	TRACY_SRC="$REPO_ROOT/build/tools/tracy-src"
	git clone --depth 1 --branch v0.14.1 https://github.com/wolfpld/tracy "$TRACY_SRC"
fi

echo "Using Tracy source: $TRACY_SRC"

NPROC="$(nproc 2>/dev/null || echo 4)"
BUILD_DIR="$REPO_ROOT/build/tools/capture"
EXPORT_DIR="$REPO_ROOT/build/tools/csvexport"

cmake -S "$TRACY_SRC/capture" -B "$BUILD_DIR" -DCMAKE_BUILD_TYPE=Release
cmake --build "$BUILD_DIR" -j "$NPROC"

cmake -S "$TRACY_SRC/csvexport" -B "$EXPORT_DIR" -DCMAKE_BUILD_TYPE=Release
cmake --build "$EXPORT_DIR" -j "$NPROC"

echo "Done:"
ls "$BUILD_DIR"/tracy-capture-daemon* "$EXPORT_DIR"/tracy-csvexport*
