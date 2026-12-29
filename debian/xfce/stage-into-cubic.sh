#!/usr/bin/env bash
# Copia la edición XFCE de ChurrOS 2.0 al chroot de un proyecto de Cubic.
# Se ejecuta en el host, con sudo, antes de correr install-in-chroot.sh en la
# terminal de Cubic:
#
#   sudo debian/xfce/stage-into-cubic.sh ~/churros-xfce
#
# Todo lo de XFCE está en trixie: a diferencia de debian/niri no hace falta
# ningún binario compilado aparte.
set -euo pipefail

PROJECT="${1:?Uso: sudo $0 <proyecto-cubic>}"
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
ROOT="$PROJECT/custom-root"
DEST="$ROOT/root/churros-xfce"
ICONS="$REPO/archiso/airootfs/usr/share/icons/hicolor"

[ "$(id -u)" -eq 0 ] || { echo "Necesita sudo (custom-root es de root)." >&2; exit 1; }
[ -d "$ROOT/etc" ] || { echo "$ROOT no parece el chroot de Cubic (¿ya pasaste de la pantalla de la ISO?)." >&2; exit 1; }
grep -qx 'ID=churros' "$ROOT/etc/os-release" ||
    { echo "$ROOT no es la base ChurrOS 2.0 (falta ID=churros en os-release)." >&2; exit 1; }

rm -rf "$DEST"
install -d "$DEST/wallpapers" "$DEST/icons/scalable" "$DEST/icons/128x128"
cp -r "$HERE/rootfs" "$DEST/rootfs"
install -m0644 "$HERE/packages.txt" "$HERE/purge.txt" "$HERE/hidden-apps.txt" "$DEST/"
install -m0755 "$HERE/install-in-chroot.sh" "$DEST/"
install -m0755 "$REPO/debian/check-system-permissions.sh" "$DEST/"
cp -r "$REPO/debian/updates/rootfs" "$DEST/updates-rootfs"
install -m0644 "$REPO"/archiso/airootfs/usr/share/churros/wallpapers/*.png "$DEST/wallpapers/"
install -m0644 "$ICONS/scalable/apps/churros-logo.svg" "$DEST/icons/scalable/"
install -m0644 "$ICONS/128x128/apps/churros-logo.png" "$DEST/icons/128x128/"
# Branding de Calamares: el de la edición Arch (estilo, logos, SVG) con
# branding.desc y show.qml de la variante Debian encima.
install -d "$DEST/calamares-branding"
install -m0644 "$REPO"/installer/calamares/branding/churros/* "$DEST/calamares-branding/"
install -m0644 "$REPO"/debian/calamares-branding/* "$DEST/calamares-branding/"
sed -i 's/@EDITION@/XFCE/g' "$DEST/calamares-branding/show.qml"
# Calamares en btrfs (@ y @home): sin btrfs no hay snapshot antes de actualizar.
install -d "$DEST/calamares-modules"
install -m0644 "$REPO"/debian/calamares-modules/*.conf "$DEST/calamares-modules/"
# sources-final propio: el de Debian duplica debian.sources en sources.list.
install -d "$DEST/calamares-helpers"
install -m0755 "$REPO"/debian/calamares-helpers/calamares-sources-final "$DEST/calamares-helpers/"
install -d "$DEST/calamares-launcher"
install -m0644 "$REPO"/debian/calamares-launcher/calamares-install-debian.desktop "$DEST/calamares-launcher/"
chown -R root:root "$DEST"

echo "Copiado a $DEST ($(du -sh "$DEST" | cut -f1))."
echo "Ahora, en la terminal de Cubic: bash /root/churros-xfce/install-in-chroot.sh"
