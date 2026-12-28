#!/bin/bash
# Builds the package and installs it.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
[ "$(id -u)" -ne 0 ] || { echo "Run this as yourself, without sudo. It asks for your password when it needs it." >&2; exit 1; }

./build.sh
# From a folder apt's own user can read.
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
chmod 755 "$tmp"
cp "dist/krisppy-services_$(cat VERSION)_all.deb" "$tmp/krisppy-services.deb"
sudo apt-get install -y --reinstall "$tmp/krisppy-services.deb"
echo "Services is in your apps. In a terminal: krisppy-services"
