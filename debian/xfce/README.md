# ChurrOS 2.0 XFCE (Debian 13 + Cubic)

La edición XFCE sobre la base nueva: la ISO `churros-live-2.0-alpha-amd64`
(Debian 13 trixie sin escritorio, con Calamares, live-config y la marca
ChurrOS). Todo lo de XFCE está en los repos de trixie; no hay binarios
aparte como en `debian/niri`.

| Pieza | Elección | Por qué |
|---|---|---|
| Login | LightDM + lightdm-gtk-greeter | live-config (`0100-lightdm`) y Calamares (`displaymanager`) ya lo configuran |
| Sesión | `xfce` (X11) | `lightdm.conf.d/50-churros.conf` |
| Compositor | el de xfwm4 | picom encima de xfwm4 son dos compositores |
| Polkit | mate-polkit | polkit-gnome no está en trixie; se arranca con `/etc/xdg/autostart` |
| Fondo | `churros-xfce-wallpaper` (primer inicio) | xfdesktop lo guarda por nombre de salida RandR |
| Volumen / brillo | plugin pulseaudio / xfce4-power-manager | no se repiten en los atajos |
| Actualizaciones | package-update-indicator + gpk-update-viewer (PackageKit) | aviso en la bandeja, instala solo si el usuario acepta; snapshot btrfs antes ([actualizaciones-debian.md](../../docs/actualizaciones-debian.md)) |
| Instalador | Calamares 3.3 de trixie con `branding: churros` | `debian/calamares-branding/` (versión 2.0, slideshow Debian) sobre el estilo de `installer/calamares/branding/churros/`; lo comparten niri y XFCE |
| Lanzador del instalador | «Install ChurrOS» con `churros-logo` | `debian/calamares-launcher/` reemplaza con `dpkg-divert` el «Install Debian» de calamares-settings-debian (menú e icono del escritorio); `TryExec` lo oculta tras instalar |

## Archivos

- `packages.txt`: paquetes de trixie (se instalan sin recomendados).
- `purge.txt`, `hidden-apps.txt`: basura de Debian que se purga u oculta del menú.
- `rootfs/`: se copia tal cual sobre `/` del chroot (skel, LightDM, autostart).
- `stage-into-cubic.sh`: en el host, copia todo al `custom-root` del proyecto.
- `install-in-chroot.sh`: en la terminal de Cubic, instala y deja la imagen lista.

Las pruebas están en `tests/static/test_debian_xfce_desktop.py` y las
mutaciones en `tests/mutations/mutations.d/debian-xfce-desktop.toml`. El
branding de Calamares, en `tests/static/test_debian_calamares_branding.py` y
`tests/mutations/mutations.d/debian-calamares-branding.toml`.

## Generar la ISO

1. `cubic`, proyecto `~/churros-xfce`, ISO original
   `churros-live-2.0-alpha-amd64-2026.12.23.iso`. Siguiente hasta la terminal.
2. En una terminal del host, desde la raíz del repo:
   `sudo debian/xfce/stage-into-cubic.sh ~/churros-xfce`
3. En la terminal de Cubic: `bash /root/churros-xfce/install-in-chroot.sh`
   Al final comprueba dueños y setuid (`check-system-permissions.sh`): si
   algo del sistema es de un usuario o `sudo` no es setuid de root, para.
   Antes simula lo que quita Calamares al instalar (`live-*` y su
   autoremove): si se llevara algo de `packages.txt`, también para. En la base
   Debian, `sudo`, `cryptsetup` o `lvm2` venían como automáticos y la
   instalación abortaba en "Refusing to remove sudo"
   (`tests/static/test_debian_calamares_cleanup.py`). Deja además Calamares en
   btrfs por defecto (`debian/calamares-modules/`, ver
   [Actualizaciones de 2.0](../../docs/actualizaciones-debian.md)), sin
   repetir en `sources.list` los repositorios de `debian.sources`
   (`debian/calamares-helpers/`) y con `cryptsetup-initramfs` en la imagen,
   para que un disco cifrado no dependa del repo de la ISO ni de Internet.
4. Siguiente en Cubic sin tocar la lista de paquetes ni el kernel; compresión
   zstd o xz y Generate. La ISO queda en `~/churros-xfce/`.
5. Antes de publicarla: `./churros test --iso ~/churros-xfce/<ISO>`.

Nunca rehagas la ISO a partir de un squashfs extraído con `unsquashfs` como
usuario: sale con todo el sistema de tu UID y sin setuid (así salió
`churros-live-niri-2.0-alpha.iso`). Cubic extrae como root.
