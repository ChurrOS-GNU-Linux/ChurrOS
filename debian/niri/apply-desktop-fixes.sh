#!/usr/bin/env bash
# Apply only the three verified desktop fixes to an existing Cubic chroot.
# sudo debian/niri/apply-desktop-fixes.sh ~/churros-niri
set -Eeuo pipefail
project=${1:?Uso: sudo $0 /ruta/proyecto-cubic}
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
root=$(realpath -e -- "$project/custom-root")
[[ $(id -u) -eq 0 ]] || { echo "Autoriza sudo en tu terminal local." >&2; exit 1; }
[[ "$root" != / && "$root" == */custom-root && -f "$project/cubic.conf" && -x "$root/usr/bin/niri" && -f "$root/usr/lib/systemd/user/waybar.service" ]] ||
  { echo "El destino no es un chroot Cubic de ChurrOS Niri." >&2; exit 1; }
files=(
  usr/share/xdg-desktop-portal/niri-portals.conf
  etc/skel/.config/niri/config.kdl
  etc/skel/.config/foot/foot.ini
)
for file in "${files[@]}"; do
  [[ -f "$here/rootfs/$file" && -f "$root/$file" && ! -L "$root/$file" ]] ||
    { echo "Falta el archivo esperado: $file" >&2; exit 1; }
done
backup=$(mktemp -d "$project/desktop-fixes-backup.XXXXXX")
for file in "${files[@]}"; do
  install -D -m 0644 "$root/$file" "$backup/$file"
  install -D -o root -g root -m 0644 "$here/rootfs/$file" "$root/$file"
  cmp "$here/rootfs/$file" "$root/$file"
done
systemctl --root="$root" --global enable waybar.service
echo "Correcciones instaladas. Copias originales: $backup"
echo "Puedes regenerar la ISO desde Cubic."
