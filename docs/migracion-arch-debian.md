# Migración de ChurrOS (Arch) a ChurrOS 2.0 (Debian)

**Estado: diseño, no implementado.** Este documento describe cómo llevar a los usuarios de ChurrOS basado en Arch (1.x) a ChurrOS 2.0 basado en Debian 13, usando el sistema de actualizaciones como canal. Nada de esto existe todavía; antes de escribir código hace falta un issue aprobado según [Principios](principios.md) (el asistente cuenta como programa nuevo) y revisión humana ajena al autor de todo lo que toque código privilegiado (`churros-update-utils`, reglas polkit, instalador).

## Por qué no es una actualización normal

El bundle OTA ([Release](release.md#7-bundle-ota)) solo puede escribir las rutas de `ALLOWED_PREFIXES` y `ALLOWED_FILES` de `churros-update-utils` (`usr/bin/churros-*`, `usr/local/bin/churros-*`, `usr/share/churros/`, `etc/churros-version`, `etc/churros-edition` y el hook de snapshot). Cambiar kernel, libc, systemd y gestor de paquetes queda fuera, y pacman y dpkg no comparten base de datos. Convertir `/` en caliente con `debootstrap` no tiene rollback, así que se descarta.

Lo que sí hace el sistema de actualizaciones es lo difícil de distribuir con seguridad: manifiesto firmado con minisign, comprobación de `arch`, SHA-256, solo versiones más nuevas y snapshot previo. La migración reutiliza todo eso y cambia únicamente **qué se hace con el artefacto verificado**: en vez de extraerlo sobre `/usr`, se deja listo para reinstalar conservando `/home`.

## Idea central

Las instalaciones de ChurrOS usan btrfs con subvolúmenes `@` (raíz) y `@home` (`installer/calamares/modules/mount.conf`). Eso permite **reemplazar `@` y conservar `@home`** en el mismo disco, sin copiar datos:

1. Se arranca la ISO Debian 2.0 (live-boot, `findiso=`) desde un fichero guardado en el propio disco.
2. Calamares corre en modo migración: crea un subvolumen nuevo para la raíz Debian, conserva `@home` y deja el `@` de Arch como `@arch-old`.
3. GRUB ofrece las dos raíces. Si Debian no arranca, se elige "ChurrOS (Arch, anterior)".

Sin esa estructura (ext4, particionado manual, `@home` ausente) no se migra en el sitio: el asistente ofrece solo copia a disco externo y reinstalación manual.

## Fases

| Fase | Quién | Qué hace | Punto de no retorno |
|------|-------|----------|---------------------|
| 0. Aviso | bundle OTA 1.6.x firmado | Trae `migration.json` y la pantalla de Ajustes. El timer diario solo avisa, como hoy. | No |
| 1. Comprobación | `churros-update-utils migrate-check` (solo lectura) | Edición, arquitectura, btrfs con `@`/`@home`, espacio libre, AC o batería, red, UEFI/BIOS. Informa de lo que bloquea. | No |
| 2. Copia | usuario | Aviso claro: un snapshot de `@home` está en el mismo disco y no protege de un fallo del disco. Pide confirmar que hay copia externa. | No |
| 3. Preparar | `churros-update-utils migrate-stage` (root, por `pkexec`) | Descarga la ISO, verifica firma y SHA-256, la guarda en `/var/lib/churros/migration/` con `chattr +C +m`, hace snapshot de solo lectura de `@home`, añade la entrada de GRUB de migración y escribe `state.json`. | No: se borra con `migrate-cancel` |
| 4. Reinicio | usuario | Segunda confirmación explícita. Arranca la ISO con `churros.migrate=1`. | No |
| 5. Instalación | Calamares, perfil de migración | Ver abajo. Aquí `@` pasa a `@arch-old`. | **Sí** (la vuelta atrás es el arranque de `@arch-old`) |
| 6. Primer arranque | Debian | Restaura la lista de datos permitida, marca `state.json` como `completa`. | |
| 7. Limpieza | usuario, desde Ajustes | Tras N días sin problemas, borra `@arch-old`, la ISO y la entrada de GRUB. Nunca automático. | Sí |

### Qué conserva y qué no

- **Se conserva todo `@home`**, pero los ficheros de configuración de Arch no se aplican tal cual: niri, Noctalia y XFCE de Debian no son las versiones de Arch. `~/.config` y `~/.local/state` pasan a `~/.arch-old/` y el usuario arranca con el `skel` de Debian. Una lista permitida se restaura: SSH, GnuPG, git, marcadores de GTK, perfiles de Firefox y Thunderbird, y los directorios de usuario (`Documentos`, `Imágenes`...).
- **Cuentas.** Se leen nombres y UID de `/etc/passwd` del `@arch-old` montado en solo lectura, para que los ficheros de `@home` sigan siendo de su dueño. **No se copian hashes de `/etc/shadow`**: el asistente pide contraseña nueva. Es más simple y no mueve secretos entre dos sistemas.
- **Paquetes.** No se migran. Se guarda `pacman -Qqe` en `~/.arch-old/paquetes-explicitos.txt` y el Tour de Debian ofrece las apps equivalentes.
- **Bootloader.** La ESP se comparte. Debian instala su entrada con otro `--bootloader-id`; no se toca la entrada de Arch hasta la fase 7. La ISO se guarda con `chattr +C +m` por la misma razón que `/boot` en [Installer](installer.md): GRUB no lee bien btrfs+zstd.

## Manifiesto

Fichero aparte, `migration.json`, junto a `updates.json` y con la **misma clave** (`FAEC06AD6400A2FE`, comentario de confianza `ChurrOS migration manifest`). Va separado para no cambiar la semántica de `version_gt` de las actualizaciones normales: una migración no es "una versión más nueva" de lo mismo.

```json
{
  "schema": 1,
  "arch": "x86_64",
  "from": { "min": "1.6", "max": "1.9.99" },
  "to": "2.0",
  "date": "AAAA-MM-DD",
  "editions": {
    "niri": { "iso": "ChurrOS-2.0-niri-amd64.iso", "sha256": "<sha256>", "size": 0 },
    "xfce": { "iso": "ChurrOS-2.0-xfce-amd64.iso", "sha256": "<sha256>", "size": 0 }
  },
  "min_free_mb": 12000
}
```

Reglas de validación, las mismas que `parse_manifest` y fallando cerrado: firma antes de interpretar nada, `arch` exacto, nombre de fichero por expresión regular (sin `/`), SHA-256 de 64 hex, versión actual dentro de `from`, y edición presente. Una edición sin equivalente (por ejemplo `server` o `pi`) no tiene entrada y el asistente dice que no hay migración para ella; **no** cae a `niri` como hace `parse_manifest` con las actualizaciones. Solo x86_64 mientras Debian 2.0 sea solo `amd64`.

## Estado y vuelta atrás

`/var/lib/churros/migration/state.json` guarda la fase (`comprobada`, `preparada`, `instalando`, `completa`, `cancelada`), la versión de origen, el UUID de la partición y los nombres de subvolúmenes. Cada subcomando comprueba el estado antes de actuar, así que repetir un paso o cortarlo a medias es seguro.

- Antes de la fase 5: `migrate-cancel` quita ISO, snapshot y entrada de GRUB. El sistema Arch no se ha tocado.
- Después: elegir "ChurrOS (Arch, anterior)" en GRUB arranca `@arch-old` con su kernel y su `@home` original. El `@home` ya habrá sido usado por Debian; el snapshot de solo lectura de la fase 3 es la referencia para restaurar. Se documenta en [Rollback](rollback.md).

## Dónde va el código

- Subcomandos `migrate-*` dentro de `churros-update-utils`. No hace falta tocar `ALLOWED_PREFIXES`, porque el bundle solo trae el script. Es código privilegiado: revisión humana ajena.
- Pantalla en Ajustes (`rust/preferences`), con un solo botón por fase y sin lógica propia: llama al subcomando por `churros-pkexec`. Hay que añadir el caller a `50-churros-store.rules` y a la tabla de `scripts/test-polkit-rules.js`.
- En `debian/`: perfil de Calamares de migración (módulo propio que crea el subvolumen, conserva `@home`, renombra `@` y escribe la entrada de GRUB), `live-config` que lee `churros.migrate=1`, y el job de primer arranque que restaura la lista permitida. Este es el trozo con más riesgo técnico; ver preguntas abiertas.

## Pruebas (lo que exige AGENTS.md)

- Un módulo nuevo en `tests/static/` (por ejemplo, uno por tema, como los de Debian): el manifiesto de ejemplo cumple las reglas anteriores; una edición sin entrada no cae a `niri`; `ALLOWED_PREFIXES` no crece; los subcomandos `migrate-*` están en el caller table de polkit; este documento está en `docs/README.md`.
- Pruebas de unidad de la máquina de estados con `btrfs`, `curl` y `minisign` simulados (patrón de `scripts/test-privileged-helpers.py`): cada paso es idempotente y un corte a mitad deja un estado recuperable.
- Un fichero propio en `tests/mutations/mutations.d/` con las mutaciones: no verificar la firma, aceptar `arch` distinto, caer a `niri`, copiar `shadow`, saltarse el snapshot de `@home`, borrar `@arch-old` automáticamente.
- E2E nuevo, `./churros test --migrate`, en la línea de `--upgrade` (`tests/vm/install_e2e.py`): instala la ISO 1.6 publicada, crea un fichero testigo en `~/`, sirve el manifiesto firmado con clave desechable, ejecuta las fases, y comprueba que Debian arranca, que el fichero testigo está, que ReGreet o LightDM aceptan el login y que la entrada de rollback arranca Arch. Sin este test la migración no sale.

## Preguntas abiertas (resolver con un prototipo antes del issue)

1. **Calamares y subvolúmenes.** El módulo `partition` no sabe "conservar `@home` y crear una raíz nueva en la misma partición btrfs". Lo probable es un job propio antes de `mount`, o `mount` con una configuración distinta. Hay que comprobarlo con un prototipo en QEMU antes de comprometer el diseño.
2. **¿Debian 2.0 lleva Calamares?** `debian/niri` y `debian/xfce` lo mencionan, pero el perfil actual es el de instalación normal. Falta el de migración.
3. **Editiones.** Niri y XFCE se mapean uno a uno. Server y Pi no tienen equivalente Debian hoy, y quedan fuera.
4. **Soporte de Arch.** Cuánto tiempo se sigue publicando 1.x y cuándo se retira la rama. Sin fecha pública, la gente decide a ciegas.
5. **Instalaciones con CachyOS.** `churros-update-utils` ya contempla sistemas con `linux-cachyos` y repos `[cachyos]`. La fase 1 debe reconocerlos: la raíz se reemplaza igual, pero el aviso de qué se pierde cambia.

## Entrega en PRs, de menos a más riesgo

1. Issue aprobado y prototipo desechable de Calamares (pregunta 1). Sin código en `main`.
2. `migration.json` + `migrate-check` solo lectura + Ajustes que lo muestra. Se puede publicar sin riesgo: no cambia nada del sistema.
3. `migrate-stage` / `migrate-cancel` y la entrada de GRUB.
4. Perfil de migración en `debian/` y el primer arranque.
5. `./churros test --migrate` en `iso.yml` y despliegue a un grupo pequeño antes que a todos.
