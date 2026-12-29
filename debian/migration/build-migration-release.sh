#!/usr/bin/env bash
#
# Prepara la migración de ChurrOS 1.x (Arch) a ChurrOS 2.0 (Debian) para
# publicarla (docs/migracion-arch-debian.md):
#
#   1. saca el sistema de la ISO 2.0 (live/filesystem.squashfs);
#   2. lo deja como un sistema instalado: sin live-boot, live-config ni
#      Calamares, con grub-efi, btrfs en el initramfs y el paso de primer
#      arranque de la migración (debian/migration/rootfs/);
#   3. lo empaqueta (tar.zst con dueños numéricos, xattrs y ACL);
#   4. escribe migration.json y lo firma con la clave de releases
#      (comentario de confianza "ChurrOS migration manifest").
#
# Uso (en un Debian u otro Linux con apt dentro del chroot, red y sudo):
#
#   CHURROS_RELEASE_SECRET_KEY=~/.churros-keys/churros-release.key \
#       debian/migration/build-migration-release.sh churros-live-niri-2.0.iso
#
# Variables:
#   CHURROS_MIGRATION_TO       versión de destino (def: 2.0)
#   CHURROS_MIGRATION_FROM     "min max" de versiones Arch que la reciben (def: "1.6 1.99")
#   CHURROS_MIGRATION_EDITION  edición (def: niri; solo niri tiene migración hoy)
#   CHURROS_MIGRATION_OUT      salida (def: release/migration/x86_64)
#   CHURROS_RELEASE_SECRET_KEY clave minisign privada (obligatoria)
#   CHURROS_RELEASE_PUBKEY     clave pública para comprobar la firma (def: la del repo)
#
# No sube nada: eso lo hace `scripts/upload-release.py --migration-only`.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
ISO="${1:?Uso: $0 <ISO de ChurrOS 2.0>}"
TO="${CHURROS_MIGRATION_TO:-2.0}"
read -r FROM_MIN FROM_MAX <<< "${CHURROS_MIGRATION_FROM:-1.6 1.99}"
EDITION="${CHURROS_MIGRATION_EDITION:-niri}"
ARCH=x86_64
OUT="${CHURROS_MIGRATION_OUT:-$REPO/release/migration/$ARCH}"
KEY="${CHURROS_RELEASE_SECRET_KEY:-}"
PUBKEY="${CHURROS_RELEASE_PUBKEY:-$REPO/archiso/airootfs/usr/share/churros/churros-release.pubkey}"
NAME="churros-rootfs-$EDITION-$TO-$ARCH.tar.zst"
COMMENT="ChurrOS migration manifest"
# Paquetes de la sesión en vivo que un sistema instalado no lleva.
LIVE_PACKAGES=(live-boot live-boot-doc live-boot-initramfs-tools live-config live-config-doc
    live-config-systemd live-tools live-task-base live-task-localisation
    live-task-localisation-desktop live-task-recommended calamares calamares-settings-debian)
# Lo que hace falta para arrancar desde la migración.
BOOT_PACKAGES=(grub-efi-amd64 efibootmgr btrfs-progs dosfstools)

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

[ -f "$ISO" ] || die "no existe la ISO: $ISO"
if [ -z "$KEY" ] || [ ! -r "$KEY" ]; then
    die "falta CHURROS_RELEASE_SECRET_KEY (clave minisign privada)"
fi
[ -r "$PUBKEY" ] || die "falta la clave pública: $PUBKEY"
for tool in xorriso unsquashfs minisign zstd python3 sudo; do
    command -v "$tool" >/dev/null 2>&1 || die "falta $tool"
done

WORK="$(mktemp -d /var/tmp/churros-migration-build.XXXXXX)"
ROOT="$WORK/root"
MOUNTS=()

cleanup() {
    local m
    for ((i = ${#MOUNTS[@]} - 1; i >= 0; i--)); do
        m="${MOUNTS[$i]}"
        sudo umount -l "$m" 2>/dev/null || true
    done
    sudo rm -rf --one-file-system "$WORK"
}
trap cleanup EXIT

in_root() { sudo chroot "$ROOT" env DEBIAN_FRONTEND=noninteractive LC_ALL=C "$@"; }

echo "==> Sacando el sistema de $ISO"
# xorriso sale con 32 (SORRY) en ISO de Debian aunque extraiga bien: vale
# lo que haya en disco, no el código de salida.
xorriso -osirrox on -indev "$ISO" -extract /live/filesystem.squashfs "$WORK/filesystem.squashfs" >/dev/null 2>&1 || true
[ -s "$WORK/filesystem.squashfs" ] || die "la ISO no trae /live/filesystem.squashfs"
sudo unsquashfs -q -d "$ROOT" "$WORK/filesystem.squashfs" >/dev/null
rm -f "$WORK/filesystem.squashfs"

echo "==> Convirtiendo el sistema en vivo en un sistema instalado"
for m in dev dev/pts proc sys; do
    sudo mount --bind "/$m" "$ROOT/$m"
    MOUNTS+=("$ROOT/$m")
done
sudo cp --remove-destination /etc/resolv.conf "$ROOT/etc/resolv.conf"
# Que apt no arranque servicios dentro del chroot.
printf '#!/bin/sh\nexit 101\n' | sudo tee "$ROOT/usr/sbin/policy-rc.d" >/dev/null
sudo chmod 0755 "$ROOT/usr/sbin/policy-rc.d"

# Sin reindexar los manuales en cada paquete (llena el registro de avisos de
# permisos y no aporta nada): se vuelve a activar al terminar.
MANDB_AUTO="$ROOT/var/lib/man-db/auto-update"
MANDB_WAS_ON=0
if [ -e "$MANDB_AUTO" ]; then
    MANDB_WAS_ON=1
    sudo rm -f "$MANDB_AUTO"
fi
in_root apt-get update -q
# shellcheck disable=SC2016 # formato de dpkg-query, no de bash
mapfile -t INSTALLED_LIVE < <(in_root dpkg-query -W -f='${db:Status-Abbrev} ${Package}\n' "${LIVE_PACKAGES[@]}" 2>/dev/null \
    | awk '$1 == "ii" {print $2}')
if [ "${#INSTALLED_LIVE[@]}" -gt 0 ]; then
    # Si la purga se llevase el login o el escritorio, no se sigue.
    if in_root apt-get -s purge "${INSTALLED_LIVE[@]}" | grep -qE '^Purg (greetd|tuigreet|waybar|network-manager|linux-image-[^ ]+|systemd|sudo)( |$)'; then
        die "quitar los paquetes del Live arrastraría el login, el kernel o systemd"
    fi
    in_root apt-get purge -y -q "${INSTALLED_LIVE[@]}"
fi
in_root apt-get install -y -q --no-install-recommends "${BOOT_PACKAGES[@]}"

# El squashfs de la ISO 2.0 (Cubic) llega sin dueños ni permisos reales: todo
# de UID 1000 y ningún bit setuid (sudo, su, passwd, pkexec...). Se rehacen
# desde los paquetes: primero todo al día (las versiones viejas ya no se
# pueden descargar) y después se reinstala cada paquete que siga en la
# versión del repositorio; dpkg vuelve a poner dueño, modo y capacidades, y
# los scripts de cada paquete, los de sus directorios.
echo "==> Reinstalando los paquetes para recuperar dueños y permisos"
in_root apt-get full-upgrade -y -q --no-install-recommends
# shellcheck disable=SC2016 # formato de dpkg-query, no de bash
mapfile -t REINSTALL < <(in_root dpkg-query -W -f='${db:Status-Abbrev} ${Package}\n' | awk '$1 == "ii" {print $2}')
mapfile -t NOT_IN_REPO < <(in_root apt-cache policy "${REINSTALL[@]}" | awk '
    /^[^ ]/ {pkg = $1; sub(":$", "", pkg)}
    /\*\*\*/ {getline; if ($0 ~ /\/var\/lib\/dpkg\/status/) print pkg}')
if [ "${#NOT_IN_REPO[@]}" -gt 0 ]; then
    echo "AVISO: sin versión en el repositorio (no se reinstalan): ${NOT_IN_REPO[*]}" >&2
    mapfile -t REINSTALL < <(printf '%s\n' "${REINSTALL[@]}" | grep -vxF -f <(printf '%s\n' "${NOT_IN_REPO[@]}"))
fi
in_root apt-get install --reinstall -y -q --no-install-recommends "${REINSTALL[@]}"
sudo rm -rf "$ROOT/usr/lib/live" "$ROOT/var/lib/live"

# El initramfs se hace en el equipo que construye, no en el del usuario:
# btrfs tiene que estar siempre, no solo si el que construye arranca de btrfs.
grep -qx btrfs "$ROOT/etc/initramfs-tools/modules" 2>/dev/null \
    || echo btrfs | sudo tee -a "$ROOT/etc/initramfs-tools/modules" >/dev/null
in_root update-initramfs -u -k all

# Menú visible: es donde está la entrada para volver al sistema anterior.
sudo sed -i -e 's/^GRUB_TIMEOUT=.*/GRUB_TIMEOUT=5/' -e 's/^GRUB_TIMEOUT_STYLE=.*/GRUB_TIMEOUT_STYLE=menu/' "$ROOT/etc/default/grub"
grep -q '^GRUB_TIMEOUT_STYLE=' "$ROOT/etc/default/grub" \
    || echo 'GRUB_TIMEOUT_STYLE=menu' | sudo tee -a "$ROOT/etc/default/grub" >/dev/null

echo "==> Paso de primer arranque de la migración"
sudo install -Dm0755 "$HERE/rootfs/usr/lib/churros/churros-migration-firstboot" \
    "$ROOT/usr/lib/churros/churros-migration-firstboot"
sudo install -Dm0644 "$HERE/rootfs/usr/lib/systemd/system/churros-migration-firstboot.service" \
    "$ROOT/usr/lib/systemd/system/churros-migration-firstboot.service"
in_root systemctl enable churros-migration-firstboot.service
printf '%s\n' "$TO" | sudo tee "$ROOT/etc/churros-version" >/dev/null
printf '%s\n' "$EDITION" | sudo tee "$ROOT/etc/churros-edition" >/dev/null

echo "==> Limpieza"
if [ "$MANDB_WAS_ON" = 1 ]; then
    sudo touch "$MANDB_AUTO"
fi
in_root apt-get clean
sudo rm -f "$ROOT/usr/sbin/policy-rc.d" "$ROOT"/etc/ssh/ssh_host_*
sudo rm -rf "$ROOT"/var/lib/apt/lists/* "$ROOT"/tmp/* "$ROOT"/var/tmp/*
sudo truncate -s 0 "$ROOT/etc/machine-id"
sudo ln -sf ../run/systemd/resolve/stub-resolv.conf "$ROOT/etc/resolv.conf" 2>/dev/null || true
# Diferido (-l): el /sys del chroot puede seguir ocupado por un proceso que
# apt dejó un momento; desaparece del árbol igual y no entra en el tar.
for ((i = ${#MOUNTS[@]} - 1; i >= 0; i--)); do
    sudo umount -l "${MOUNTS[$i]}"
done
MOUNTS=()
for m in dev/pts dev proc sys; do
    if mountpoint -q "$ROOT/$m"; then
        die "$ROOT/$m sigue montado"
    fi
done

# El squashfs de la ISO 2.0 (Cubic) trae ficheros del sistema con dueño UID
# 1000 (/usr/bin, /usr/lib, el kernel...): el primer usuario sería su dueño y
# podría hacerse root. Pasan a root. chown borra setuid/setgid, así que se
# restaura el modo de cada fichero después.
echo "==> Dueños: ficheros del sistema con UID/GID de usuario pasan a root"
sudo python3 - "$ROOT" <<'PY'
import os
import stat
import sys

root = sys.argv[1]
fixed = 0
dev = os.lstat(root).st_dev
def paths():
    # La raíz también: en la ISO 2.0, "./" es de UID 1000 y el tar se la
    # pondría a la raíz del sistema instalado.
    yield root
    for top, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if os.lstat(os.path.join(top, d)).st_dev == dev]
        for name in dirs + files:
            yield os.path.join(top, name)


for path in paths():
    st = os.lstat(path)
    uid = 0 if 1000 <= st.st_uid < 60000 else st.st_uid
    gid = 0 if 1000 <= st.st_gid < 60000 else st.st_gid
    if (uid, gid) == (st.st_uid, st.st_gid):
        continue
    os.lchown(path, uid, gid)
    if not stat.S_ISLNK(st.st_mode):
        os.chmod(path, stat.S_IMODE(st.st_mode))
    fixed += 1
print(f"    {fixed} ficheros corregidos")
PY

# Comprobaciones: nada de usuarios ni autologin del Live, nada del sistema
# de un usuario, y kernel listo.
if [ -n "$(sudo find "$ROOT" -xdev \( -uid +999 -a -uid -60000 \) -print -quit)" ] \
    || [ -n "$(sudo find "$ROOT" -xdev \( -gid +999 -a -gid -60000 \) -print -quit)" ]; then
    die "quedan ficheros del sistema con dueño de usuario (UID/GID 1000-59999)"
fi
if sudo awk -F: '$3 >= 1000 && $3 < 60000 {found=1} END {exit !found}' "$ROOT/etc/passwd"; then
    die "el sistema trae usuarios (UID >= 1000): la migración los crearía en conflicto"
fi
if sudo grep -q '^\[initial_session\]' "$ROOT/etc/greetd/config.toml" 2>/dev/null; then
    die "greetd trae autologin del Live"
fi
for suid in usr/bin/sudo usr/bin/su usr/bin/passwd usr/bin/pkexec; do
    [ "$(sudo stat -c '%u %a' "$ROOT/$suid")" = "0 4755" ] \
        || die "/$suid no es setuid de root: el sistema no podría pedir privilegios"
done
compgen -G "$ROOT/boot/vmlinuz-*" >/dev/null || die "no hay kernel en /boot"
compgen -G "$ROOT/boot/initrd.img-*" >/dev/null || die "no hay initrd en /boot"

echo "==> Empaquetando $NAME"
mkdir -p "$OUT"
sudo tar -C "$ROOT" --numeric-owner --xattrs --xattrs-include='*' --acls \
    -I 'zstd -T0 -12' -cpf "$OUT/$NAME.part" .
sudo chown "$(id -u):$(id -g)" "$OUT/$NAME.part"
mv -f "$OUT/$NAME.part" "$OUT/$NAME"
SHA="$(sha256sum "$OUT/$NAME" | awk '{print $1}')"
SIZE="$(stat -c %s "$OUT/$NAME")"
ROOT_MB="$(sudo du -sm "$ROOT" | awk '{print $1}')"
# Descarga + sistema extraído + margen para que Arch siga funcionando.
MIN_FREE_MB=$(( SIZE / 1048576 + ROOT_MB + 3072 ))

echo "==> migration.json"
CHURROS_TO="$TO" CHURROS_FROM_MIN="$FROM_MIN" CHURROS_FROM_MAX="$FROM_MAX" CHURROS_ARCH="$ARCH" \
CHURROS_EDITION="$EDITION" CHURROS_FILE="$NAME" CHURROS_SHA="$SHA" CHURROS_SIZE="$SIZE" \
CHURROS_FREE="$MIN_FREE_MB" python3 - > "$OUT/migration.json" <<'PY'
import datetime
import json
import os

e = os.environ
print(json.dumps({
    "schema": 1,
    "arch": e["CHURROS_ARCH"],
    "from": {"min": e["CHURROS_FROM_MIN"], "max": e["CHURROS_FROM_MAX"]},
    "to": e["CHURROS_TO"],
    "date": datetime.date.today().isoformat(),
    "editions": {
        e["CHURROS_EDITION"]: {
            "file": e["CHURROS_FILE"],
            "sha256": e["CHURROS_SHA"],
            "size": int(e["CHURROS_SIZE"]),
        }
    },
    "min_free_mb": int(e["CHURROS_FREE"]),
}, indent=2))
PY

echo "==> Firmando (pide la contraseña de la clave)"
rm -f "$OUT/migration.json.minisig"
minisign -S -s "$KEY" -t "$COMMENT" -m "$OUT/migration.json" -x "$OUT/migration.json.minisig"
if ! minisign -V -p "$PUBKEY" -m "$OUT/migration.json" -x "$OUT/migration.json.minisig" \
    | grep -q "Trusted comment: $COMMENT"; then
    # Sin firma que verifique con la clave de los equipos no queda manifiesto
    # que subir: todos los equipos lo rechazarían.
    rm -f "$OUT/migration.json" "$OUT/migration.json.minisig"
    die "la firma no se verifica con $PUBKEY (¿otra clave privada?); no se deja ningún manifiesto"
fi

echo "Listo en $OUT:"
ls -l "$OUT"
