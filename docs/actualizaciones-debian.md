# Actualizaciones en ChurrOS 2.0 (Debian)

Cómo se actualiza ChurrOS 2.0 (Debian 13, ediciones niri y XFCE). Para ChurrOS 1.x (Arch) ver [Release](release.md#7-bundle-ota) y `churros-update-utils`; para pasar de 1.x a 2.0, [Migración](migracion-arch-debian.md).

## Qué ve el usuario

1. Una vez al día, `package-update-indicator` pregunta a PackageKit si hay actualizaciones de los repositorios de Debian. Si las hay, aparece un icono en la bandeja: la de waybar en niri y el área de notificación del panel en XFCE.
2. Al pulsarlo se abre **Actualizaciones de software** (`gpk-update-viewer`), con la lista de paquetes y sus versiones. También está en el menú de aplicaciones.
3. **Nada se instala solo.** El usuario pulsa *Instalar* y PackageKit pide la contraseña de administrador (polkit, agente de MATE). Si la imagen base trajese `unattended-upgrades`, `install-in-chroot.sh` lo quita.

## Snapshot antes de cada cambio

`/etc/apt/apt.conf.d/80churros-snapshot` hace que apt llame a `/usr/local/sbin/churros-apt-snapshot` antes de que dpkg toque el sistema. Vale para la ventana de actualizaciones (PackageKit usa apt), para `apt` en la terminal y para cualquier otra herramienta que pase por apt.

- **En btrfs** hace un snapshot de solo lectura del subvolumen de la raíz en `@snapshots/apt-AAAAMMDD-HHMMSS` y conserva los 5 más recientes (`CHURROS_SNAPSHOT_KEEP`). No toca otros snapshots, como los de ChurrOS 1.x en un equipo migrado. Si no puede hacerlo, por ejemplo con el disco lleno, sale con error y apt no instala nada.
- **Sin btrfs** (ext4) no hace nada: no hay a dónde volver.
- **Dentro de un chroot** (Cubic, `debian/migration/build-migration-release.sh`) no hace nada: la `/` que se ve ahí es la del equipo que construye.
- Una orden de apt puede llamar a dpkg varias veces; si hay un snapshot de hace menos de 2 minutos, no hace otro.

Volver a un snapshot es manual de momento: desde la sesión en vivo, montar el subvolumen principal (`subvolid=5`), apartar el subvolumen de la raíz y poner en su lugar una copia escribible del snapshot (`btrfs subvolume snapshot @snapshots/apt-… @debian`).

## En la ISO

`debian/updates/` es común a las dos ediciones:

| Fichero | Qué hace |
|---------|----------|
| `rootfs/usr/local/sbin/churros-apt-snapshot` | El snapshot de arriba. |
| `rootfs/etc/apt/apt.conf.d/80churros-snapshot` | El hook de apt. |

`stage-into-cubic.sh` lo copia al proyecto de Cubic e `install-in-chroot.sh` lo instala. Además, `install-in-chroot.sh`:

- instala `packagekit`, `package-update-indicator` y `gnome-package-updater` (están en `packages.txt` de cada edición);
- escribe `/etc/churros-version`, con el `version` de `debian/calamares-branding/branding.desc`, y `/etc/churros-edition`;
- en niri, el `config.kdl` de skel lanza `package-update-indicator`; en XFCE lo arranca su entrada de `/etc/xdg/autostart`.

## Lo que falta

- **Actualizar lo propio de ChurrOS.** Las configuraciones de skel, `churros-session-menu`, los fondos… se actualizan regenerando la ISO. Lo natural en Debian es un paquete `churros-desktop` en un repositorio apt firmado, que esta misma ventana instalaría.
- **Restaurar un snapshot desde el menú de arranque o desde una aplicación.**

Las pruebas están en `tests/static/test_debian_updates.py` y las mutaciones en `tests/mutations/mutations.d/debian-actualizaciones.toml`.
