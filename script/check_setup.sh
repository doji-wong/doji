#!/usr/bin/env bash
# Says what Doji needs on this computer, what is missing, and the command that fixes it.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
exec python3 -m doji_linux --check
