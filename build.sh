#!/bin/bash
# Makes dist/krisppy-services_<version>_all.deb. Needs nothing beyond what Ubuntu Desktop comes with.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
version=$(cat VERSION)
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT

install -d "$root/DEBIAN"
install -D -m 644 -t "$root/usr/share/krisppy-services" app/*.py app/style.css VERSION
install -D -m 644 -t "$root/usr/share/krisppy-services/icons" app/icons/*.svg
install -D -m 755 bin/krisppy-services "$root/usr/bin/krisppy-services"
install -D -m 644 -t "$root/usr/share/applications" data/local.krisppy.Services.desktop
install -D -m 644 -t "$root/usr/share/icons/hicolor/scalable/apps" data/local.krisppy.Services.svg

cat > "$root/DEBIAN/control" <<END
Package: krisppy-services
Version: $version
Architecture: all
Maintainer: Itzkrisppy <275197237+Itzkrisppy@users.noreply.github.com>
Section: admin
Priority: optional
Depends: python3, python3-gi, gir1.2-gtk-4.0 (>= 4.14), gir1.2-adw-1 (>= 1.8), systemd
Description: Shows what systemd runs, and why something does not run
 A window with all services of the computer and of your account: their state,
 log, unit file, processes and connections. It never changes a service.
END
chmod -R u=rwX,go=rX "$root"
mkdir -p dist
dpkg-deb --root-owner-group --build "$root" "dist/krisppy-services_${version}_all.deb"
