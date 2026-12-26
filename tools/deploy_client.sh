#!/bin/sh
# Copy the client to a mounted CIRCUITPY volume.
# Usage: tools/deploy_client.sh [/Volumes/CIRCUITPY]
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${1:-/Volumes/CIRCUITPY}"
cp "$ROOT/client/code.py" "$ROOT/client/net.py" "$ROOT/client/palette.py" \
     "$ROOT/client/config.py" "$DEST/"
[ -f "$DEST/settings.toml" ] || cp "$ROOT/client/settings.toml.example" "$DEST/settings.toml"
sync
echo "deployed code.py net.py palette.py config.py to $DEST"
echo "note: after any rgbmatrix run, a soft reload fails with 'MTX_CLK in use' - hard reset the board."
