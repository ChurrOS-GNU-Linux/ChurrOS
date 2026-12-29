# Actualizaciones en ChurrOS 2.0 (Debian)

Cómo se actualiza ChurrOS 2.0 (Debian 13, ediciones niri y XFCE). Para ChurrOS 1.x (Arch) ver [Release](release.md#7-bundle-ota) y `churros-update-utils`; para pasar de 1.x a 2.0, [Migración](migracion-arch-debian.md).

## Qué ve el usuario

1. Una vez al día, `package-update-indicator` pregunta a PackageKit si hay actualizaciones de los repositorios de Debian. Si las hay, aparece un icono en la bandeja: la de waybar en niri y el área de notificación del panel en XFCE.
2. Al pulsarlo se abre **Actualizaciones de software** (`gpk-update-viewer`), con la lista de paquetes y sus versiones. También está en el menú de aplicaciones.
3. **Nada se instala solo.** El usuario pulsa *Instalar* y PackageKit pide la contraseña de administrador (polkit, agente de MATE). Si la imagen base trajese `unattended-upgrades`, `install-in-chroot.sh` lo quita.

## Snapshot antes de cada cambio

`/etc/apt/apt.conf.d/80churros-snapshot` hace que apt llame a `/usr/local/sbin/churros-apt-snapshot` antes de que dpkg toque el sistema. Vale para la ventana de actualizaciones (PackageKit usa apt), para `apt` en la terminal y para cualquier otra herramienta que pase por apt.

- **En btrfs** hace un snapshot de solo lectura del subvolumen de la raíz en `@snapshots/apt-AAAAMMDD-HHMMSS` y conserva los 5 más recientes (`CHURROS_SNAPSHOT_KEEP`). No toca otros snapshots, como los de ChurrOS 1.x en un equipo migrado. Si no puede hacerlo, por ejemplo con el disco lleno, sale con error y apt no instala nada.
- **Sin btrfs** (ext4) no hace nada: no hay a dónde volver. Por eso Calamares instala en btrfs por defecto, con `/` en `@` y `/home` en `@home` (`debian/calamares-modules/`); ext4 sigue disponible si alguien lo elige.
- **Dentro de un chroot** (Cubic, `debian/migration/build-migration-release.sh`) no hace nada: la `/` que se ve ahí es la del equipo que construye.
- Una orden de apt puede llamar a dpkg varias veces; si hay un snapshot de hace menos de 2 minutos, no hace otro.

Volver a un snapshot es manual de momento. Como root, desde el propio sistema o desde una sesión en vivo, se monta el subvolumen principal, se aparta la raíz y se pone en su lugar una copia escribible del snapshot. Al reiniciar, GRUB y `fstab` montan `@` por su nombre:

```bash
mount -o subvolid=5 /dev/<partición-btrfs> /mnt
mv /mnt/@ /mnt/@antes-de-volver
btrfs subvolume snapshot /mnt/@snapshots/apt-AAAAMMDD-HHMMSS /mnt/@
umount /mnt
reboot
```

En un equipo migrado desde 1.x el subvolumen de la raíz es `@debian`, no `@`. `/home` está en `@home` y no cambia. Cuando todo vaya bien, `@antes-de-volver` se puede borrar con `btrfs subvolume delete`.

## Prueba en QEMU

Probado el 28 de diciembre de 2026 con una ISO niri hecha con el flujo de Cubic (`stage-into-cubic.sh` e `install-in-chroot.sh` sobre `churros-live-2.0-alpha-amd64-2026.12.23.iso`). Se instaló con Calamares en un disco vacío, con las opciones por defecto, y el sistema se dejó sin Internet: solo veía un repositorio apt de prueba, firmado con una clave desechable y servido desde el anfitrión.

- Calamares propone btrfs y crea `@` y `@home`. La instalación termina sin quitar `sudo`, `pkexec` ni `cryptsetup`.
- `apt-get install` desde la terminal hace antes `@snapshots/apt-…` (solo lectura).
- Con la versión 1.1 de un paquete de prueba publicada, `package-update-indicator` la detecta en su primera comprobación (3 minutos después de iniciar sesión, si la caché tiene más de un día). Cambia el icono de la bandeja y muestra una notificación con «Install Updates».
- Desde el menú del icono se abre la ventana de PackageKit, que lista la actualización. Instalar pide la contraseña con el agente polkit de MATE. El snapshot se hace un segundo antes de que dpkg cambie nada y guarda la versión 1.0.
- Volver a ese snapshot con los pasos de arriba y reiniciar deja otra vez la 1.0, con la raíz escribible y sin unidades fallidas.
- El 29 de diciembre, con la ISO que ya lleva `cryptsetup-initramfs`, `sources-final` propio y Calamares maximizado en niri, se instaló con «Encrypt system» y sin Internet en el Live. El botón Instalar se ve a 1280×800 y la instalación termina. El sistema pide la frase una vez, en GRUB, y la clave de `/crypto_keyfile.bin` en el initramfs abre el disco. `sources.list` queda solo con la nota, `apt-get update` con Internet no da avisos y el snapshot funciona sobre `/dev/mapper/luks-…`.

## En la ISO

`debian/updates/` es común a las dos ediciones:

| Fichero | Qué hace |
|---------|----------|
| `rootfs/usr/local/sbin/churros-apt-snapshot` | El snapshot de arriba. |
| `rootfs/etc/apt/apt.conf.d/80churros-snapshot` | El hook de apt. |

`debian/calamares-modules/` (`partition.conf` y `mount.conf`) deja Calamares en btrfs por defecto con los subvolúmenes `@` y `@home`. La base Debian no trae `partition.conf` y Calamares usaba ext4.

`debian/calamares-helpers/calamares-sources-final` sustituye (con `dpkg-divert`) al de `calamares-settings-debian`. El de Debian escribía un `/etc/apt/sources.list` con los mismos repositorios que ya trae `/etc/apt/sources.list.d/debian.sources`, y apt avisaba en cada actualización de que estaban configurados dos veces. Ahora, si el sistema instalado tiene `debian.sources`, `sources.list` queda solo con una nota; si no, se usa el de Debian.

`stage-into-cubic.sh` lo copia al proyecto de Cubic e `install-in-chroot.sh` lo instala. Además, `install-in-chroot.sh`:

- instala `packagekit`, `package-update-indicator`, `gnome-package-updater` y `btrfs-progs` (están en `packages.txt` de cada edición);
- copia `partition.conf` y `mount.conf` a `/etc/calamares/modules/`;
- escribe `/etc/churros-version`, con el `version` de `debian/calamares-branding/branding.desc`, y `/etc/churros-edition`;
- en niri, el `config.kdl` de skel lanza `package-update-indicator`; en XFCE lo arranca su entrada de `/etc/xdg/autostart`.

## Lo que falta

- **Actualizar lo propio de ChurrOS.** Las configuraciones de skel, `churros-session-menu`, los fondos… se actualizan regenerando la ISO. Lo natural en Debian es un paquete `churros-desktop` en un repositorio apt firmado, que esta misma ventana instalaría.
- **Restaurar un snapshot desde el menú de arranque o desde una aplicación.**

Las pruebas están en `tests/static/test_debian_updates.py` y las mutaciones en `tests/mutations/mutations.d/debian-actualizaciones.toml`.
