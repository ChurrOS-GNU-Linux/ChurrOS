#!/usr/bin/env bash
# Instala la sesión niri de ChurrOS 2.0 dentro del chroot de Cubic
# (Debian 13 trixie). Se ejecuta como root en la terminal de Cubic:
#
#   bash /root/churros-niri/install-in-chroot.sh
#
# stage-into-cubic.sh (en el host) deja antes en /root/churros-niri/:
# este script, packages.txt, rootfs/, wallpapers/ y el binario niri.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
LIMIT_KB=$((7 * 1024 * 1024))

[ "$(id -u)" -eq 0 ] || { echo "Ejecútalo como root (terminal de Cubic)." >&2; exit 1; }
[ -x "$HERE/niri" ] || { echo "Falta $HERE/niri (corre stage-into-cubic.sh en el host)." >&2; exit 1; }

export DEBIAN_FRONTEND=noninteractive

echo "==> Paquetes de trixie"
mapfile -t PKGS < <(grep -vE '^\s*(#|$)' "$HERE/packages.txt")
apt-get update
# Sin recomendados para no pasar de 7 GB; wpasupplicant (wifi) y gvfs
# (papelera/montajes en Thunar) son recomendados que sí hacen falta.
apt-get install -y --no-install-recommends "${PKGS[@]}" wpasupplicant gvfs

echo "==> Purga de basura de Debian (purge.txt)"
mapfile -t PATTERNS < <(grep -vE '^\s*(#|$)' "$HERE/purge.txt")
# Solo lo que sigue instalado: así se puede volver a ejecutar el script.
mapfile -t JUNK < <(dpkg-query -W -f='${db:Status-Abbrev} ${Package}\n' "${PATTERNS[@]}" 2>/dev/null \
    | awk '$1 == "ii" {print $2}')
if [ "${#JUNK[@]}" -gt 0 ]; then
    # Si la purga fuese a llevarse el instalador o el login, no se toca nada.
    if apt-get -s purge "${JUNK[@]}" | grep -qE '^Purg (calamares|greetd|live-boot|task-[a-z-]+)( |$)'; then
        echo "La purga arrastraría Calamares/greetd/live-boot/task-*: revisa purge.txt." >&2
        exit 1
    fi
    apt-get purge -y "${JUNK[@]}"
fi

echo "==> niri"
install -Dm0755 "$HERE/niri" /usr/bin/niri
if [ -x "$HERE/xwayland-satellite" ]; then
    # niri 26.04 lo arranca solo cuando una app X11 lo necesita.
    install -Dm0755 "$HERE/xwayland-satellite" /usr/bin/xwayland-satellite
else
    echo "AVISO: sin xwayland-satellite, las apps X11 no abrirán." >&2
fi

echo "==> Ocultar entradas del lanzador (hidden-apps.txt)"
install -d /usr/local/share/applications
grep -vE '^\s*(#|$)' "$HERE/hidden-apps.txt" | while read -r app; do
    printf '[Desktop Entry]\nType=Application\nName=%s\nHidden=true\nNoDisplay=true\n' "$app" \
        > "/usr/local/share/applications/$app.desktop"
done

echo "==> Configs (skel, greetd, sesión, portal, hook Live)"
# Usuario del greeter que crea el paquete greetd de Debian (_greetd en trixie):
# se lee de su config antes de reemplazarla.
GREETER_USER=$(sed -n 's/^user *= *"\(.*\)"/\1/p' /etc/greetd/config.toml | head -n1)
GREETER_USER=${GREETER_USER:-_greetd}
getent passwd "$GREETER_USER" >/dev/null || { echo "No existe el usuario del greeter: $GREETER_USER" >&2; exit 1; }
cp -r --no-preserve=ownership "$HERE/rootfs/." /
sed -i "s/^user = \"_greetd\"/user = \"$GREETER_USER\"/" /etc/greetd/config.toml
chmod 0755 /usr/bin/niri-session /usr/lib/live/config/0105-churros-greetd \
    /usr/local/bin/pavucontrol /usr/local/bin/celluloid /usr/local/bin/churros-session-menu
chown -R root:root /etc/skel/.config /etc/greetd /usr/lib/systemd/user/niri.service \
    /usr/lib/systemd/user/niri-shutdown.target /usr/share/wayland-sessions/niri.desktop \
    /usr/share/xdg-desktop-portal/niri-portals.conf

# wlogout también tiene un fallback válido si un usuario no tiene ~/.config.
install -Dm0644 /etc/skel/.config/wlogout/layout /etc/wlogout/layout
install -Dm0644 /etc/skel/.config/wlogout/style.css /etc/wlogout/style.css

fc-cache -f >/dev/null

echo "==> Actualizaciones (snapshot antes de apt, versión y edición)"
# package-update-indicator avisa en la bandeja y abre gpk-update-viewer; el
# hook de apt hace un snapshot btrfs antes de cada cambio de paquetes.
cp -r --no-preserve=ownership "$HERE/updates-rootfs/." /
chown root:root /usr/local/sbin/churros-apt-snapshot /etc/apt/apt.conf.d/80churros-snapshot
chmod 0755 /usr/local/sbin/churros-apt-snapshot
chmod 0644 /etc/apt/apt.conf.d/80churros-snapshot
VERSION=$(sed -n 's/^ *version: *"\(.*\)"$/\1/p' "$HERE/calamares-branding/branding.desc")
[ -n "$VERSION" ] || { echo "No encuentro la versión en calamares-branding/branding.desc." >&2; exit 1; }
printf '%s\n' "$VERSION" > /etc/churros-version
printf 'niri\n' > /etc/churros-edition
# Nada se instala solo: ni unattended-upgrades ni actualizaciones automáticas
# de PackageKit (la base de Debian no las trae; si alguna vez las trajera, se
# quitan aquí).
if dpkg-query -W -f='${db:Status-Abbrev}' unattended-upgrades 2>/dev/null | grep -q '^ii'; then
    apt-get purge -y unattended-upgrades
fi

echo "==> Fondos"
install -d /usr/share/churros/wallpapers
install -m0644 "$HERE"/wallpapers/*.png /usr/share/churros/wallpapers/

echo "==> Logo de ChurrOS (icono del instalador)"
install -Dm0644 "$HERE/icons/scalable/churros-logo.svg" /usr/share/icons/hicolor/scalable/apps/churros-logo.svg
install -Dm0644 "$HERE/icons/128x128/churros-logo.png" /usr/share/icons/hicolor/128x128/apps/churros-logo.png
gtk-update-icon-cache -q -f /usr/share/icons/hicolor || true

echo "==> Calamares con el branding de ChurrOS"
rm -rf /etc/calamares/branding/churros
install -d /etc/calamares/branding/churros
install -m0644 "$HERE"/calamares-branding/* /etc/calamares/branding/churros/
sed -i -E 's/^branding:[[:space:]]*.*/branding: churros/' /etc/calamares/settings.conf
grep -qx 'branding: churros' /etc/calamares/settings.conf ||
    { echo "No pude poner branding: churros en /etc/calamares/settings.conf" >&2; exit 1; }

# btrfs por defecto con / en @ y /home en @home (partition.conf, mount.conf):
# churros-apt-snapshot necesita btrfs para el snapshot antes de actualizar.
install -m0644 "$HERE"/calamares-modules/partition.conf "$HERE"/calamares-modules/mount.conf /etc/calamares/modules/
grep -qx 'defaultFileSystemType: "btrfs"' /etc/calamares/modules/partition.conf ||
    { echo "Calamares no quedó en btrfs por defecto" >&2; exit 1; }

# El sources-final de Debian escribe un sources.list con los mismos
# repositorios que debian.sources (apt: "configured multiple times").
SOURCES_FINAL=/usr/share/calamares/helpers/calamares-sources-final
dpkg-divert --local --rename --divert "$SOURCES_FINAL.debian" --add "$SOURCES_FINAL" >/dev/null
install -m0755 "$HERE/calamares-helpers/calamares-sources-final" "$SOURCES_FINAL"

# Lanzador "Install ChurrOS" con el logo de ChurrOS en vez de "Install Debian".
LAUNCHER=/usr/share/applications/calamares-install-debian.desktop
dpkg-divert --local --rename --divert "$LAUNCHER.debian" --add "$LAUNCHER" >/dev/null
install -m0644 "$HERE/calamares-launcher/calamares-install-debian.desktop" "$LAUNCHER"
grep -qx 'Name=Install ChurrOS' "$LAUNCHER" ||
    { echo "No pude poner el lanzador Install ChurrOS" >&2; exit 1; }

echo "==> Servicios"
systemctl enable greetd.service
systemctl --global enable waybar.service
systemctl set-default graphical.target
systemctl enable NetworkManager.service bluetooth.service 2>/dev/null || true

echo "==> Comprobación de la config de niri"
niri validate -c /etc/skel/.config/niri/config.kdl

echo "==> Lo que Calamares quita al instalar"
# Calamares (packages.conf) quita live-boot, live-config, live-task-* y
# calamares-settings-debian con autoremove: se va todo lo que solo ellos
# traían. Se simula aquí lo mismo; si se llevara algo de packages.txt
# (sudo: la instalación aborta; cryptsetup: un disco cifrado no abre), la
# ISO no se construye.
mapfile -t LIVE_PKGS < <(sed -n "s/^ *- '\([^']*\)'$/\1/p" /etc/calamares/modules/packages.conf)
[ "${#LIVE_PKGS[@]}" -gt 0 ] || { echo "No encuentro qué quita Calamares en packages.conf" >&2; exit 1; }
SIMULATION=$(apt-get -s --purge --auto-remove remove "${LIVE_PKGS[@]}")
LOST=$(sed -n 's/^Purg \([^ ]*\).*/\1/p' <<<"$SIMULATION" | grep -Fx -f <(printf '%s\n' "${PKGS[@]}") || true)
if [ -n "$LOST" ]; then
    printf "Al instalar, Calamares quitaría paquetes de packages.txt: %s\n" "$(tr "\n" " " <<<"$LOST")" >&2
    exit 1
fi

echo "==> Dueños y setuid del sistema"
# Una ISO rehecha desde un squashfs extraído sin root sale con todo de UID
# 1000 y sin setuid (sudo no funciona y el primer usuario es dueño de /usr).
# Antes de la limpieza, que borra $HERE.
bash "$HERE/check-system-permissions.sh" /

echo "==> Limpieza"
apt-get clean
rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/*
rm -rf "$HERE"

USED_KB=$(du -sx --exclude=/proc --exclude=/sys --exclude=/dev / | awk '{print $1}')
printf '==> Tamaño del sistema: %s MB (límite %s MB)\n' "$((USED_KB / 1024))" "$((LIMIT_KB / 1024))"
if [ "$USED_KB" -ge "$LIMIT_KB" ]; then
    echo "AVISO: pasa de 7 GB; Cubic se va a quejar." >&2
    exit 2
fi
echo "Listo. Sal de la terminal de Cubic y sigue con Next."
