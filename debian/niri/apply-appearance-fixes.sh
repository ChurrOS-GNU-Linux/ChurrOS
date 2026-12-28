#!/usr/bin/env bash
# Aplica solo la revisión visual probada en QEMU al custom-root de Cubic.
# Ejecutar desde el host, NO dentro del chroot; después generar la ISO con Cubic.
set -Eeuo pipefail
[[ $(id -u) == 0 ]] || { echo "Requiere sudo en la terminal del host." >&2; exit 1; }
PROJECT=$(realpath -e -- "${1:?Uso: sudo bash debian/niri/apply-appearance-fixes.sh <proyecto-cubic>}")
ROOT=$(realpath -e -- "$PROJECT/custom-root")
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
[[ "$ROOT" == "$PROJECT/custom-root" && "$ROOT" != / && -x "$ROOT/usr/bin/niri" ]] || {
    echo "Ruta inválida: debe ser el custom-root de ChurrOS." >&2; exit 1;
}
grep -qx 'ID=churros' "$ROOT/etc/os-release" || { echo "No es un chroot de ChurrOS." >&2; exit 1; }
if pgrep -x mksquashfs >/dev/null; then
    echo "Hay un SquashFS en construcción. Espera antes de cambiar el chroot." >&2; exit 1
fi
for p in python3 gnome-icon-theme fonts-font-awesome fonts-noto-core fonts-noto-color-emoji fonts-jetbrains-mono; do
    if [[ $(dpkg-query --admindir="$ROOT/var/lib/dpkg" -W -f='${db:Status-Abbrev}' "$p" 2>/dev/null || true) != ii* ]]; then
        echo "Falta $p en el chroot; usa el instalador completo de Cubic." >&2; exit 1
    fi
done
BACKUP=$(mktemp -d "$PROJECT/appearance-backup.XXXXXX")
copy_file() {
    local src=$1 dest=$2 mode=$3 path
    path=$(realpath -m -- "$ROOT/$dest")
    [[ "$path" == "$ROOT/"* ]] || { echo "Ruta de destino insegura: $dest" >&2; return 1; }
    if [[ -e "$ROOT/$dest" ]]; then
        mkdir -p "$BACKUP/$(dirname "$dest")"
        cp -a -- "$ROOT/$dest" "$BACKUP/$dest"
    else
        printf '%s\n' "$dest" >> "$BACKUP/new-files.txt"
    fi
    install -D -m "$mode" -- "$HERE/rootfs/$src" "$ROOT/$dest"
}
files=(
    etc/skel/.config/waybar/config.jsonc
    etc/skel/.config/waybar/style.css
    etc/skel/.config/niri/config.kdl
    etc/skel/.config/fuzzel/fuzzel.ini
    etc/skel/.config/foot/foot.ini
    etc/skel/.config/wlogout/layout
    etc/skel/.config/wlogout/style.css
    etc/fonts/conf.d/60-churros-emoji.conf
)
for f in "${files[@]}"; do copy_file "$f" "$f" 0644; done
copy_file usr/local/bin/churros-session-menu usr/local/bin/churros-session-menu 0755
copy_file etc/skel/.config/wlogout/layout etc/wlogout/layout 0644
copy_file etc/skel/.config/wlogout/style.css etc/wlogout/style.css 0644
for name in lock logout suspend hibernate shutdown reboot; do
    f="usr/share/churros/wlogout/icons/$name.svg"
    copy_file "$f" "$f" 0644
done
chroot "$ROOT" /usr/bin/niri validate -c /etc/skel/.config/niri/config.kdl
chroot "$ROOT" /usr/bin/fc-cache -f
for family in sans-serif serif monospace; do
    font=$(chroot "$ROOT" /usr/bin/fc-match -f '%{family}' "$family:charset=1f600")
    [[ "$font" == 'Noto Color Emoji' ]] || { echo "Fallback inesperado: $family -> $font" >&2; exit 1; }
done
echo "Correcciones aplicadas. Respaldo: $BACKUP"
echo "Puedes generar la nueva ISO con Next en Cubic."
