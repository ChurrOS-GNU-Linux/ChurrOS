#!/usr/bin/env bash
# Copia la sesión niri de ChurrOS 2.0 al chroot de un proyecto de Cubic.
# Se ejecuta en el host, con sudo, antes de correr install-in-chroot.sh en la
# terminal de Cubic:
#
#   sudo debian/niri/stage-into-cubic.sh ~/churros-niri /ruta/al/niri [/ruta/al/xwayland-satellite]
#
# El segundo argumento es el binario de niri 26.04 compilado para trixie
# (niri no está en Debian 13). Se le quitan los símbolos de depuración.
set -euo pipefail

PROJECT="${1:?Uso: $0 <proyecto-cubic> <binario-niri>}"
NIRI_BIN="${2:?Uso: $0 <proyecto-cubic> <binario-niri>}"
# Opcional: binario de xwayland-satellite (tampoco está en trixie). Sin él,
# las apps X11 no abren.
XWS_BIN="${3:-}"
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
ROOT="$PROJECT/custom-root"
DEST="$ROOT/root/churros-niri"

[ "$(id -u)" -eq 0 ] || { echo "Necesita sudo (custom-root es de root)." >&2; exit 1; }
[ -d "$ROOT/etc" ] || { echo "$ROOT no parece el chroot de Cubic." >&2; exit 1; }
[ -x "$NIRI_BIN" ] || { echo "No encuentro el binario niri: $NIRI_BIN" >&2; exit 1; }

rm -rf "$DEST"
install -d "$DEST/wallpapers"
cp -r "$HERE/rootfs" "$DEST/rootfs"
install -m0644 "$HERE/packages.txt" "$HERE/purge.txt" "$HERE/hidden-apps.txt" "$DEST/"
if [ -n "$XWS_BIN" ]; then
    [ -x "$XWS_BIN" ] || { echo "No encuentro xwayland-satellite: $XWS_BIN" >&2; exit 1; }
    strip --strip-debug -o "$DEST/xwayland-satellite" "$XWS_BIN"
fi
install -m0755 "$HERE/install-in-chroot.sh" "$DEST/"
install -m0755 "$REPO/debian/check-system-permissions.sh" "$DEST/"
cp -r "$REPO/debian/updates/rootfs" "$DEST/updates-rootfs"
# Branding de Calamares: el de la edición Arch (estilo, logos, SVG) con
# branding.desc y show.qml de la variante Debian encima.
install -d "$DEST/calamares-branding"
install -m0644 "$REPO"/installer/calamares/branding/churros/* "$DEST/calamares-branding/"
install -m0644 "$REPO"/debian/calamares-branding/* "$DEST/calamares-branding/"
sed -i 's/@EDITION@/Niri/g' "$DEST/calamares-branding/show.qml"
# Calamares en btrfs (@ y @home): sin btrfs no hay snapshot antes de actualizar.
install -d "$DEST/calamares-modules"
install -m0644 "$REPO"/debian/calamares-modules/*.conf "$DEST/calamares-modules/"
# sources-final propio: el de Debian duplica debian.sources en sources.list.
install -d "$DEST/calamares-helpers"
install -m0755 "$REPO"/debian/calamares-helpers/calamares-sources-final "$DEST/calamares-helpers/"
install -d "$DEST/calamares-launcher"
install -m0644 "$REPO"/debian/calamares-launcher/calamares-install-debian.desktop "$DEST/calamares-launcher/"
install -d "$DEST/icons/scalable" "$DEST/icons/128x128"
install -m0644 "$REPO"/archiso/airootfs/usr/share/icons/hicolor/scalable/apps/churros-logo.svg "$DEST/icons/scalable/"
install -m0644 "$REPO"/archiso/airootfs/usr/share/icons/hicolor/128x128/apps/churros-logo.png "$DEST/icons/128x128/"
install -m0644 "$REPO"/archiso/airootfs/usr/share/churros/wallpapers/*.png "$DEST/wallpapers/"
strip --strip-debug -o "$DEST/niri" "$NIRI_BIN"
chmod 0755 "$DEST/niri"
chown -R root:root "$DEST"

echo "Copiado a $DEST ($(du -sh "$DEST" | cut -f1))."
echo "Ahora, en la terminal de Cubic: bash /root/churros-niri/install-in-chroot.sh"
