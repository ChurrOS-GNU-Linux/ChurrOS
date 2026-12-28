# Migración de ChurrOS (Arch) a ChurrOS 2.0 (Debian)

**Estado: diseño, no implementado.** Describe cómo llevar a los usuarios de ChurrOS basado en Arch (1.x) a ChurrOS 2.0 basado en Debian 13 desde **Ajustes > Actualizaciones**, como si fuera una actualización más. Antes de escribir código hace falta un issue aprobado según [Principios](principios.md) (cuenta como programa nuevo) y revisión humana ajena al autor de todo lo que toque código privilegiado (`churros-update-utils`, reglas polkit).

## Experiencia de usuario

1. En Ajustes > Actualizaciones aparece "ChurrOS 2.0 (Debian)" **solo en la edición niri** por ahora. El timer diario solo avisa, como cualquier actualización ([#142](https://github.com/ChurrOS-GNU-Linux/ChurrOS/issues/142)).
2. **Nunca se instala sola.** El usuario la acepta con un botón y un diálogo que dice qué cambia (la base del sistema, no sus datos), cuánto espacio necesita y cuánto tarda. Pide su contraseña por `pkexec`, como cualquier actualización.
3. La instalación usa la misma pantalla y la misma barra de progreso que una actualización normal. Por debajo se construye el sistema Debian mientras el Arch sigue funcionando.
4. Al terminar, "Reiniciar ahora". El equipo arranca en ChurrOS Debian con sus datos, su usuario, su red y sus personalizaciones.

## Por qué sí se puede, y por qué no con el bundle OTA

El bundle OTA ([Release](release.md#7-bundle-ota)) solo escribe las rutas de `ALLOWED_PREFIXES` y `ALLOWED_FILES` de `churros-update-utils`. No sirve para cambiar de distro y su lista **no se amplía**. La migración es otro artefacto, con su propio manifiesto, que reutiliza lo difícil: firma minisign, comprobación de `arch`, SHA-256 y snapshot previo.

Lo que la hace segura es que **no se convierte `/` en caliente**. Se construye una raíz Debian nueva al lado, en un subvolumen btrfs, y se arranca una sola vez a prueba. Las instalaciones usan btrfs con `@` y `@home` ([mount.conf](../installer/calamares/modules/mount.conf)), así que `@home` se comparte y no se copia.

## Cómo funciona por debajo

Todo lo hace `churros-update-utils migrate` como root, con el Arch en marcha. Hasta el reinicio el sistema Arch no se modifica, salvo un subvolumen nuevo y una entrada de arranque.

| Paso | Qué hace | Si falla |
|------|----------|----------|
| 1. Comprobar | Edición niri, x86_64, `/` btrfs con `@` y `@home`, UEFI, sin cifrado de disco, espacio libre (`min_free_mb`), AC o batería suficiente, red. | No empieza y dice qué bloquea. |
| 2. Descargar | `migration.json` con firma minisign; luego el rootfs Debian (la imagen que ya genera Cubic, en `squashfs`) y su SHA-256. Se guarda con `chattr +C +m`. | Se borra lo descargado. |
| 3. Snapshot | Snapshot de solo lectura de `@home` y del `@` de Arch. | No se instala nada (como hoy). |
| 4. Raíz nueva | Crea el subvolumen `@debian` y descomprime el rootfs. Sin red ni `debootstrap`. | Se borra `@debian`. |
| 5. Adaptar | Carga la identidad y la configuración del equipo en `@debian` (ver abajo). | Se borra `@debian`. |
| 6. Arranque a prueba | Escribe una entrada en `/boot/grub/custom.cfg` (GRUB la lee sin regenerar nada) y usa `grub-reboot`: **arranca Debian una sola vez**. El arranque por defecto sigue siendo Arch. | Se retira la entrada. |
| 7. Reinicio | El usuario reinicia. | |
| 8. Primer arranque Debian | Un servicio de un solo uso valida el sistema y lo confirma: instala GRUB de Debian en la ESP, fija el arranque por defecto, renombra `@` a `@arch-old`, y deja una entrada "ChurrOS (Arch, anterior)". | Ver "Vuelta atrás". |

El estado se guarda en `/var/lib/churros/migration/state.json`; cada paso comprueba la fase antes de actuar y es repetible.

## Qué se conserva

- **`@home` entero**, sin tocar. Es el mismo subvolumen en los dos sistemas.
- **Identidad.** Usuarios, UID/GID y grupos humanos tal cual estaban (para que los ficheros de `@home` sigan siendo suyos), contraseñas, `sudo`, nombre del equipo, `machine-id`, zona horaria, idioma y teclado. La contraseña no se vuelve a pedir: el usuario ya se autenticó para aceptar la actualización y es el mismo equipo.
- **Red y dispositivos.** Conexiones de NetworkManager (Wi-Fi y VPN con sus claves), emparejados Bluetooth, impresoras de CUPS, claves SSH del equipo.
- **Personalizaciones.** `~/.config` se mantiene. Como niri 26.04 y su configuración son los mismos en las dos bases, lo normal es que funcione tal cual. Después del primer arranque, `niri validate` comprueba la configuración del usuario; si no valida, esa carpeta pasa a `~/.arch-old/` y se aplica la de Debian. Nada se borra.
- **Apps.** Flatpak (sistema y usuario) se conserva, porque no depende de la distro. De `pacman -Qqe` se guarda la lista en `~/.arch-old/paquetes-explicitos.txt`; una tabla de equivalencias reinstala en Debian las que tengan paquete y avisa de las que no (AUR, `yay`).

## Qué puede salir mal

- **Apps más nuevas en Arch que en Debian.** Debian estable lleva versiones más viejas. Un perfil de Firefox o Thunderbird creado por una versión más nueva puede negarse a abrirse en una más vieja. Hay que medir qué apps lo hacen y decidir si se envían por Flatpak.
- **ChurrOS Debian necesita su propio sistema de actualizaciones.** Hoy `churros-update-utils` llama a pacman y al snapshot de pacman. Si Debian 2.0 no tiene un equivalente (apt, snapshot y `updates.json` propios) antes de migrar, se migra a un sistema que no sabe actualizarse. Es **requisito previo**, no una mejora.
- **Initramfs y hardware.** El initramfs de Debian se genera en la imagen, no en el equipo. Hay que usar `MODULES=most` y probar en hardware real, no solo en QEMU.
- **Disco cifrado, particionado manual, ext4 o BIOS.** No se migra en el sitio; el diálogo lo dice y no ofrece el botón.
- **Espacio.** Hace falta el rootfs descargado y el descomprimido, más el `@arch-old` durante días. Se mide antes de empezar.

## Vuelta atrás

- **Antes del reinicio:** `migrate-cancel` borra `@debian`, lo descargado y la entrada de GRUB. El Arch no se ha tocado.
- **Debian no arranca o el paso 8 no confirma:** como `grub-reboot` solo valía para un arranque, el siguiente vuelve solo a Arch, que sigue siendo el valor por defecto. No hace falta que el usuario haga nada.
- **Después de confirmar:** la entrada "ChurrOS (Arch, anterior)" arranca `@arch-old`. Su `@home` ya lo habrá usado Debian; el snapshot de solo lectura del paso 3 es la referencia. Se documenta en [Rollback](rollback.md). Borrar `@arch-old` es una acción del usuario en Ajustes, nunca automática.

## Manifiesto

Fichero aparte, `migration.json`, junto a `updates.json`, con la **misma clave** (`FAEC06AD6400A2FE`, comentario de confianza `ChurrOS migration manifest`). Va aparte para no cambiar la semántica de `version_gt` de las actualizaciones normales.

```json
{
  "schema": 1,
  "arch": "x86_64",
  "from": { "min": "1.6", "max": "1.9.99" },
  "to": "2.0",
  "date": "AAAA-MM-DD",
  "editions": {
    "niri": { "file": "churros-rootfs-niri-2.0-x86_64.tar.zst", "sha256": "<sha256>", "size": 0 }
  },
  "min_free_mb": 12000
}
```

Reglas, fallando cerrado: firma antes de interpretar nada, `arch` exacto, nombre de fichero por expresión regular, SHA-256 de 64 hex, versión actual dentro de `from`, y edición presente. **Una edición sin entrada no cae a `niri`**, aunque `parse_manifest` sí lo haga con las actualizaciones normales: un usuario de XFCE o de servidor no debe recibir un sistema que no es el suyo. Añadir XFCE después es añadir su entrada, sin tocar el cliente.

## Dónde va el código

- Subcomandos `migrate-check`, `migrate`, `migrate-cancel` en `churros-update-utils` (código privilegiado: revisión ajena). `ALLOWED_PREFIXES` no cambia.
- Ajustes (`rust/preferences/src/pages/update.rs`) muestra la entrada, el diálogo de confirmación y el progreso; solo llama al subcomando por `churros-pkexec`. Hay que añadir el caller a `50-churros-store.rules` y a la tabla de `scripts/test-polkit-rules.js`.
- En `debian/niri/`: el servicio de primer arranque (paso 8) y la tabla de equivalencias de paquetes.

## Pruebas (lo que exige AGENTS.md)

- Un módulo nuevo en `tests/static/`: el manifiesto cumple las reglas; una edición ausente no cae a `niri`; `ALLOWED_PREFIXES` no crece; los subcomandos están en el caller table de polkit.
- Pruebas de unidad de la máquina de estados con `btrfs`, `curl`, `minisign` y `grub-reboot` simulados, como `scripts/test-privileged-helpers.py`: cada paso es repetible y un corte deja un estado recuperable.
- Un fichero propio en `tests/mutations/mutations.d/`: no verificar la firma, aceptar `arch` distinto, caer a `niri`, saltarse el snapshot, fijar Debian como arranque por defecto antes de confirmar, borrar `@arch-old` solo.
- E2E `./churros test --migrate`, como `--upgrade`: instala la ISO 1.6 publicada, crea un usuario con contraseña, un fichero testigo y una configuración de niri, migra con el manifiesto firmado con clave desechable, reinicia, y comprueba login, datos, configuración, red y la entrada de Arch. Un segundo caso rompe el arranque de Debian y exige que el equipo vuelva solo a Arch. Sin esto no sale.

## Preguntas abiertas (prototipo en QEMU antes del issue)

1. **¿El sistema de actualizaciones de Debian 2.0 existe?** Es el mayor bloqueo (ver arriba).
2. **¿Mismos niri y Noctalia en las dos bases?** Se ha supuesto que la configuración es compatible; hay que comprobarlo con versiones reales.
3. **¿Qué apps de Arch no tienen equivalente razonable en trixie?** Define la tabla de equivalencias y el aviso al usuario.
4. **Cuánto tiempo se mantiene Arch 1.x** y cuándo se retira. Sin fecha pública, la gente decide a ciegas.
5. **Instalaciones con CachyOS** (`linux-cachyos`, repos `[cachyos]`, que `churros-update-utils` ya contempla): la raíz se reemplaza igual, pero el aviso de qué cambia es otro.

## Entrega en PRs, de menos a más riesgo

1. Issue aprobado y prototipo desechable en QEMU (preguntas 1 y 2). Sin código en `main`.
2. `migration.json` y `migrate-check` solo lectura, y la entrada visible en Ajustes con el botón desactivado. No cambia nada del sistema.
3. `migrate` hasta el paso 5 (construye `@debian`, no arranca nada) y `migrate-cancel`.
4. Pasos 6 y 8: arranque a prueba y primer arranque de Debian.
5. `./churros test --migrate` en `iso.yml` y despliegue a un grupo pequeño antes que a todos.
