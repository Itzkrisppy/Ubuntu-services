#!/bin/bash
# Removes the package.
set -euo pipefail
[ "$(id -u)" -ne 0 ] || { echo "Run this as yourself, without sudo." >&2; exit 1; }
sudo apt-get remove -y krisppy-services
rm -rf "${XDG_STATE_HOME:-$HOME/.local/state}/krisppy-services"
