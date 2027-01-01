#!/bin/bash
# Builds the Tracy CLI tools used by tests/test_capture.py, from the Tracy
# submodule, into build/tools.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TRACY_SRC="$REPO_ROOT/3rdparty/tracy"

if [ ! -f "$TRACY_SRC/CMakeLists.txt" ]; then
	echo "Tracy is missing. Run: git submodule update --init" >&2
	exit 1
fi

NPROC="$(nproc 2>/dev/null || echo 4)"
BUILD_DIR="$REPO_ROOT/build/tools/capture"
EXPORT_DIR="$REPO_ROOT/build/tools/csvexport"

for pair in "capture $BUILD_DIR" "csvexport $EXPORT_DIR"; do
	read -r tool dir <<< "$pair"
	# A cache made from another source directory makes cmake fail.
	if [ -f "$dir/CMakeCache.txt" ] && ! grep -q "3rdparty/tracy/$tool" "$dir/CMakeCache.txt"; then
		rm -rf "$dir"
	fi
done

cmake -S "$TRACY_SRC/capture" -B "$BUILD_DIR" -DCMAKE_BUILD_TYPE=Release
cmake --build "$BUILD_DIR" -j "$NPROC"

cmake -S "$TRACY_SRC/csvexport" -B "$EXPORT_DIR" -DCMAKE_BUILD_TYPE=Release
cmake --build "$EXPORT_DIR" -j "$NPROC"

echo "Done:"
ls "$BUILD_DIR"/tracy-capture-daemon* "$EXPORT_DIR"/tracy-csvexport*
