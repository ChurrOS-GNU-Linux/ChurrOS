#!/usr/bin/env bash
# Comprueba los dueños y los bits setuid de un sistema ChurrOS 2.0 (Debian).
#
#   debian/check-system-permissions.sh [RAÍZ]     (por defecto, /)
#
# Lo ejecuta install-in-chroot.sh (niri y xfce) al final, dentro del chroot
# de Cubic, y se puede pasar a una raíz extraída en el host (como root).
#
# Por qué: una ISO rehecha a partir de un squashfs extraído sin root
# (`unsquashfs` como usuario) sale con todo el sistema de UID 1000 y sin un
# solo bit setuid. Así se publicó churros-live-niri-2.0-alpha.iso (26 de
# diciembre de 2026): el primer usuario de una instalación es el dueño de
# /usr/bin, /usr/lib y el kernel, y puede hacerse root, y sudo, su, passwd y
# pkexec no funcionan. Cubic extrae como root y no tiene ese problema, pero
# si recibe un árbol ya roto lo empaqueta igual.
#
# Falla (sale con 1) si:
#   - algo fuera de /home, /root y /tmp tiene UID o GID 1000-59999 (de una
#     persona, no del sistema);
#   - sudo, su o passwd (y pkexec, si está) no son de root con modo 4755.
set -euo pipefail

ROOT="${1:-/}"
ROOT="${ROOT%/}"
SETUID=(usr/bin/sudo usr/bin/su usr/bin/passwd)
OPTIONAL_SETUID=(usr/bin/pkexec)
problems=0

[ -d "$ROOT/usr/bin" ] || { echo "ERROR: $ROOT/ no parece la raíz de un sistema" >&2; exit 2; }

# -xdev: dentro del chroot /proc, /sys y /dev son otros sistemas de archivos.
mapfile -t owned < <(find "${ROOT:-/}" -xdev \
    \( -path "$ROOT/home" -o -path "$ROOT/root" -o -path "$ROOT/tmp" -o -path "$ROOT/var/tmp" \) -prune -o \
    \( \( -uid +999 -a -uid -60000 \) -o \( -gid +999 -a -gid -60000 \) \) -print 2>/dev/null | head -n 20)
if [ "${#owned[@]}" -gt 0 ]; then
    total="$(find "${ROOT:-/}" -xdev \
        \( -path "$ROOT/home" -o -path "$ROOT/root" -o -path "$ROOT/tmp" -o -path "$ROOT/var/tmp" \) -prune -o \
        \( \( -uid +999 -a -uid -60000 \) -o \( -gid +999 -a -gid -60000 \) \) -print 2>/dev/null | wc -l)"
    echo "ERROR: $total ficheros del sistema tienen dueño de usuario (UID/GID 1000-59999). Primeros:" >&2
    for path in "${owned[@]}"; do
        path="${path#"$ROOT"}"
        printf '  %s\n' "${path:-/}" >&2
    done
    echo "  El sistema se extrajo sin root: vuelve a empezar desde la ISO base con Cubic." >&2
    problems=1
fi

check_setuid() {
    local file="$1" got
    got="$(stat -c '%u %a' "$ROOT/$file")"
    if [ "$got" != "0 4755" ]; then
        echo "ERROR: /$file no es setuid de root (dueño y modo: $got; tiene que ser 0 4755)" >&2
        problems=1
    fi
}

for file in "${SETUID[@]}"; do
    if [ -e "$ROOT/$file" ]; then
        check_setuid "$file"
    else
        echo "ERROR: falta /$file" >&2
        problems=1
    fi
done
for file in "${OPTIONAL_SETUID[@]}"; do
    if [ -e "$ROOT/$file" ]; then
        check_setuid "$file"
    fi
done

if [ "$problems" -ne 0 ]; then
    exit 1
fi
echo "Dueños y setuid del sistema correctos."
