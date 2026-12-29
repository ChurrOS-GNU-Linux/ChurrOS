# Pruebas

ChurrOS se prueba en capas. Los tests estáticos, Rust, GUI, contenedor y polkit corren en pull requests; los jobs de ISO se ejecutan a diario en `main` o manualmente. Cada capa detecta fallos que la anterior no puede ver. La instalación completa con Calamares se prueba en QEMU solo para niri x86_64 por UEFI; las demás ediciones y BIOS siguen siendo manuales.

| Capa | Comando | Tarda | Qué ve | CI |
|------|---------|-------|--------|----|
| Estática | `./churros test` | ~1 min | el repo: cada referencia entre ficheros | `ci.yml`, cada PR |
| Autoprueba | `./churros test --mutations` | ~5 min | si las pruebas siguen detectando lo que dicen | `ci.yml`, cada PR |
| Rust | `./churros rust` | ~10 min | compila y prueba `rust/` (build, test, clippy) | `rust.yml` |
| Apps GTK | `./churros test --gui` | ~5 min | cada app y cada popup arrancan en release sin morir (`scripts/test-gui-smoke.py`); los tests de widgets del recorrido (`scripts/test-tour.py`) | `rust.yml` |
| Contenedor Arch | `./churros test --container` | ~5 min | los repos reales de Arch (`pacman`), `niri validate` (también de lo que escribe Ajustes) | `rust.yml` |
| ISO | `./churros test --iso [ISO]` | ~2 min | el producto final, sin arrancarlo | `iso.yml` nightly/manual; `iso-arm64.yml` nightly/manual |
| Arranque | `./churros test --boot [ISO]` | 3 min con KVM | la sesión Live en QEMU, desde dentro | `iso.yml` nightly/manual |
| Instalación | `./churros test --install [ISO]` | ~10 min con KVM | Calamares hasta el disco y el primer arranque del sistema instalado (niri, UEFI) | `iso.yml` nightly/manual, edición niri |
| Actualización | `./churros test --upgrade [ISO]` | ~15 min con KVM | una 1.6 instalada se actualiza con el bundle del repositorio y vuelve a arrancar | `iso.yml` nightly/manual, edición niri |
| Manual | `./churros run` | — | lo que todavía no se automatiza (ver abajo) | — |

`CHURROS_STRICT=1` (y `CI=true`, que GitHub exporta) hace que una herramienta
que falta, o una prueba saltada, sea un fallo. En local solo avisa, para no
obligar a instalarlo todo: `./install-deps.sh` instala lo necesario.

## Qué ejecutar antes de abrir un PR

- Siempre: `./churros test`.
- Si tocas `rust/`: `./churros rust` y `./churros test --gui`.
- Si tocas listas de paquetes (`archiso/packages.*`), la configuración de
  niri o lo que Ajustes escribe en ella (`rust/preferences/src/services/`):
  `./churros test --container`.
- Si tocas el escritorio, el instalador, el arranque o el build:
  `./churros build`, luego `./churros test --iso --boot`, y un vistazo en
  `./churros run`.
- Si tocas el instalador (`installer/`, la limpieza del Live, greetd o el
  arranque del sistema instalado): además `./churros test --install`.
- Si tocas el canal de actualizaciones (`churros-update-utils`,
  `build-churros-release.sh`, lo que lleva el bundle) o antes de publicar una
  versión: `./churros test --upgrade`.

`iso.yml` no corre en los PR. En cada ejecución nocturna construye, audita y arranca las ediciones x86_64 en `main`; también se puede lanzar manualmente eligiendo edición. La prueba BIOS depende del selector configurado en el workflow. Las pruebas estáticas conservan el selector por diff para validar la lógica, pero no crean un job de ISO para cada PR.

## Capa estática: `tests/static`

`./churros check` ejecuta `scripts/cli/check.sh` y, dentro, todas las pruebas de
`tests/static` (`python3 -m unittest discover -s tests/static -t .`). Solo usan
la biblioteca estándar de Python (más PyYAML) y no construyen nada. Modelan el
sistema a partir del repo:

| Módulo | Garantiza |
|--------|-----------|
| `test_shell_scripts.py` | Todo script (por shebang, no por extensión) pasa `bash -n`/`zsh -n` y shellcheck. |
| `test_file_permissions.py` | Todo lo que se ejecuta en la ISO tiene modo ejecutable en `file_permissions` (mkarchiso no conserva el `+x` de git). |
| `test_references.py` | Cada comando que lanza niri, un `.desktop`, XFCE, labwc, waybar, greetd, systemd, un hook de pacman, Calamares o una app Rust existe en la edición que lo lanza. |
| `test_editions.py` | La matriz edición × arquitectura de `build.sh`, la higiene de las listas y los paquetes imprescindibles de cada edición. |
| `test_systemd_units.py` | Unidades, enlaces `*.wants`, `services.sh` y hooks de pacman apuntan a cosas que existen; los `OnCalendar=`/`On*Sec=` de los temporizadores los entiende `systemd-analyze`. |
| `test_calamares_config.py` | YAML estricto, orden de la secuencia, simulación de `fix-boot`/initramfs por arquitectura, escenarios de configuración fstab/subvolúmenes Btrfs/ext4 y perfil BIOS/UEFI; es modelo estático, no una instalación de Calamares en VM. |
| `test_config_syntax.py` | JSON/JSONC, TOML, XML, `.desktop`, KDL, tema de GRUB y Plymouth parsean; cada entrada de arranque de la Live sabe encontrar el medio; la versión es la de `VERSION`. |
| `test_rust_contract.py` | Binarios desplegados, assets, nombres de popups, `app-id` de las reglas de niri y opciones de los lanzadores. |
| `test_build_dryrun.py` | `build.sh` completo con herramientas falsas para cada edición: lo que recibe mkarchiso y que el árbol queda limpio. |
| `test_release_bundle.py` | El bundle de actualización y su manifiesto. |
| `test_repo_wiring.py` | Que ninguna prueba quede desconectada, que el CI no se ablande, que cada entrada de `known_issues.toml` caiga en la categoría exacta de una prueba y que `AGENTS.md` diga la verdad. |
| `test_harness.py` | Las funciones puras de `tests/iso`, `tests/vm` y `tests/mutations` (que solo corren con una ISO, con QEMU o en el job de mutaciones). |

Una prueba concreta: `python3 -m unittest tests.static.test_references -v`.

La matriz de `test_calamares_config.py` lee `partition.conf`, `mount.conf`, `fstab.conf`, `bootloader.conf`, `settings.conf` y `profiledef.sh`: modela las opciones Btrfs/ext4 y firmware que expone la configuración, el orden fstab → fix-boot → initcpio → GRUB y los subvolúmenes Btrfs. La simulación existente de `fix-boot` ejecuta comandos/presets reales en un root temporal por arquitectura. **No ejecuta Calamares, no genera un fstab final de disco ni sustituye `tests/vm/install_e2e.py`;** hoy la instalación real de QEMU que se exige es Niri x86_64, UEFI, Btrfs.

Lo que todas comparten (ediciones, listas, `file_permissions`, crates, a qué
paquete pertenece un comando) está en `tests/testlib.py`. Si un comando nuevo
no se llama como su paquete, añádelo a `tests/command_providers.toml`; las
unidades de paquetes van en `tests/unit_providers.toml`. La capa de contenedor
comprueba esas tablas contra `pacman -F`.

## Problemas conocidos: `tests/known_issues.toml`

Cuando una prueba nueva encuentra un fallo real que no se arregla en el mismo
cambio, el fallo se apunta ahí con su id (la prueba lo imprime entre
corchetes) y una nota. La prueba deja de fallar por ese id, pero:

- si aparece un fallo distinto, falla;
- si el fallo apuntado se arregla, falla hasta que se borra la entrada.

La lista solo puede acortarse. No es un sitio para silenciar lo que rompe un
PR: CODEOWNERS pide revisión de quien mantiene el CI para cualquier cambio en
`tests/`.

## Autoprueba: `tests/mutations`

`tests/mutations/mutations.toml` es una lista de regresiones reales y
realistas (quitar `foot` de la lista x86_64, borrar el permiso de
`churros-niri-session`, mover `grub-theme` antes de `bootloader`, una
comilla sin cerrar en un script que solo corre al instalar...). `./churros
test --mutations` aplica cada una en una copia del repo y exige que la prueba
indicada falle con el mensaje esperado. Si una sobrevive, una prueba se ha
debilitado.

Las mutaciones **nuevas** van en `tests/mutations/mutations.d/<tema>.toml`, un
fichero por PR, con el mismo formato. `mutations.toml` ya no crece
(`test_mutations_toml_does_not_grow`): cuando todas se añadían al final de ese
fichero, cada PR fusionado dejaba en conflicto a los demás. `run_mutations.py`
lee los dos y rechaza un nombre repetido entre ficheros.

Cada vez que se arregla un fallo, la prueba que lo habría detectado lleva su
mutación.

`./churros test --container --mutations` ejecuta las de `requires =
"container"` dentro del contenedor (semanal en `rust.yml`). Las mutaciones de
`rust/` compilan en las copias: cada copia usa su propio `CARGO_TARGET_DIR`.
La base parte del compartido y compila en la línea base (con 30 min de plazo,
por si el target está frío o viejo); cada worker parte de lo que compiló la
base. Al sembrar un target se olvida lo compilado del workspace (sus binarios
llevan dentro las rutas de la copia que los compiló) y se quedan las
dependencias. Cargo identifica los crates del workspace por su ruta relativa
a la raíz y decide por fecha: con un target común, un worker ejecutaría el
binario que acaba de compilar otro, y el `build-rust.sh` del repo original
metería en la ISO un binario compilado desde una copia mutada. En el
contenedor van 2 workers por defecto. Una prueba que agota su plazo recibe
SIGTERM (para cerrar lo que abrió) y, 15 s después, SIGKILL a todo su grupo.

## Apps GTK en Broadway: `./churros test --gui`

`cargo test` no abre ninguna ventana. `./churros test --gui` ejecuta en el
contenedor Arch, cada una sobre su `gtk4-broadwayd` privado, dos pruebas (que
falle una no impide la otra; en `rust.yml` son dos pasos):

- `scripts/test-tour.py`: los tests `#[ignore]` del recorrido, que manejan por
  API sus páginas de personalización e instalación (con un `yay` y terminales
  falsos).
- `scripts/test-gui-smoke.py`: compila el workspace en release (el perfil de
  la ISO, con `panic = "abort"`) y arranca cada binario desplegado
  (`deploy = true`) y `churros-popup` con cada nombre de `POPUPS`, dentro de
  `dbus-run-session`, con HOME (copia del skel) y $XDG_RUNTIME_DIR propios.
  Cada arranque se hace dos veces: tal cual (en el contenedor faltan nmcli,
  wpctl, upower, niri...) y `[herramientas fallan]`, con cada programa que
  lanzan las apps (el escaneo de `test_references.py`) sustituido por uno que
  escribe un error y sale con 1, como `wpctl` antes de que arranque PipeWire.
  Falla si la app termina antes de 5 s (con cualquier código o señal) o si su
  salida o su log de `$XDG_RUNTIME_DIR/churros` contiene `panicked at`; un `Gtk-CRITICAL`
  solo se avisa. `-k <texto>` arranca solo los que lo contienen
  (`python3 scripts/test-gui-smoke.py -k churros-settings`).

Ninguna de las dos usa la bienvenida, los ajustes, el centro de control o los
popups después de abrirlos; el arranque en QEMU abre además Ajustes y el centro
de control en la sesión niri real.

## Lo que Ajustes escribe en el config de niri

`churros-settings` reescribe `~/.config/niri/config.kdl` (`niri_config.rs`,
`keyboard.rs`, `window_rules_service.rs` y `cursor.rs` de
`rust/preferences/src/services`). niri rechaza el fichero entero por un escape
inválido en una regex, un entero donde espera un decimal o un atajo repetido, y
la sesión siguiente arranca sin la configuración de ChurrOS. El test de cargo
`services::niri_writers` aplica cada llamada que hacen las páginas, con los
extremos de sus controles, a una copia del config del skel: comprueba que
cambia lo que debe, que no borra nodos de primer nivel ajenos y que guardar sin
tocar nada deja el fichero byte a byte igual. `tests/container/test_niri_config.py`
lo ejecuta y pasa `niri validate` por cada resultado (id
`niri-writers:<llamada>`). Un servicio nuevo que escribe `config.kdl` entra
solo en la comprobación: cada llamada de una página a él necesita un caso en
`niri_writers.rs`, o declararse en `NOT_NIRI_WRITERS` si no escribe el config.

## Capas que necesitan la ISO

`iso.yml` corre de forma nocturna en `main` y a mano; `iso-arm64.yml` corre a diario en `main` y a mano. No son checks de cada pull request ni prueban la instalación al disco. Los artefactos temporales de ISO/CI tienen retención limitada y no equivalen a una publicación estable o firmada. x86_64 arranca el Live por UEFI y por BIOS cuando la selección del workflow lo indica; ARM64 pasa auditoría de contenido, pero no tiene prueba de arranque en este workflow.


`tests/iso/check_iso.py` audita la ISO sin arrancarla: entradas El Torito,
`archisosearchuuid`, permisos reales dentro de `airootfs.sfs`, que las apps
Rust y Calamares (con sus módulos) son ELF de la arquitectura con todas sus
bibliotecas, la sesión de greetd, los usuarios, `pkglist`, los enlaces de
systemd y `/etc/calamares`.

Con una ISO de ChurrOS 2.0 (Debian, `live/filesystem.squashfs`) solo comprueba, de momento, que la raíz y nada del sistema fuera de `/home`, `/root` y `/tmp` tenga UID o GID de usuario (1000-59999), y que `sudo`, `su`, `passwd` y `pkexec` sean setuid de root (`0 4755`). Lee el squashfs desde dentro de la ISO, sin extraerlo. `churros-live-niri-2.0-alpha.iso` (26 de diciembre de 2026) falla aquí: se rehízo desde un squashfs extraído sin root. La misma comprobación la hace `debian/check-system-permissions.sh` dentro del chroot de Cubic (`tests/static/test_debian_permissions.py`).

`tests/vm/boot_smoke.py` arranca la ISO en QEMU por el camino real (UEFI y
GRUB, o BIOS y syslinux) y habla con `qemu-guest-agent`, que instalan todas las
ediciones salvo `pi` (fallo conocido `edition-pkg:pi/aarch64:qemu-guest-agent`).
Comprueba desde dentro que systemd termina sin unidades fallidas; que greetd
abre una sesión activa de `churros` (logind la registra como `tty`, así que lo
gráfico se comprueba por los procesos del escritorio, el IPC de niri y la
pantalla); que el gestor de usuario de `churros` no tiene unidades fallidas ni
mal escritas y que los temporizadores del skel están activos; que los procesos
del escritorio siguen vivos; que niri tiene abierta la bienvenida y que
Ajustes y el centro de control abren su ventana; que el diario no tiene errores
de permisos, de ejecución ni de configuración (un id por fallo); que no hay
core dumps y que la pantalla no está negra. Deja `serial.log`, `journal.txt`,
`screen.png` y `report.json` en `out/boot-<iso>-<firmware>/` (y como artefacto
del CI), también si el arnés falla a medias; si la prueba no llega al final,
no da por arreglado ningún fallo conocido.

```bash
./churros build
./churros test --iso --boot
python3 tests/vm/boot_smoke.py out/ChurrOS-*.iso --firmware bios --keep
```

La VM recibe una GPU con 3D (virgl): niri 26.04 descarta el renderizado EGL
por software, así que con una `virtio-vga` sin 3D arranca sin ninguna salida y
la pantalla queda negra (lo mismo le pasa a quien prueba ChurrOS en una VM sin
aceleración 3D). Si el equipo tiene GPU, QEMU usa su nodo DRM
(`egl-headless`); si no, como en los runners de GitHub, abre su ventana SDL en
un Xvfb privado y usa el GL de Mesa (`xvfb`, `x11-apps`, `qemu-system-gui`,
`libgl1-mesa-dri`). La captura de pantalla sale de esa ventana con `xwd`.
`--gpu plain` reproduce el caso sin 3D.

Con KVM tarda 2-4 minutos; sin KVM (emulación por software, con virgl) unos
8-10. La espera sale del acelerador que usa la VM: una ISO i686 o aarch64 en un
equipo x86_64 va por TCG aunque haya `/dev/kvm`.

## QA visual

`tests/static/test_visual_classify.py` cubre el clasificador de
`scripts/qa/visual/classify.py`. El workflow
`.github/workflows/visual-qa-classify.yml` corre en cada pull request: aplica
las reglas de ruta y, solo si el diff es ambiguo, consulta a Jev y en su
defecto a Claude Haiku. Publica la salida `visual` y la etiqueta `visual-qa`.
No forma parte de `./churros test` y no es un check requerido.
`.github/workflows/visual-qa-iso.yml` construye la ISO del PR y la de main
solo cuando `visual=true`, y `scripts/qa/visual/build-local.sh` hace lo mismo
fuera del runner. `.github/workflows/visual-qa-capture.yml` arranca esas ISO
y deja las capturas en `out/before` y `out/after`.
`.github/workflows/visual-qa-report.yml` las compara, sube el informe y
comenta la pull request, sin un status que bloquee el merge. El detalle
está en [qa-visual.md](qa-visual.md).

## Reglas para cambios hechos con ayuda de IA

- No se borra, se salta ni se suaviza una prueba para que el CI pase. Si una
  prueba falla, o el cambio está mal o la prueba tiene un error que hay que
  explicar en el PR.
- Un fallo arreglado lleva la prueba que lo habría detectado y su mutación.
- Una entrada nueva en `known_issues.toml` explica qué falla y por qué no se
  arregla en ese PR.
- `AGENTS.md` describe el sistema tal como es: `test_repo_wiring.py` falla si
  afirma cosas que el repo contradice.

## Instalación completa en QEMU

`tests/vm/install_e2e.py` (`./churros test --install [ISO]`, #297) instala la
ISO con Calamares de verdad y arranca el disco resultante. No hay chroot ni
edición del sistema instalado: si algo pasa, es porque el instalador lo hizo.

**Fase 1, sistema Live.** La VM lleva la ISO y un QCOW2 nuevo de 20 GiB, con
el número de serie `churros-e2e-target`, como único disco. Antes de abrir
Calamares la prueba exige que el invitado vea un solo disco, con ese número
de serie, ese tamaño y sin particiones ni firmas; si no, aborta. Abre
Calamares como la bienvenida (`/usr/local/bin/calamares`, usuario
`churros`) y lo recorre con el teclado de QEMU (QMP `send-key`), porque
Calamares no tiene modo desatendido:

- Alt+N para «Siguiente» en bienvenida, ubicación y teclado;
- en particiones, Alt+V (el campo del disco) y Tab llegan a «Borrar disco»,
  con btrfs y sin swap, que son los valores por defecto;
- en usuarios, el nombre «Prueba» (acceso `prueba`, el que propone
  Calamares) y una contraseña aleatoria en cada ejecución, que no se guarda;
- Alt+I para «Instalar» (`prompt-install: false`).

Cada paso que importa se confirma en el registro de `calamares -d`, no por
tiempo: requisitos comprobados, `InstallChoice Config::Erase`, la última
cola de particionado (`## Device:`), que tiene que ser solo el disco de la
prueba, el resumen y el primer trabajo. Si una marca no llega, el resultado
es `bloqueo-ui` y no se pulsa nada más. Con un disco que ya tiene
particiones, Calamares añade opciones («Instalar junto a», «Reemplazar»)
y la misma tecla elegiría otra cosa: por eso el disco siempre empieza vacío
y por eso se comprueba la elección.

**Fase 2, primer arranque.** Sin ISO y con una NVRAM UEFI nueva, así que
arranca por el cargador de respaldo `EFI/BOOT/BOOTX64.EFI`
(`installEFIFallback`). Comprueba la raíz btrfs en el disco de la prueba, la
edición y la versión, ninguna unidad fallida, NetworkManager y greetd, que
no queden el usuario `churros`, reglas `NOPASSWD` ni claves SSH de host del
Live, que greetd use ReGreet sin autologin y que `verify-install` se haya
ejecutado. Al final escribe la contraseña en ReGreet y espera la sesión
niri de `prueba`, sin unidades de usuario fallidas.

**Informe.** En el directorio de artefactos (`out/install-<iso>/`, o
`--artifacts`) quedan `report.json`, con `resultado` (`completa`,
`bloqueo-ui`, `error`, `timeout`, `fallo-arranque` o `fallo-validacion`) y
la fase; `calamares.log`; `particiones.txt`; y en `live/` e `instalado/` la
consola serie, la línea de QEMU, `journal.txt` y capturas de cada paso
(hechas con `grim` dentro del invitado). Se guardan también cuando falla.
El QCOW2 se borra al terminar salvo con `--keep-disk`.

**Relectura del medio (#427).** Si la comprobación de `airootfs.sfs` de
`shellprocess@boot-nocow` tuvo que leerlo dos veces, la instalación sigue y
la prueba no falla, pero `report.json` lleva `"relectura_airootfs": true`,
queda `dmesg-relectura.txt` del Live y, en GitHub Actions, la ejecución
muestra un aviso. Es el punto de partida para buscar la causa.

```bash
./churros test --install                       # la ISO más reciente de out/
python3 tests/vm/install_e2e.py out/ChurrOS-*.iso --keep-disk
```

Límites: solo la edición niri x86_64 por UEFI. XFCE (otra sesión), server
(sin escritorio), BIOS y aarch64 se añadirán cuando pasen en CI. Con KVM
tarda unos 10 minutos; en `iso.yml` corre después del arranque UEFI de la
edición niri. `tests/static/test_install_e2e.py` prueba sin VM lo que decide
qué disco se borra y qué cuenta como sistema limpio.

## Actualización desde la versión publicada

`./churros test --upgrade [ISO]` (#429) usa la misma prueba con una tercera
fase. Sin ISO, descarga la `UPGRADE_FROM` de `scripts/cli/test.sh` (hoy la
1.6 niri) en `out/anteriores/` y la comprueba con el `SHA256SUMS-<versión>`
adjunto a su release de GitHub, otro canal que el servidor de descargas: si
no coincide, la borra y para. Construye en el contenedor el bundle del
repositorio con `scripts/build-churros-release.sh`, firmado con una clave
minisign desechable y en `out/ota-e2e/` (`CHURROS_RELEASE_OUT`), sin tocar
`release/`. Después instala la ISO anterior y hace el primer arranque como
`--install`.

**Fase 3, actualización.** En el sistema instalado, y solo mientras dura:

- `download.churroslinux.org` apunta a `127.0.0.1` en `/etc/hosts`, un
  servidor HTTPS dentro del invitado (certificado propio, de confianza solo
  ahí) sirve `churros/x86_64/`, y la clave pública fijada es la desechable;
- si el bundle no tiene una versión mayor que la instalada (en `main`, antes
  de cambiar `VERSION`), se reetiqueta como `<instalada>.1` y se vuelve a
  firmar, porque `churros-update-utils` solo instala versiones más nuevas;
- ejecuta como root el `churros-update-utils` **del sistema instalado**, el
  de la versión anterior, que es el que usará la gente. Polkit y
  `churros-pkexec` los prueba `polkit.yml`.

Comprueba que el actualizador verificó la firma e instaló la versión, el
snapshot `churros-utils-pre-<versión>`, que cada fichero del bundle quedó tal
cual, que la clave pública vuelve a ser la oficial (la lleva el bundle) y que
no quedan el servidor, el certificado ni la línea de `/etc/hosts`. Apaga,
arranca otra vez solo el disco y comprueba la versión nueva, ninguna unidad
fallida y el inicio de sesión real en ReGreet. Los artefactos añaden
`actualizado/` y `actualizacion.txt` (la salida del actualizador); el
resultado `fallo-actualizacion` es que el actualizador no terminó bien.

```bash
./churros test --upgrade                       # descarga la 1.6 y usa el bundle del repo
python3 tests/vm/install_e2e.py out/anteriores/ChurrOS-1.6-niri-x86_64.iso --upgrade out/ota-e2e
```

No cubre la clave de releases real (no está en la CI), ni la actualización
de paquetes con pacman (#141), ni el botón de Ajustes. Al publicar una
versión nueva, `UPGRADE_FROM` pasa a ser esa versión, y la clave de la caché
de `iso.yml` cambia con ella (lo comprueba `test_install_e2e`).

## Lo que todavía se prueba a mano

- La instalación con Calamares de las ediciones XFCE y server, la
  instalación por BIOS y la de aarch64 (niri x86_64 UEFI ya es automática).
- Las ediciones `pi` (aarch64) e i686 no se arrancan en CI.
- Hardware real: Wi-Fi, Bluetooth, audio, suspensión.
- Usar la bienvenida, los ajustes, el centro de control y los popups (pulsar,
  cambiar de página): `./churros test --gui` y el arranque solo comprueban que
  abren.
