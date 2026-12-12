# Guía de uso de ChurrOS

Esta guía ayuda a probar, instalar, actualizar y recuperar ChurrOS. Las instrucciones de instalación corresponden al instalador Calamares de las ediciones de escritorio; la edición server tiene limitaciones descritas más abajo.

## Antes de instalar

- Descarga una ISO desde el sitio oficial enlazado en el [README](../README.md). Confirma que el nombre de la edición y la arquitectura coincidan con tu equipo.
- Haz una copia de seguridad de tus documentos. El particionado automático puede borrar el disco o las particiones que selecciones.
- Si vas a verificar la descarga, compara el hash completo con el `SHA256SUMS-<versión>` de tu ISO, publicado junto a ella (para la 1.6, [`SHA256SUMS-1.6`](https://download.churroslinux.org/SHA256SUMS-1.6)). En Linux usa `sha256sum -c SHA256SUMS-1.6 --ignore-missing` y comprueba que la salida nombra tu ISO con `OK`; en PowerShell calcula el valor con `Get-FileHash archivo.iso -Algorithm SHA256` y compáralo con el publicado. Hasta la 1.5.7, **el archivo de sumas está en el mismo servidor y no está firmado: ayuda a detectar daños accidentales, pero no autentica al publicador.** Desde la 1.6, `SHA256SUMS-<versión>` lleva al lado su firma `.minisig`, que se comprueba con `minisign` y la clave pública del repositorio; los pasos están en las notas de cada release y en [Publicaciones](release.md).
- Graba la ISO en una memoria USB con una herramienta de escritura de imágenes. La operación borra el contenido de la memoria; confirma cuidadosamente el dispositivo de destino.

## Probar el sistema Live

1. Arranca el equipo desde la memoria USB. Puede ser necesario elegirla en el menú de arranque del firmware.
2. En el menú de ChurrOS, elige el arranque normal. La opción de accesibilidad está disponible si necesitas lector de pantalla.
3. La sesión Live inicia automáticamente. Los cambios realizados en esta sesión se pierden al apagar.
4. Comprueba que funcionan la pantalla, el teclado, la red, el audio y los dispositivos que necesites antes de instalar.
5. Abre **Install ChurrOS** para iniciar Calamares cuando estés listo.

La disponibilidad de Wi-Fi, Bluetooth, gráficos, suspensión y otros dispositivos depende del hardware; una prueba en una máquina virtual no confirma su funcionamiento en tu equipo.

## Usar el escritorio

**Estado de verificación:** los atajos que se enumeran abajo se cotejaron con los ficheros de configuración enviados en la ISO, y los nombres/acciones de Ajustes con la documentación y el código actuales. La guía no afirma que cada interacción se haya ejecutado manualmente en un equipo físico. Aparatos, gráficos, suspensión y comportamiento de login deben comprobarse en el equipo donde se instale.

### Abrir aplicaciones y moverte

- **Niri + Noctalia:** `Super` es la tecla Windows (o Command, según el teclado). `Super + Space` abre el lanzador de Noctalia; `Super + Shift + Space` abre el lanzador alternativo Fuzzel; `Super + Return` abre Foot; `Super + E` abre Archivos (Thunar). `Super + Flechas` mueve el foco; `Super + Shift + Flechas` mueve ventanas/columnas. `Super + Shift + /` muestra los atajos configurados. La [guía de atajos del Tour](churros-tour.md) y la [configuración del escritorio](desktop-config.md) describen la edición.
- **XFCE:** abre el menú de aplicaciones desde el panel inferior. El atajo `Super + T` abre la terminal; `Super + E` abre Archivos; `Super + L` solicita bloquear la sesión.
- **Raspberry Pi Lite e i686:** son experimentales y sus funciones no tienen el mismo alcance que Niri/XFCE; consulta [Ediciones](../README.md#ediciones). La edición Server instalada no incluye escritorio.

### Conectividad, audio y pantalla

En Niri o XFCE puedes abrir **Ajustes** y elegir **Conectividad**, **Audio**, **Pantalla** o **Energía**. La página de Conectividad lista los dispositivos que detecta NetworkManager/Bluetooth; activa Wi-Fi, elige una red y, si está protegida, completa la solicitud de credencial en la ventana. Audio permite escoger la salida o el micrófono y cambiar volumen/silencio. Pantalla cambia los ajustes que exponga el hardware y Energía muestra los perfiles disponibles. Si no aparece un adaptador o no hay cambio de estado, guarda el modelo del equipo y los logs; no interpretes la ausencia de un dispositivo opcional como un fallo confirmado. Los detalles de la app están en [Ajustes](preferences.md#árbol-de-páginas).

La compatibilidad con tarjetas Wi-Fi, Bluetooth, audio, monitores externos, brillo, suspensión y firmware **no se ha verificado en todos los equipos físicos**. No uses resultados de QEMU como prueba de que esos dispositivos funcionarán en tu computadora.

### Cuenta y pantalla de inicio de sesión

La cuenta normal se crea en Calamares. En **Ajustes → Usuarios y Login** puedes revisar el nombre de la sesión, cambiar la opción de inicio automático si está disponible y abrir las opciones visuales de la pantalla de login. Esa pantalla **no crea usuarios ni cambia contraseñas**. No actives inicio automático en un equipo compartido o expuesto a otras personas; para Server, sigue la sección de [SSH y consola](server.md#conectarse-tras-instalar).

### Configuración y copias

Ajustes conserva preferencias y ofrece herramientas de copia/restauración de configuraciones, pero eso no sustituye un respaldo de documentos y proyectos. Antes de importar o restablecer configuración, revisa el archivo y confirma qué opciones se van a reemplazar; conserva una copia externa de tus archivos personales.

Las opciones de las apps dependen de la edición y de la sesión activa: por ejemplo, los controles del shell Niri usan Noctalia por defecto y algunas páginas avanzadas solo aparecen en Niri. El índice funcional está en [Apps](apps.md) y [Ajustes](preferences.md).

## Instalar desde Calamares

1. Conecta la alimentación si es un portátil y respalda los archivos importantes.
2. Abre **Install ChurrOS**, selecciona idioma, ubicación y distribución del teclado.
3. Elige el dispositivo y el esquema de particiones con cuidado. Revisa la pantalla de resumen antes de confirmar: las operaciones seleccionadas pueden borrar datos.
4. Crea tu usuario y establece una contraseña segura. La cuenta automática sin contraseña del Live es temporal y se elimina durante la instalación.
5. Espera a que finalice la copia y la configuración. Si aparece un error, conserva el texto o una foto de la pantalla antes de reiniciar.
6. Reinicia cuando Calamares lo indique y retira la memoria USB cuando el equipo empiece a reiniciar.
7. En el sistema instalado inicia sesión con la cuenta creada. El primer inicio no usa el autologin de la sesión Live.

### ¿Necesito internet durante la instalación?

Calamares **no descarga actualizaciones ni paquetes adicionales**, tengas o no conexión: copia el sistema incluido en la ISO. La red del Live puede servirte para otras tareas, pero conectarla no convierte esta instalación en una instalación en línea ni actualiza los paquetes. Después del primer inicio, con conexión a internet, actualiza desde **Ajustes → Actualizaciones** o con `sudo pacman -Syu`. Si instalas sin conexión, el sistema arranca con las versiones que venían en la ISO; actualízalo cuando tenga acceso a los repositorios. La implementación actual y sus módulos están descritos en la [referencia del instalador](installer.md).

La edición server tiene un escritorio mínimo en el Live para ejecutar el instalador; el sistema instalado es de consola y no ofrece instalación por consola en esta versión. La edición i686 no incluye Calamares. Verifica las ediciones y arquitecturas disponibles en el [README](../README.md#ediciones) antes de descargar.

## Actualizar

- Instala las actualizaciones del sistema desde **Ajustes → Actualizaciones**, o usa `sudo pacman -Syu` en una terminal.
- Revisa la lista de cambios que presenta pacman y no apagues el equipo durante una actualización.
- Flatpak y las utilidades de ChurrOS se gestionan desde la misma pantalla cuando hay una publicación disponible.
- Reinicia si la actualización reemplazó el kernel o si el sistema lo solicita.

No ejecutes `pacman -Sy` de forma aislada: sincronizar las bases sin actualizar los paquetes puede dejar una actualización parcial. No interrumpas una transacción de pacman en curso.

**Seguridad de las actualizaciones:** hasta que ChurrOS publique una clave de confianza y exija validar la firma del manifiesto antes de instalar utilidades, el hash SHA-256 servido por el mismo servidor no protege contra la sustitución coordinada del manifiesto y del archivo. Consulta [Publicaciones](release.md); no interpretes este mecanismo como autenticación criptográfica completa.

## Recuperar el sistema con Btrfs

La instalación predeterminada usa Btrfs y crea snapshots antes de transacciones de pacman. Si una actualización deja el sistema inutilizable:

1. Arranca con una ISO Live de ChurrOS y abre una terminal.
2. Identifica la partición Btrfs con `lsblk -f`. Si el disco usa LUKS, abre primero el volumen cifrado con `cryptsetup` desde el Live.
3. Lista los snapshots desde el nivel superior del volumen:

   ```sh
   sudo mount -o subvolid=5 /dev/LA_PARTICION_BTRFS /mnt
   ls /mnt/@snapshots
   cat /mnt/@snapshots/FECHA-HORA/meta.txt
   sudo umount /mnt
   ```

4. Confirma la fecha y el motivo del snapshot. Restaurar devuelve tanto el sistema como `/home` a ese punto; los datos posteriores permanecen en el subvolumen resguardado `@home.broken-*`.
5. Restaura el snapshot elegido:

   ```sh
   sudo churros-snapshot restore -d /dev/LA_PARTICION_BTRFS FECHA-HORA
   ```

6. Reinicia y comprueba el inicio de sesión. No borres los subvolúmenes `*.broken-*` hasta copiar los archivos que quieras conservar.

Reemplaza los marcadores por la partición y el identificador reales. Si el sistema usa ext4, no hay snapshots Btrfs que restaurar. Los detalles y las opciones de limpieza están en [Rollback](rollback.md).

## Cuando algo falla

- **No arranca desde USB:** vuelve a descargar la ISO, compara su hash si existe uno oficial, recrea la memoria y prueba otro puerto. Revisa el modo UEFI/Legacy admitido por la imagen.
- **Pantalla negra o resolución incorrecta:** prueba la opción de compatibilidad gráfica disponible en el menú y anota GPU, firmware y modo de arranque.
- **Calamares falla:** no repitas una operación de particionado destructiva a ciegas. Guarda el error y la edición, arquitectura y modelo de almacenamiento.
- **No hay red o no funciona un dispositivo:** recoge marca/modelo y el resultado de `lspci -nn` y `lsusb` cuando estén disponibles.
- Busca primero en los [issues de ChurrOS](https://github.com/ChurrOS-GNU-Linux/ChurrOS/issues). Para un error nuevo, incluye la edición, arquitectura, pasos para reproducirlo y registros pertinentes. No publiques claves, contraseñas ni datos personales.

## Alcance de esta guía

ChurrOS está en desarrollo y sus ISO y paquetes pueden cambiar con los repositorios rolling de Arch. Las instrucciones describen el estado actual del repositorio; no constituyen una garantía de compatibilidad con todos los equipos ni de recuperación de datos. Antes de una instalación o restauración, mantén una copia externa de los archivos importantes.
