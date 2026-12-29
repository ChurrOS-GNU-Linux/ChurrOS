# Migración de ChurrOS (Arch) a ChurrOS 2.0 (Debian)

Cómo pasan los usuarios de ChurrOS 1.x (Arch) a ChurrOS 2.0 (Debian 13) desde **Ajustes > Actualizaciones**, como si fuera una actualización más, sin perder sus datos. Hoy solo existe para la **edición niri en x86_64**.

El código no tiene issue aprobado todavía, como pide [Principios](principios.md) para un programa nuevo. Toca código privilegiado (`churros-update-utils`, la regla polkit, los scripts de publicación), que necesita revisión de una persona distinta de quien lo escribió antes de publicar la migración.

## Experiencia de usuario

1. En Ajustes > Actualizaciones aparece el grupo **ChurrOS 2.0** solo si el servidor publica una migración para la edición y la versión del equipo. Hoy solo la hay para niri: un XFCE o un servidor no ve nada.
2. Si el equipo no cumple algún requisito, Ajustes dice cuál y no ofrece el botón.
3. **Nunca se instala sola.** «Actualizar a ChurrOS 2.0» abre un diálogo que explica qué cambia y qué se conserva. Después `pkexec` pide la contraseña de administrador. El timer diario no la instala ni la anuncia.
4. Mientras se descarga y se prepara, el equipo sigue funcionando. El registro de la página muestra el progreso, como en una actualización normal.
5. Al terminar aparece «Reiniciar ahora». El equipo arranca en ChurrOS 2.0. El primer arranque tarda un par de minutos más.
6. Mientras no se haya reiniciado, «Cancelar la actualización a ChurrOS 2.0» lo deshace todo.

## Cómo funciona

Nunca se convierte `/` en caliente. Las instalaciones de ChurrOS usan btrfs con `@` (raíz) y `@home` ([mount.conf](../installer/calamares/modules/mount.conf)). La migración construye la raíz Debian en un subvolumen nuevo, `@debian`, y comparte `@home` sin copiarlo. El `@` de Arch no se modifica.

### Arch: `churros-update-utils`

`churros-update-utils` tiene tres órdenes nuevas. El bundle OTA ya puede actualizar ese script y `churros-settings`, así que llegan a los equipos con una actualización normal. Su lista de rutas permitidas no cambia.

| Orden | Quién | Qué hace |
|-------|-------|----------|
| `migrate-check` | Ajustes, como el usuario, sin pkexec | Descarga `migration.json` y su firma, y las verifica. Comprueba edición, versión y requisitos del equipo. La primera línea de salida es `DISPONIBLE <versión> <bytes>` (seguida de líneas `BLOQUEO <motivo>`), `PREPARADA <versión>` o `NO_DISPONIBLE <motivo>`. |
| `migrate` | Ajustes, por `churros-pkexec` (`AUTH_ADMIN_KEEP`) | Hace la migración completa (pasos de abajo). |
| `migrate-cancel` | Ajustes, por `churros-pkexec` (`AUTH_ADMIN_KEEP`) | Borra `@debian`, la entrada de GRUB, el fichero de la ESP, el snapshot de `/home` y lo descargado. |

Pasos de `migrate`:

1. **Comprobar.** Se exige todo esto:
   - Edición con entrada en el manifiesto y versión instalada dentro de `from`.
   - x86_64 y no estar en la sesión en vivo.
   - `/` en btrfs, en el subvolumen `@`, y `/home` en `@home` del mismo sistema de archivos.
   - Disco sin cifrar.
   - Arranque UEFI, con la ESP en `/boot/efi`.
   - `min_free_mb` libres.
   - Cargador conectado o batería al 50 % o más.
2. **Descargar.** Se descarga el rootfs a `/var/lib/churros/migration/` y se comprueba su SHA-256. Si un intento anterior lo dejó descargado y la suma coincide, se reutiliza.
3. **Snapshot.** Snapshot de solo lectura de `@home` (`@home-antes-de-churros-2.0-<fecha>`). Si falla, no se sigue.
4. **Raíz nueva.** Se crea `@debian`. Su `/boot` se marca sin COW ni compresión antes de extraer, como `shellprocess@boot-nocow` en Calamares, porque GRUB no lee kernels comprimidos con zstd. Después se extrae el rootfs conservando dueños numéricos, xattrs y ACL.
5. **Adaptar** (`merge_identity`, `copy_system_settings`, `write_fstab`):
   - **Usuarios.** Los humanos (UID 1000-59999) pasan con su UID, su GID y su hash de contraseña. `wheel` pasa a `sudo` y `network` a `netdev`. Un grupo principal de sistema (`users`, que es 984 en Arch y 100 en Debian) toma el GID de Debian. Un shell que Debian no tiene pasa a `/bin/bash`. Si un nombre o identificador choca, se aborta sin escribir nada.
   - **Equipo.** Nombre del equipo, `machine-id`, zona horaria, idioma (se genera en el primer arranque), teclado (`/etc/default/keyboard`, que niri lee si su bloque `xkb` está vacío), conexiones de NetworkManager con sus claves, emparejados Bluetooth y claves SSH del equipo.
   - **fstab.** `/` en `@debian` y `/home` en `@home`. De la fstab de Arch solo pasan la ESP y el swap: otros subvolúmenes, como `/var/cache`, son de Arch.
   - **Vuelta atrás.** `/etc/grub.d/41_churros_arch` es una entrada para arrancar el Arch anterior.
   - **Para el primer arranque.** La lista `pacman -Qqe` y el fichero `pending`.
6. **Arranque a prueba.** Se escribe un bloque en `/boot/grub/custom.cfg` de Arch, que GRUB lee sin regenerar `grub.cfg`, con la entrada «ChurrOS 2.0 (Debian)». Además se crea `churros-migracion.env` en la raíz de la ESP con `churros_try=1`. GRUB no puede escribir en btrfs, pero sí en FAT: en el siguiente arranque pone `churros_try=0` y arranca Debian. Es **un solo intento**.
7. Se borra lo descargado (varios GB) y el estado queda `preparada`.

Si algo falla entre los pasos 2 y 7, todo se deshace: `@debian`, la entrada de GRUB, el fichero de la ESP y el snapshot. Lo descargado se queda para no tener que bajarlo otra vez.

### Debian: primer arranque

`churros-migration-firstboot.service` solo corre si existe `/var/lib/churros/migration/pending`, así que en una instalación normal no hace nada. Corre antes de greetd y hace esto:

1. Genera el idioma que usaba Arch (`locale-gen`).
2. Instala el GRUB de Debian en la ESP: `--bootloader-id=ChurrOS-Debian` más la ruta de respaldo `EFI/BOOT/BOOTX64.EFI`. Después ejecuta `update-grub`, que incluye la entrada «ChurrOS 1.x (Arch, sistema anterior)». **Solo esto confirma la migración.** Si falla, el servicio falla, `pending` se queda y el siguiente arranque vuelve a Arch.
3. En cada home trabaja como el propio usuario (`runuser`), para que un enlace simbólico no pueda convertir esto en una escritura de root. Las carpetas de `~/.config` que ChurrOS 2.0 trae en `/etc/skel/.config` (niri, waybar, foot, fuzzel, mako, gtk…) pasan a `~/.arch-old/config/` y se copia la de 2.0. Lo demás de `~/.config`, los documentos y los datos de las aplicaciones no se tocan. En `~/.arch-old/` quedan `LEEME.txt` y `paquetes-arch.txt`.
4. Borra el fichero de la ESP y marca `completada` en el `@` de Arch. Así, si se vuelve a arrancar Arch, Ajustes ya no ofrece la migración y `migrate-cancel` se niega a borrar el sistema nuevo.

El registro queda en `/var/log/churros-migration.log`.

## Vuelta atrás

- **Antes de reiniciar:** «Cancelar la actualización» (`migrate-cancel`). El Arch no se ha tocado.
- **Debian no llega a confirmar** (no arranca, se cuelga o falla el paso 2): el siguiente arranque vuelve a Arch solo, porque `churros_try` ya vale 0. Ajustes sigue mostrando la migración como preparada, y se puede cancelar.
- **Después de confirmar:** en el menú de GRUB, «ChurrOS 1.x (Arch, sistema anterior)» arranca el `@` intacto. El `@home` lo habrá usado ya Debian. El snapshot de solo lectura del paso 3 guarda cómo estaba. Por ahora el `@` de Arch y el snapshot se borran a mano (`btrfs subvolume delete`), nunca automáticamente.

## Qué no se conserva o falta todavía

- **El escritorio de Arch.** ChurrOS 2.0 usa waybar y tuigreet, no Noctalia ni ReGreet. La configuración de Arch queda guardada en `~/.arch-old/config/`, pero no se aplica.
- **Programas de pacman y yay.** Solo queda la lista. No hay tabla de equivalencias que los reinstale.
- **Flatpak y CUPS.** La imagen 2.0 no los trae. Las apps Flatpak del usuario siguen en su home, pero no hay `flatpak` para abrirlas.
- **Perfiles de Firefox.** Debian lleva Firefox ESR, más viejo que el Firefox de Arch, y puede negarse a abrir un perfil creado por una versión más nueva. No está resuelto.
- **Actualizaciones en ChurrOS 2.0.** La imagen 2.0 no trae `churros-settings` ni `churros-update-utils` (son de Arch). Antes de publicar la migración, 2.0 necesita su propio sistema de actualizaciones, o el usuario llega a un sistema que no le avisa de nada.
- **Discos cifrados, BIOS, ext4 y particionado manual.** No se migran en el sitio.

## Publicar la migración

Primero hay que publicar un bundle OTA normal (1.6.x) con este código. Hasta entonces, los equipos no tienen ni `migrate-check` ni la pantalla de Ajustes.

### 1. Construir el rootfs y el manifiesto

`debian/migration/build-migration-release.sh` toma la ISO 2.0 de la edición, que genera Cubic (ver `debian/niri/`), y hace esto:

1. Saca `live/filesystem.squashfs`.
2. En un chroot quita live-boot, live-config y Calamares, instala `grub-efi-amd64`, `efibootmgr`, `btrfs-progs` y `dosfstools`, añade btrfs al initramfs y lo regenera.
3. **Rehace dueños y permisos.** Una ISO rehecha desde un squashfs extraído sin root (como `churros-live-niri-2.0-alpha.iso`) llega con unos 79.000 ficheros del sistema de UID 1000 y sin ningún bit setuid: el primer usuario sería dueño de `/usr/bin` y `sudo` no funcionaría. Las ISO de Cubic ya no pueden salir así (`debian/check-system-permissions.sh`, `./churros test --iso`), pero el script no se fía de la ISO que recibe. El script pone todo al día (`apt-get full-upgrade`) y reinstala cada paquete (`apt-get install --reinstall`), lo que devuelve dueños, modos y capacidades desde los `.deb`. Lo que no viene de ningún paquete y sigue con UID/GID 1000-59999 pasa a root, conservando setuid/setgid. Aborta si queda algo así o si `sudo`, `su`, `passwd` y `pkexec` no son `0 4755`.
4. Instala el paso de primer arranque y escribe `/etc/churros-version` y `/etc/churros-edition`.
5. Comprueba que no quedan usuarios con UID 1000 o más ni autologin del Live.
6. Empaqueta en `tar.zst`, escribe `migration.json` y lo firma.

Hace falta Debian u otro Linux con sudo y red, porque apt corre dentro del chroot. Además se necesitan `xorriso`, `squashfs-tools`, `zstd` y `minisign`, y unos 15 GB libres en `/var/tmp`. En un i5-3210M tarda unos 40 minutos, casi todos en la reinstalación de los 1.684 paquetes.

La ISO tiene que ser la de la edición con su perfil completo (`debian/niri`: greetd, tuigreet, waybar, niri) y pasar `./churros test --iso`. La `churros-live-niri-2.0-alpha.iso` del 26 de diciembre es una versión anterior sin ese perfil: con ella el sistema migrado arranca en una consola de texto.

```bash
CHURROS_RELEASE_SECRET_KEY=~/.churros-keys/churros-release.key \
    debian/migration/build-migration-release.sh churros-live-niri-2.0.iso
```

El resultado queda en `release/migration/x86_64/`: `churros-rootfs-niri-2.0-x86_64.tar.zst`, `migration.json` y `migration.json.minisig`. La firma usa la misma clave que `updates.json` (`FAEC06AD6400A2FE`), con el comentario de confianza `ChurrOS migration manifest`. El cliente exige ese comentario, así que un `updates.json` firmado no pasa por manifiesto de migración. Variables:

- `CHURROS_MIGRATION_TO`: versión de destino (2.0 por defecto).
- `CHURROS_MIGRATION_FROM`: versiones de origen como `"min max"` (`"1.6 1.99"` por defecto).
- `CHURROS_MIGRATION_EDITION`: edición (niri por defecto).
- `CHURROS_MIGRATION_OUT`: carpeta de salida.

El manifiesto:

```json
{
  "schema": 1,
  "arch": "x86_64",
  "from": { "min": "1.6", "max": "1.99" },
  "to": "2.0",
  "date": "AAAA-MM-DD",
  "editions": {
    "niri": { "file": "churros-rootfs-niri-2.0-x86_64.tar.zst", "sha256": "<sha256>", "size": 0 }
  },
  "min_free_mb": 12000
}
```

`min_free_mb` lo calcula el script: descarga, más sistema extraído, más 3 GB de margen. Una edición sin entrada **no cae a niri**, aunque `parse_manifest` sí lo haga con las actualizaciones normales. Añadir XFCE es construir su rootfs y añadir su entrada, sin tocar el cliente.

### 2. Subirlo

```bash
python3 scripts/upload-release.py --migration-only
```

Antes de pedir la contraseña del servidor comprueba la firma, el comentario y que cada rootfs tenga el tamaño y el SHA-256 del manifiesto. Después sube a `download.churroslinux.org/churros/x86_64/` el rootfs, la firma y el manifiesto, en ese orden: el manifiesto va el último para que nadie lo vea antes de que esté el rootfs.

### 3. Retirarla

Borra `migration.json` del servidor. `migrate-check` recibe un 404 y Ajustes deja de mostrar el grupo. Los equipos que ya la prepararon pueden terminarla o cancelarla.

## Pruebas

- `tests/static/test_migracion_debian.py` (en `./churros test`) cubre lo siguiente:
  - El manifiesto: estricto, sin caer a niri, con su rango de versiones, la firma real con minisign y el comentario.
  - Los requisitos del equipo.
  - Usuarios, contraseña y grupos.
  - fstab, red, idioma, teclado y hora.
  - El bloque de GRUB de un solo intento.
  - Las órdenes admitidas.
  - El primer arranque: confirma solo con su GRUB y guarda el escritorio de Arch.
  - La regla polkit y la subida.
- `tests/mutations/mutations.d/migracion-debian.toml` lista las regresiones que esas pruebas tienen que detectar.
- `scripts/test-polkit-rules.js` admite `migrate` y `migrate-cancel` por argv exacto, y nada más.
- `cargo test -p churros-settings` comprueba que Ajustes solo interpreta una salida de `migrate-check` coherente.

### Prueba en QEMU (manual, 28 de diciembre de 2026)

Con la ISO 1.6 niri publicada, instalada con Calamares por `tests/vm/install_e2e.py`, y el rootfs construido con este script desde `churros-live-niri-2.0-alpha.iso` y firmado con una clave desechable. Un servidor HTTPS en el host hacía de `download.churroslinux.org`.

- **Arch (1.6).** Ajustes muestra el grupo ChurrOS 2.0. `migrate-check` como usuario dice `DISPONIBLE`, sin bloqueos. `migrate` como root terminó en 350 s: descarga de 2,4 GB, SHA-256, snapshot de `@home`, `@debian`, usuarios y entrada de GRUB.
- **Primer arranque.** GRUB de Arch arrancó Debian una vez. El servicio de primer arranque generó el idioma, instaló el GRUB de Debian (`EFI/ChurrOS-Debian` y `EFI/BOOT`) con la entrada de Arch (kernel CachyOS) y marcó la migración como completada en los dos sistemas.
- **Sistema migrado.** Mismo usuario y UID, misma contraseña, en `sudo`. `sudo` es `root 4755`. El Wi-Fi guardado, el teclado `latam`, los documentos y el perfil de Firefox siguen ahí. La configuración de niri de Arch está en `~/.arch-old/config/`. Se inició sesión en la consola con la contraseña de Arch.
- **Vuelta atrás.** Con el initrd de Debian roto a propósito, el primer arranque no llegó a ningún sistema y el siguiente volvió solo a Arch: el journal de Arch no tiene ningún arranque entre los dos. Desde Arch, `migrate-check` decía `PREPARADA` y `migrate-cancel` borró `@debian`, el snapshot de `@home`, el fichero de la ESP y el bloque de `custom.cfg`.
- **Segundo arranque.** Con la migración confirmada, Debian arranca desde su propio GRUB.
- **Fallos que encontró y ya están corregidos.** El estado en `/var/lib/churros/migration` era 0700: Ajustes no veía «preparada» y la lista de paquetes no llegaba a `~/.arch-old`. La ISO venía sin setuid y con dueños de usuario: el script de la migración lo rehace, y las ISO nuevas lo comprueban al generarse.
- **No probado.** El escritorio gráfico tras migrar (esa ISO, anterior al perfil actual, no trae greetd ni waybar; hay que repetir la prueba con la ISO niri actual). Hardware real. Discos con más de un usuario.

Falta convertirla en `./churros test --migrate`. Hasta entonces, se repite a mano antes de publicar con cada ISO 2.0 nueva.
