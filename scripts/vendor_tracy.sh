#!/bin/bash
# Fetches the Tracy client sources into ./tracy so that builds work without
# git/network access at package-build time. setup.py prefers this vendored
# checkout automatically, and the sdist command requires it (MANIFEST.in
# packages it into source distributions).
#
# Usage: scripts/vendor_tracy.sh [tag]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TAG="${1:-v0.14.1}"
DEST="$REPO_ROOT/tracy"

if [ -d "$DEST" ]; then
	echo "Tracy already vendored at $DEST"
	exit 0
fi

git clone --depth 1 --branch "$TAG" https://github.com/wolfpld/tracy "$DEST"
echo "Vendored Tracy $TAG into $DEST"
