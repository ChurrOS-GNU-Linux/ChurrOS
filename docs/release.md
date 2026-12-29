# Release

Cómo se publica una versión de ChurrOS y por dónde se distribuye. El proceso es manual: no hay un comando `./churros release`.

## Versionado

- `VERSION` guarda la versión de la distro en formato `MAJOR.MINOR` (por ejemplo `1.3`). Una actualización solo de utilidades (bundle OTA, sin ISO nueva) añade un tercer número: `1.5.1`. Cada versión publicada debe llevar un tag anotado `vMAJOR.MINOR` (o `vMAJOR.MINOR.PATCH`). Los crates de Rust usan `MAJOR.MINOR.0`, o `MAJOR.MINOR.PATCH` en esas actualizaciones. `churros-update-utils`, Ajustes y el aviso diario solo ofrecen e instalan una versión del manifiesto **más nueva** que `/etc/churros-version` (orden numérico): publicar un número menor no llega a nadie.
- `VERSION` lo leen `./churros version`, `./churros info`, el build (lo estampa en el `os-release` de la ISO), `scripts/build-churros-release.sh` y las apps Rust al compilar (`churros-services` lo incluye con `include_str!`). La versión también está escrita a mano en otros ficheros, que hay que cambiar en el mismo PR:
  - `rust/Cargo.toml` y el `Cargo.toml` de cada crate (`version = "X.Y.0"`). Después, `cargo update --workspace --manifest-path rust/Cargo.toml` para actualizar `rust/Cargo.lock`: `./churros rust` usa `--locked` y falla si el lock no está al día.
  - `archiso/airootfs/etc/churros-version`.
  - El banner de fastfetch: `archiso/airootfs/etc/skel/.config/fastfetch/config.jsonc` y `archiso/airootfs/usr/share/churros/defaults/fastfetch/config.jsonc`.
  - `installer/calamares/branding/churros/branding.desc` (`version`, `shortVersion`, `versionedName`, `shortVersionedName`).
  - `README.md`: la tabla de ediciones, la sección de descarga y la línea final con la versión del proyecto.

  `etc/skel/.config/` y el branding de Calamares son rutas protegidas en `AGENTS.md`: en un release solo se cambia el número de versión. Antes del commit, `git grep -n '<versión anterior>'` muestra lo que falte (revisa los falsos positivos).
- Tags existentes: `v0.1.1`, `v0.4.0`, `v0.6`, `v1.0` (ligero, sin anotar), `v1.3`, `v1.4`, `v1.5`, de `v1.5.1` a `v1.5.7` y `v1.6` (anotado, sobre el merge de su PR de release, el 2 de diciembre de 2026). Las versiones 0.7, 1.1 y 1.2 se publicaron sin tag. Los tags `v1.5.5`, `v1.5.6` y `v1.5.7` se crearon el 28 de noviembre de 2026, después de publicar esas versiones, sobre el merge de su PR de release.
- Releases GitHub de la distro: `v0.1.1`, `v0.4.0`, `v0.6`, `v1.0`, `v1.4`, `v1.5`, `v1.5.7` y `v1.6` (la última, del 2 de diciembre de 2026). De la 1.5.1 a la 1.5.6 no hay release GitHub. La `v1.6` adjunta `SHA256SUMS-1.6` y su firma `SHA256SUMS-1.6.minisig`. La `v1.5.7` adjunta `SHA256SUMS-1.5.7` y sus notas enlazan las ISO, sus listas de paquetes y las sumas del servidor (paso 8); la `v1.5` adjunta `SHA256SUMS-1.5` y la `v1.4`, `SHA256SUMS`. Ninguna adjunta las ISO.

## Checklist

### 1. Preparar el release en una rama

```bash
git fetch origin
git switch -c chore/release-X.Y origin/main
# cambia la versión en los ficheros de la lista anterior
./churros check
./churros rust
git add VERSION rust/ archiso/airootfs/etc/churros-version <resto de ficheros cambiados>
git commit -m "chore(release): versión X.Y"
```

Abre un pull request. Espera los checks requeridos y la revisión humana; actualmente `ci.yml` (incluida la autoprueba por mutaciones), `polkit.yml` y `rust.yml` corren en PR. Los workflows de ISO corren aparte, a diario en `main` o manualmente, no en cada PR.

### 2. Construir y probar cada ISO

Desde `main` actualizado, una vez por cada edición y arquitectura que se publique (hoy, Niri y XFCE en x86_64). Cada `./churros build` vacía `out/`, así que prueba la ISO y muévela antes del siguiente build:

```bash
V=$(tr -d '[:space:]' < VERSION)
mkdir -p release/iso

./churros build --edition niri
./churros run --fresh            # pruebas de la lista siguiente
mv out/ChurrOS-*-x86_64.iso "release/iso/ChurrOS-$V-niri-x86_64.iso"
mv out/ChurrOS-*-x86_64.procedencia.txt "release/iso/ChurrOS-$V-niri-x86_64.procedencia.txt"

./churros build --edition xfce
./churros run --fresh
mv out/ChurrOS-*-x86_64.iso "release/iso/ChurrOS-$V-xfce-x86_64.iso"
mv out/ChurrOS-*-x86_64.procedencia.txt "release/iso/ChurrOS-$V-xfce-x86_64.procedencia.txt"
```

Cada build deja al lado de la ISO su **procedencia** (`<ISO>.procedencia.txt`, #335): el SHA-256 de la ISO, la versión, la edición y la arquitectura, el commit y si el árbol tenía cambios sin commitear, `SOURCE_DATE_EPOCH` y la hora del build, el entorno (en el contenedor, la imagen exacta por su id, actualizada con `pacman -Syu` al empezar), las versiones de archiso, pacman, squashfs-tools, libisoburn, grub y rust del equipo que construye (lo que va dentro de la ISO, como el kernel o mkinitcpio, está en su lista de paquetes), y el SHA-256 de cada paquete local de `archiso/packages/`. La lista completa de paquetes va dentro de la propia ISO. No guarda usuario, nombre de la máquina, rutas ni variables de entorno. Renómbrala con la ISO: la liga su SHA-256, y `upload-release.py` solo la sube si cuadra con la ISO (SHA-256, versión, edición y arquitectura). Si falta, avisa y sube la ISO igual, porque las ISO anteriores a #335 no la tienen.

Ojo con lo que **no** es: Arch Linux es rolling, así que con el mismo commit y las mismas herramientas otro día salen otros paquetes. La procedencia dice de dónde salió una ISO; nadie ha comprobado que dos builds den la misma imagen bit a bit, así que no es un build reproducible y no hay que presentarlo así.

Formato del nombre: `ChurrOS-<versión>-<edición>-<arch>.iso`, con la edición en minúsculas, sin espacios ni comas. `release/` está en `.gitignore`.

En cada ISO comprueba:

- El Live arranca y entra en la sesión de la edición; Welcome, Ajustes y fastfetch muestran la versión nueva.
- Calamares instala en el disco de la VM y el sistema instalado arranca (`./churros run`, sin `--fresh`).
- `vm_serial.log` no tiene errores críticos.

### 3. Crear el tag

```bash
git tag -a vX.Y -m "ChurrOS X.Y" <commit de main>
git push origin vX.Y
```

### 4. Sumas de verificación

Antes de subir nada, `scripts/upload-release.py --iso-only` comprueba cada ISO: el nombre tiene que ser `ChurrOS-<versión>-<edición>-<arch>.iso` y coincidir con lo que lleva dentro (`VERSION_ID` de os-release, `/etc/churros-edition` y la arquitectura de `airootfs.sfs`, leídos sin montar la imagen; necesita `xorriso` y `squashfs-tools`). También comprueba que `SHA256SUMS` lista cada ISO una sola vez. Si algo no cuadra, no se sube ninguna.

Junto a cada ISO sube su procedencia, si la tiene (ver arriba), y su **inventario de paquetes**, `ChurrOS-<versión>-<edición>-<arch>.paquetes.txt` (#339). Sale de la propia imagen: `pkglist.<arch>.txt`, que mkarchiso escribe en la ISO a partir de la base de pacman del sistema ya construido, no de las listas `archiso/packages.*`. La cabecera lo liga a la ISO (nombre, versión, edición, arquitectura y SHA-256) y debajo va una línea `nombre versión` por paquete. Calamares, que se instala sin pacman, y los programas de ChurrOS no aparecen. Una línea que no sea `paquete versión` (una ruta, por ejemplo), un paquete repetido o una lista vacía paran la subida. Para subir solo los inventarios de una versión ya publicada: `scripts/upload-release.py --packages-only`. Las listas existen desde la 1.5.7 (las ISO anteriores no las tienen publicadas). Para ver qué cambió entre dos versiones:

```bash
diff <(grep -v '^#' ChurrOS-1.5.7-niri-x86_64.paquetes.txt) <(grep -v '^#' ChurrOS-1.5.8-niri-x86_64.paquetes.txt)
```

Un único `SHA256SUMS` cubre todas las ISO de la versión. `scripts/upload-release.py --iso-only` lo genera y sube además una copia `SHA256SUMS-<versión>`, que no reemplaza ninguna publicación posterior: así las ISO anteriores, que el historial de la web sigue enlazando, se pueden seguir verificando (al publicar la 1.5.5 se reemplazó `SHA256SUMS` y las ISO 1.5 se quedaron sin suma en el servidor). Las releases v1.5 y v1.5.7 adjuntan el suyo (`SHA256SUMS-1.5`, `SHA256SUMS-1.5.7`), que también está publicado en el servidor oficial:

```bash
cd release/iso
sha256sum ChurrOS-*.iso > SHA256SUMS
sha256sum -c SHA256SUMS
cd ../..
```

**Firma (#315).** Desde la 1.6, `SHA256SUMS-<versión>` va firmado con minisign y la **misma clave que firma `updates.json`** (`FAEC06AD6400A2FE`). La clave pública está en el repositorio de GitHub (`archiso/airootfs/usr/share/churros/churros-release.pubkey`) y dentro de cada ISO desde la 1.5: es un canal distinto del servidor de descargas, así que quien cambiara una ISO y su suma en el servidor no podría falsificar la firma. Las sumas de la 1.5.7 y anteriores no están firmadas.

- **Al subir:** `scripts/upload-release.py --iso-only` exige `CHURROS_RELEASE_SECRET_KEY` antes de conectar con el servidor; sin ella no sube ninguna ISO. Firma `SHA256SUMS-<versión>` (pide la contraseña de la clave) con el comentario de confianza `ChurrOS ISO SHA256SUMS v<versión>`, comprueba la firma con la clave pública del repositorio y, si no coincide (otra clave privada), para antes de subir. Sube `SHA256SUMS-<versión>`, `SHA256SUMS` y un `.minisig` para cada uno; el contenido es el mismo, así que la firma también.
- **Notas de la release:** `--release-notes` no las escribe si `SHA256SUMS-<versión>.minisig` falta en el servidor o no firma las sumas locales. Las notas llevan la clave pública y las órdenes para verificar.
- **Custodia:** la clave privada sigue donde está la de las actualizaciones: fuera del repositorio, de la ISO y de la CI, en la máquina de quien publica (`~/.churros-keys/churros-release.key`), con contraseña y con una copia fuera de línea. Nunca se pasa a un workflow ni a otra persona por chat.
- **Rotación:** si la clave se pierde o se filtra, se crea otra, la nueva clave pública entra en el repositorio con una propuesta de cambio revisada por otra persona y se anuncia en la release siguiente. Las firmas viejas siguen verificándose con la clave vieja, que se queda documentada aquí.

Para verificar una descarga (con la ISO, `SHA256SUMS-<versión>` y su `.minisig` en la misma carpeta):

```bash
minisign -Vm SHA256SUMS-<versión> -P RWT+ogBkrQbs+jBYJykpZ2DuSFgh9nSHdS6KmnUU+wFQUQsotjpGfzYH
sha256sum -c SHA256SUMS-<versión> --ignore-missing
```

La primera orden tiene que decir `Signature and comment signature verified` y `Trusted comment: ChurrOS ISO SHA256SUMS v<versión>`; si el comentario es de otra versión, son las sumas de otra publicación. Nunca añadir una clave privada al repositorio, a la ISO o al CI como texto plano.

### 5. Subir las ISO

- **download.churroslinux.org**: las ISO, `SHA256SUMS` y su firma `.minisig` (`CHURROS_RELEASE_SECRET_KEY=~/.churros-keys/churros-release.key python3 scripts/upload-release.py --iso-only`). Tras el paso 6, también los `.torrent`.
- **SourceForge** ([churr-os](https://sourceforge.net/projects/churr-os/files/)), en una carpeta por versión. Para ficheros de más de 100 MB SourceForge [recomienda rsync](https://sourceforge.net/p/forge/documentation/Files/), porque permite reanudar la subida:

  ```bash
  rsync -avP -e ssh release/iso/ <usuario>@frs.sourceforge.net:/home/frs/project/churr-os/vX.Y/
  ```

- **Internet Archive**: un item por versión con las ISO y `SHA256SUMS`, por ejemplo con la herramienta `internetarchive`:

  ```bash
  ia upload <identificador> release/iso/ChurrOS-*.iso release/iso/SHA256SUMS \
      --metadata="mediatype:software" --metadata="title:ChurrOS X.Y"
  ```

### 6. Torrent

Un `.torrent` por ISO con web seeds ([BEP 19](https://www.bittorrent.org/beps/bep_0019.html)) que apunten al mismo fichero en Internet Archive y SourceForge, como los de v0.6, v0.7 y v1.0 (creados con qBittorrent). Con `mktorrent`:

```bash
cd release/iso
ISO=ChurrOS-$V-niri-x86_64.iso
mktorrent -a http://tracker.opentrackr.org:1337/announce \
    -w "https://archive.org/download/<identificador>/$ISO,https://downloads.sourceforge.net/project/churr-os/v$V/$ISO" \
    -o "$ISO.torrent" "$ISO"
cd ../..
```

Los web seeds solo funcionan si el fichero subido en el paso 5 se llama igual y es idéntico. Sube los `.torrent` a download.churroslinux.org.

### 7. Bundle OTA

```bash
export CHURROS_RELEASE_SECRET_KEY=/ruta/segura/churros-release.key
./scripts/build-churros-release.sh x86_64
```

La clave privada minisign no se guarda en el repositorio ni en la máquina de build de forma permanente: se conserva cifrada en el gestor de secretos del proyecto y solo se expone durante la publicación. La clave pública fijada en la ISO es `archiso/airootfs/usr/share/churros/churros-release.pubkey`, con identificador `FAEC06AD6400A2FE`. Rotarla exige publicar antes una ISO nueva que confíe en la clave sustituta. La clave actual sustituyó el 8 de noviembre de 2026 a `7E53502CD2747C80`, cuya parte privada se perdió con el equipo que la guardaba. Ninguna ISO publicada confiaba en ella: se añadió el 1 de noviembre, después de la v1.4. Guarda la privada en al menos dos sitios fuera del equipo de build (gestor de contraseñas, USB cifrado) y con contraseña (`minisign -C -s <clave>` la añade o cambia).

El script aborta si no puede leer la clave o no encuentra `minisign`. Después de firmar, comprueba la firma con la clave pública que llevan los equipos (`churros-release.pubkey`; `CHURROS_RELEASE_PUBKEY` solo para la clave desechable de `./churros test --upgrade`). Si no verifica, por ejemplo porque se firmó con otra clave privada, borra `updates.json` y su firma y sale con error: no queda ningún manifiesto que subir. Compila para la arquitectura solicitada y deja en `release/<arch>/` los bundles, `updates.json` y `updates.json.minisig`. Sube el contenido completo de ese directorio a `https://download.churroslinux.org/churros/<arch>/` con `scripts/upload-release.py --ota-only`. Antes de pedir la contraseña del servidor comprueba que `updates.json.minisig` verifica con la clave del repositorio y con el comentario `ChurrOS utilities v<versión> <arch>`, que el manifiesto es de `VERSION` y de esa arquitectura, y que cada bundle es un nombre (no una ruta) con el SHA-256 del manifiesto. Si algo falla, no sube nada. `--file` se niega a subir manifiestos, firmas, `SHA256SUMS*`, bundles y el rootfs de la migración: esos solo salen por su camino comprobado. El cliente selecciona su arquitectura, valida también el campo `arch` y verifica la firma antes de interpretar versión, nombres o hashes; falla cerrado si falta cualquier pieza.

El bundle lleva los binarios Rust con `deploy = true`, los scripts `churros-*` de `/usr/bin` y `/usr/local/bin`, el hook de pacman `50-churros-snapshot.hook`, `/usr/share/churros/` y `/etc/churros-version`. El manifiesto tiene esta forma:

```json
{
  "version": "X.Y",
  "arch": "x86_64",
  "date": "AAAA-MM-DD",
  "file": "churros-utils-X.Y-x86_64.tar.zst",
  "sha256": "<sha256>",
  "editions": {
    "niri": { "file": "churros-utils-niri-X.Y-x86_64.tar.zst", "sha256": "<sha256>" },
    "xfce": { "file": "churros-utils-xfce-X.Y-x86_64.tar.zst", "sha256": "<sha256>" }
  }
}
```

Los sistemas instalados lo ven al buscar actualizaciones en Ajustes; el cliente elige el fichero de su edición y, si no la encuentra, el de `niri`. El timer diario de escritorio solo avisa de que hay versión nueva; la instalación la hace el usuario desde Ajustes, con su contraseña ([#142](https://github.com/ChurrOS-GNU-Linux/ChurrOS/issues/142)).

Antes de subirlo, `./churros test --upgrade` instala la versión anterior publicada (`UPGRADE_FROM` en `scripts/cli/test.sh`) y la actualiza con este mismo código (clave desechable, servidor dentro de la VM; ver [testing.md](testing.md#actualización-desde-la-versión-publicada)). Después de subirlo, comprueba la actualización real desde un sistema instalado con la versión anterior, que es lo único que prueba la clave de releases y el servidor. Al publicar, sube `UPGRADE_FROM` a la versión nueva.

### 8. GitHub Release

GitHub Releases solo admite ficheros de [menos de 2 GiB](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases). Las ISO se distribuyen desde download.churroslinux.org; las releases GitHub adjuntan `SHA256SUMS-<versión>`, no las ISO, y desde la v1.5.7 sus notas las enlazan. En futuros tags, adjunta el manifiesto y los `.torrent`; publica la imagen en un canal que admita su tamaño.

- Notas: cambios, enlaces de descarga y dónde está el código fuente (paso 9).
- `SHA256SUMS` y los `.torrent`. Adjunta una firma del manifiesto solo cuando la clave pública de confianza esté publicada y los destinatarios puedan verificarla.

La sección de descargas la escribe `upload-release.py`, después de subir las ISO (#340):

```bash
python3 scripts/upload-release.py --release-notes > release/notas-descargas.md
```

No pide contraseña ni sube nada. Calcula el SHA-256 de las ISO de `VERSION` en `release/iso/` y, antes de escribir una sola línea, comprueba en download.churroslinux.org que cada ISO responde 200 con el mismo tamaño que la local, que su inventario de paquetes está publicado y es idéntico al que sale de la ISO local, y que `SHA256SUMS-<versión>` del servidor es idéntico a las sumas locales. Si algo falla, sale con 1 y dice qué enlace. Las notas tienen una tabla con edición, arquitectura, enlace, tamaño, lista de paquetes y SHA-256 de cada ISO, el enlace a `SHA256SUMS-<versión>`, el comando para comprobar la descarga y el aviso de que las sumas no van firmadas (#315). Solo enlaza el servidor oficial, nunca un artefacto de un workflow. El tamaño no demuestra que el contenido sea idéntico: para eso hay que descargar la ISO entera y comparar su SHA-256.

Añade arriba los cambios y abajo el código fuente, y publica:

```bash
gh release create vX.Y --title "ChurrOS X.Y" --notes-file <notas.md> \
    release/iso/SHA256SUMS release/iso/*.torrent
```

### 9. Código fuente (GPL)

La ISO redistribuye programas con licencia GPL, así que las notas del release indican dónde está la fuente correspondiente:

- Código de ChurrOS: el tag `vX.Y` del repositorio (perfil archiso, scripts, apps Rust, configuración de Calamares y los parches de `installer/patches/`).
- Paquetes de Arch Linux sin cambios: [sources.archlinux.org](https://sources.archlinux.org/sources/packages/). Las ISO aarch64 e i686, que hoy no se publican, usan paquetes de Arch Linux ARM y Arch Linux 32: si se publican, las notas tienen que indicar dónde están las fuentes de esos paquetes.
- Paquetes recompilados en local (repositorio `[churros]`: calamares con parches, bazaar, yay, wlogout, python-pywal y, en aarch64, libdex): publica junto a la ISO el PKGBUILD exacto y sus fuentes (`makepkg --allsource`). Los scripts fijan la revisión remota; actualizarla exige revisar el diff del PKGBUILD y cambiar el commit en el mismo PR.

Las licencias de cada componente están en [Licencias](licencias.md).

## Distribución y mirrors

El workflow mensual [Public ISO download monitor](download-monitor.md) revisa el índice oficial, valida la firma minisign del manifiesto versionado y calcula en streaming los SHA-256 completos de las ISO publicadas. Es de solo lectura y no sube ni reemplaza archivos; su responsable y respuesta a alertas están descritos en el documento del monitor.

Canales actuales:

| Canal | Contenido | Versiones |
|-------|-----------|-----------|
| [download.churroslinux.org](https://download.churroslinux.org/) | ISO y bundles OTA (`/churros/`) | ISO Niri y XFCE (x86_64) de la 1.5, la 1.5.5, la 1.5.7 y la 1.6 (la 1.5.6 solo salió como actualización, sin ISO), cada una con su `SHA256SUMS-<versión>` (firmado desde la 1.6); listas de paquetes desde la 1.5.7 y procedencias desde la 1.6; bundles OTA 1.6 firmados en `/churros/x86_64/` y copia en `/churros/` para la 1.4 |
| [SourceForge](https://sourceforge.net/projects/churr-os/files/) | ISO | v0.6, v0.7 y v1.0 |
| Internet Archive | ISO, un item por versión | v0.6, v0.7 y v1.0 |
| BitTorrent | `.torrent` en download.churroslinux.org, con web seeds en Internet Archive y SourceForge | v0.6, v0.7 y v1.0 |
| [GitHub Releases](https://github.com/ChurrOS-GNU-Linux/ChurrOS/releases) | v1.6, v1.5.7 y v1.5 incluyen su `SHA256SUMS-<versión>` sin ISO (v1.6, también su firma) (v1.4, `SHA256SUMS`); ISO 7z solo en v0.1.1 y v0.6; bundle OTA en v1.0 | última release de distro: v1.6 |

Problemas:

- Las ISO no están adjuntas a GitHub Releases (no caben) ni, desde la 1.5, en SourceForge o Internet Archive: el servidor oficial es el único canal de descarga, y si cae no hay otro (#314).
- El manifiesto no tiene una firma verificable publicada. Descargar ISO y suma desde un mismo origen no autentica al publicador, aunque permite detectar daños accidentales. Confirma los nombres publicados y no asumas que versiones antiguas tienen la misma cobertura.
- Los nombres publicados no siguen un formato (`…-v1.0.iso`, `…-1.0-xfce.iso`, `…-niri-1.2.iso`, `…-Niri-1.3.iso`, `…-Xfce-1,3.iso`).

Pasos propuestos, en este orden:

1. Repositorio pacman `[churros]` firmado ([#141](https://github.com/ChurrOS-GNU-Linux/ChurrOS/issues/141)) en lugar de los bundles tarball de `churros-update-utils`. Las actualizaciones pasarían por pacman y cualquier mirror podría servir el repositorio junto con las ISO.
2. Un maestro rsync: un servidor que publique por rsync el árbol de descargas (ISO, `SHA256SUMS`, torrents y repositorio) para que los mirrors se sincronicen desde él.
3. Un redirector de descargas, como [mirrorbits](https://github.com/etix/mirrorbits), que mande cada descarga a un mirror cercano que tenga el fichero al día.
4. Pedir mirror a organizaciones que alojan proyectos libres:
   - [ACC, Umeå](https://mirror.accum.se/about/index.html): piden descripción y licencia del proyecto, un correo de contacto, tamaño y número de ficheros, la URL rsync, la frecuencia de actualización y la URL de la lista de mirrors, y recomiendan usar un redirector.
   - [Clarkson University (COSI)](https://mirror.clarkson.edu/): un issue con la etiqueta "Mirror Request" en su repositorio de GitHub.
   - dotsrc.org: por correo a staff@dotsrc.org.
   - Mirrors de Latinoamérica, contactándolos directamente.
