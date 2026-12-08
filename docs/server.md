# Edición servidor

Edición de ChurrOS para servidores: el sistema instalado arranca sin escritorio gráfico y se administra por SSH.

```bash
./churros build --edition server
```

Antes de usarla en una máquina expuesta a la red, lee [Qué activa y qué no](#qué-activa-y-qué-no) y [Endurecimiento opcional](#endurecimiento-opcional): el cortafuegos deja pasar SSH y deniega el resto del tráfico entrante desde el primer arranque; fail2ban viene instalado pero **no** está activo, y el sistema se actualiza solo cada noche.

---

## Qué es y qué no es

Esta edición tiene una restricción propia que conviene entender antes de usarla: **el instalador de ChurrOS es Calamares, que es gráfico**, así que la ISO necesita una sesión gráfica para mostrar la ventana del instalador.

| Pieza | Qué lleva |
|---|---|
| La **ISO** | Un XFCE mínimo. Es lo que ves al arrancar y lo que hospeda el instalador. |
| El **sistema instalado** | Arranca sin escritorio. `configure-server` deshabilita greetd al terminar la instalación y quita los paquetes del escritorio (ver [Qué quita al instalar](#qué-quita-al-instalar)). |
| El **arranque** | `multi-user.target`: consola de texto, sin display manager. |

Es decir: el escritorio de la ISO es una herramienta de instalación, no parte del producto final.

---

## Peso

Cifras del commit que creó la edición (`0d0410c`, septiembre de 2026): cierre de dependencias medido contra las bases de pacman de Arch. Las listas han cambiado desde entonces (hoy tienen 187 entradas la de server, 219 la de xfce y 221 la de niri) y el repositorio no tiene un script para repetir la medida, así que tómalas como orden de magnitud.

| Edición | Paquetes con dependencias | Instalado |
|---|---|---|
| server | 279 | **1843 MiB** |
| xfce | 318 | 3097 MiB |
| niri | 309 | 3142 MiB |

En esa medida, la edición server ocupaba un 41 % menos que la edición Niri.

---

## Qué incluye

### Base

- Arch Linux `x86_64`. El sistema instalado usa btrfs por defecto (ext4 es la otra opción del instalador) y GRUB, en BIOS y en UEFI. La ISO arranca con Syslinux en BIOS y GRUB en UEFI ([boot.md](boot.md)).
- NetworkManager. El Wi-Fi va con `wpa_supplicant`: `iwd` está instalado, pero Calamares deshabilita `iwd.service`.
- PipeWire **no** se incluye: es una edición sin audio.
- La ISO lleva Calamares y las apps propias de ChurrOS, como las demás ediciones. En el sistema instalado, `configure-server` retira las apps de escritorio (ver [Qué quita al instalar](#qué-quita-al-instalar)). El tema de GRUB se instala igual que en las otras ediciones.

### Herramientas

`htop`, `tmux`, `lsof`, `jq`, `strace`, `git`, `procps-ng` (pgrep/pkill/top), `pciutils` (lspci), más las que ya traía la base: `btrfs-progs`, `lvm2`, `mdadm`, `cryptsetup`, `nvme-cli`, `smartmontools`, `rsync`, `curl`, `tcpdump`, `vim`, `nano` y las páginas de manual.

---

## Qué activa y qué no

Estado de cada servicio en el sistema instalado. Lo decide `archiso/airootfs/usr/share/churros/scripts/configure-server`, que Calamares ejecuta en el paso `shellprocess@post-install`.

| Unidad | Estado |
|---|---|
| `sshd` | **Habilitado.** Escucha en el puerto 22 desde el primer arranque. Las ediciones de escritorio no lo habilitan. |
| `chronyd` | Habilitado. Mantiene la hora sincronizada; sin reloj fiable falla el TLS de `pacman`. |
| `NetworkManager` | Habilitado. |
| `ufw` | **Activo desde el primer arranque.** `configure-server` escribe la regla `22/tcp` en `/etc/ufw/user.rules` (y en `user6.rules` si `IPV6=yes` en `/etc/default/ufw`) y deja `ENABLED=yes` en `/etc/ufw/ufw.conf`. No invoca `ufw` en el chroot del instalador: con `/proc` y `/sys` del Live montados, `ufw allow` o `ufw enable` tocarían el kernel del instalador. `ufw.service`, que ya se habilita, carga las reglas al arrancar. La política por defecto descarta el tráfico entrante que no sea `22/tcp`. |
| `fail2ban` | **Instalado, pero ni habilitado ni configurado.** No protege SSH hasta que lo actives. |
| `churros-update.timer` | **Habilitado: actualización desatendida diaria** (ver [Actualizaciones automáticas](#actualizaciones-automáticas)). |
| `greetd` | Deshabilitado. El módulo `services-systemd` de Calamares lo habilita con `mandatory: true`; `configure-server` lo revierte y fija `multi-user.target` como destino por defecto. |

### Actualizaciones automáticas

`configure-server` habilita el timer de sistema `churros-update.timer` (`archiso/airootfs/etc/systemd/system/`). Cada día a las 04:00, con un retraso aleatorio de hasta 30 minutos, lanza `churros-update.service`, que ejecuta como root `/usr/local/bin/churros-update-auto`. Ese script hace, sin pedir confirmación:

1. `pacman -Syu --noconfirm`
2. `flatpak update -y`
3. `churros-update-utils`, que descarga e instala el paquete de utilidades de ChurrOS si el manifiesto anuncia una versión distinta de la instalada ([privileged-execution.md](privileged-execution.md)).

Como el timer tiene `Persistent=true`, si el servidor estaba apagado a esa hora la actualización se lanza en el siguiente arranque. No reinicia el equipo: un kernel nuevo se usa a partir del próximo reinicio. Con btrfs, el hook `50-churros-snapshot` crea un snapshot antes de cada transacción de pacman, así que una actualización que rompa algo se puede deshacer ([rollback.md](rollback.md)). Toda la salida (pacman, flatpak, utilidades y sus errores) va al journal del servicio, con una copia en `/var/log/churros-update.log`. La última línea es el resultado, con el código de cada paso; si un paso falla, los siguientes se ejecutan igual y el servicio termina en `failed` (#331). En un servidor no hay escritorio, así que no se envía ninguna notificación. Desde SSH:

```bash
systemctl status churros-update.service           # ¿la última vez fue bien? (active/inactive o failed)
systemctl --failed                                # aparece aquí si falló
journalctl -u churros-update.service -n 50        # salida de la última ejecución
journalctl -u churros-update.service -g Resultado # una línea por día: correcto o FALLO (pacman=… flatpak=… utilidades=…)
```

Cuánto se conserva depende de journald: en Arch el journal es persistente (`/var/log/journal`) y se recorta solo al llegar a su límite de tamaño (`SystemMaxUse` en `journald.conf`, por defecto el 10 % del sistema de ficheros, como mucho 4 GiB). La copia de `/var/log/churros-update.log` no se rota; crece unos pocos KB por día.

Si prefieres actualizar a mano:

```bash
sudo systemctl disable --now churros-update.timer
```

`configure-server` retira del skel y de los homes existentes el timer de usuario de actualizaciones heredado: en server el mecanismo de actualización es únicamente el timer de sistema, sin depender de una sesión de usuario ni de un agente polkit.

---

## Qué quita al instalar

`configure-server` borra los 26 paquetes de escritorio (XFCE, `cage`, `greetd`, `thunar`, `gvfs`…) con un solo `pacman -Rns`. Con `-s` caen también sus dependencias que ya nada usa (`libxfce4ui`, `exo`, `garcon`, `greetd-agreety`, `vte3`…): unos 60 paquetes en total. Lo que la lista instala explícitamente y no está en el purge (`xorg-server`, `tumbler`, `network-manager-applet`…) se queda, porque `-s` nunca quita paquetes instalados explícitamente.

La lista incluye también los paquetes de `packages.server.x86_64` que dependen de los de escritorio, aunque no sean «el escritorio»: `xfwm4` (de `xfconf`), `thunar-archive-plugin` y `thunar-volman` (de `thunar`) y `gvfs-mtp` (de `gvfs`). Hace falta porque `pacman -R` es todo o nada: si un paquete que se queda depende de uno que se quita, rechaza la transacción entera (`removing xfconf breaks dependency 'xfconf' required by xfwm4`) y no borra ninguno. Antes pasaba exactamente eso: el escritorio no arrancaba, pero seguía instalado.

Si añades un paquete a la lista de la edición, mira si depende de alguno de los que se quitan (`pactree -su <paquete>` en Arch lista todas sus dependencias) y, si es así, añádelo también a `DESKTOP_PKGS`. `./churros check` falla si un paquete de las familias XFCE, Thunar, GVFS o greetd queda en la lista sin estar en el purge, o si el purge nombra un paquete que la lista no instala; las dependencias de otras familias no las ve, porque necesitan las bases de pacman.

Además de los paquetes, quita:

- Los binarios de las apps propias, que son ficheros en `/usr/bin` y no paquetes: `churros-welcome`, `churros-settings`, `churros-control-center`, `churros-popup`, `churros-tour`, `churros-apply-wallpaper`, `churros-pick-image`.
- Los lanzadores del panel de XFCE, que apuntan a esos binarios.
- `/etc/skel/.config/xfce4`, los autostart del skel y los de `/home/*`, para que ningún usuario herede la configuración del escritorio.
- `/etc/greetd/environments`.
- En el `config.kdl` de Niri (skel y homes): todas las líneas `spawn-at-startup` y las que mencionan `churros-welcome` o `churros-tour`.

Otros paquetes gráficos de la lista no están en el purge y se quedarían instalados aunque funcionara, entre ellos `xorg-server`, `gtk4`, `libadwaita` y `bazaar` (la tienda Flatpak).

Todo va registrado en `/var/log/churros-server.log`. Cada paso es tolerante a fallos: si algo falla, la instalación termina igual y queda en el log.

---

## Conectarse tras instalar

```bash
# en el servidor
ip a            # o hostname -I
systemctl status sshd
```

- El cortafuegos (ufw) está activo y permite `22/tcp`; el resto del tráfico entrante se descarta.
- `sshd` escucha en el puerto 22 de todas las interfaces, con la configuración por defecto de Arch: los usuarios normales pueden entrar con contraseña y root no (`PermitRootLogin prohibit-password`, el valor por defecto de OpenSSH). El paso post-install borra `10-archiso.conf`, que en el Live permite entrar como root con contraseña.
- El usuario es el que creaste en el instalador. Root recibe la misma contraseña si dejas marcada la casilla de usar la misma contraseña para el administrador, que viene marcada (`doReusePassword: true`).
- El post-install borra las claves de host SSH del Live; se generan otras nuevas en el primer arranque, así que la huella no coincide con la del Live.
- En la consola local, tty1 muestra el login: `configure-server` quita la máscara de `getty@tty1` y las de `plymouth-quit` y `plymouth-quit-wait`. El Live deja esas unidades de plymouth enmascaradas y el kernel arranca con `splash`; si plymouth no termina, se come las teclas y pinta encima del prompt. En el Live y en Niri/XFCE, `getty@tty1` sigue enmascarado, para que el único inicio de sesión gráfico sea greetd.

Primera conexión:

```bash
ssh usuario@IP_DEL_SERVIDOR
```

---

## Recuperar el acceso al servidor

Esta guía es de **solo diagnóstico al principio**. No abras todos los puertos ni desactives UFW por SSH: podrías exponerte o perder la conexión. ChurrOS Server habilita SSH en `22/tcp` y permite ese puerto en UFW; `fail2ban` está instalado, pero no se configura ni activa automáticamente (ver [Qué activa y qué no](#qué-activa-y-qué-no)). Estos pasos están contrastados con la configuración y comandos del repositorio, pero **todavía requieren validación en una instalación Server real**.

### 1. Comprueba que la dirección no cambió

Desde una consola local del servidor:

```sh
ip -br address
hostname -I
nmcli device status
```

Si el router entrega direcciones por DHCP, revisa también la concesión/reserva del router y conecta a la dirección actual. `hostname -I` puede mostrar más de una dirección; usa la de la interfaz de la red a la que estás conectado.

### 2. Revisa el listener, el servicio y los registros

En consola local, sin cambiar el firewall:

```sh
sudo systemctl status sshd --no-pager
sudo ss -lntp
sudo journalctl -b -u sshd --no-pager -n 100
sudo ufw status verbose
```

Busca `sshd` escuchando en el puerto 22 y una regla `22/tcp ALLOW`. En `journalctl`, revisa mensajes de configuración inválida, fallos al cargar claves o intentos denegados. No pegues logs públicos sin quitar usuarios, direcciones y otros datos privados.

Si SSH no está activo, valida primero la configuración, luego inicia o reinicia solo ese servicio desde la consola local:

```sh
sudo sshd -t && sudo systemctl restart sshd
sudo systemctl status sshd --no-pager
```

No reinicies ni recargues `sshd` si `sshd -t` informa errores; conserva el error y corrige el archivo de configuración. No cambies `PermitRootLogin` para recuperar una cuenta normal.

### 3. Comprueba la huella de la clave de host

Una reinstalación genera claves SSH de host nuevas, así que el cliente remoto puede avisar de que cambió la huella. **No borres el aviso ni aceptes la clave a ciegas.** En la consola local compara la huella publicada con la que muestra el cliente:

```sh
sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

Si el archivo no existe, consulta `/etc/ssh/` para la clave pública que el servidor ofrece; no compartas nunca la clave privada `ssh_host_*_key`. Solo después de verificar la huella por un canal de confianza, actualiza la entrada de `known_hosts` correspondiente.

### 4. Si SSH ya no permite entrar

Usa el teclado y monitor conectados al servidor: `configure-server` habilita `getty@tty1` en el sistema instalado. Desde ese login local revisa primero dirección, `sshd`, registros y `ufw` con los pasos anteriores. Una consola serie depende del firmware, la placa y su configuración, así que esta guía no supone que exista ni recomienda una velocidad de baudios universal. Si el equipo no tiene consola accesible, hará falta acceso físico o el mecanismo de recuperación que proporcione el proveedor; no se puede reparar una pérdida total de acceso por SSH desde la propia conexión perdida.

Estos pasos describen una ruta de recuperación prevista, no una garantía de acceso remoto. La cobertura con `journalctl`, claves de host, reinicio de `sshd` y UFW debe confirmarse en un Server instalado y reiniciado antes de cerrar la issue #343.

---

## Endurecimiento opcional

El cortafuegos sí lo activa la edición (ver [Qué activa y qué no](#qué-activa-y-qué-no)). Lo que sigue es opcional: fail2ban no se habilita solo.

### Comprobar el cortafuegos

```bash
sudo ufw status verbose
```

Debe aparecer `Status: active` y `22/tcp` en `ALLOW`. Si lo desactivas o lo reconfiguras a mano, añade la regla **antes** de volver a activarlo (`sudo ufw allow 22/tcp` y después `sudo ufw enable`): la política por defecto descarta el tráfico entrante (`DEFAULT_INPUT_POLICY="DROP"` en `/etc/default/ufw`) y, sin esa regla, pierdes el acceso por SSH.

### Activar fail2ban para SSH

```bash
sudo tee /etc/fail2ban/jail.d/sshd.local >/dev/null <<'EOF'
[sshd]
enabled = true
EOF
sudo systemctl enable --now fail2ban
sudo fail2ban-client status sshd
```

El paquete de Arch ya lee los registros de `sshd` desde el journal (`sshd_backend = systemd` en `/etc/fail2ban/paths-arch.conf`), así que basta con activar el jail.

---

## Limitaciones conocidas

1. **El instalador sigue siendo gráfico.** No hay instalación por consola. En servidores sin pantalla ni teclado hay que instalar por otros medios (instalación manual, `mkarchiso` con una imagen propia o provisionado).
2. **La ISO es más grande de lo que sugiere el resultado.** Lleva el escritorio solo para el instalador.
3. **Sin remoto gráfico.** No hay VNC ni RDP configurados. Para acceso gráfico hay que añadir `tigervnc`/`xrdp` a la lista y documentar su endurecimiento.
4. **No hay instalación automatizada de la edición server.** `iso.yml` construye, audita y arranca la edición server x86_64 en QEMU durante el nightly de `main` y manualmente. Esto comprueba el Live, no que Calamares instale o que el sistema instalado arranque. La prueba de instalación completa (`tests/vm/install_e2e.py`, #297) de momento solo cubre niri: server no tiene escritorio en el que iniciar sesión.
5. **SSH con contraseña.** Es lo que deja Calamares. Pasar a solo claves (`PasswordAuthentication no`) es una decisión que no se ha tomado todavía.
6. **Actualización desatendida.** El timer actualiza sin ventana de mantenimiento ni aviso (ver [Actualizaciones automáticas](#actualizaciones-automáticas)).

---

## Ficheros que la edición toca

| Fichero | Cambio |
|---|---|
| `archiso/packages.server.x86_64` | Lista de paquetes |
| `scripts/cli/build.sh` | Edición admitida y comando de la sesión Live (`/usr/bin/churros-xfce-session`, para el instalador) |
| `archiso/airootfs/usr/share/churros/scripts/configure-server` | Conversión a sistema sin escritorio y servicios |
| `archiso/airootfs/usr/share/churros/scripts/configure-greetd-session` | Sale con 0 en la edición server |
| `archiso/airootfs/root/scripts/desktop.sh` | La sesión Live usa las variables de XFCE |
| `branding/stamp-os-release.sh` | `VARIANT="Server Edition"`, `VARIANT_ID="server"` |
| `installer/calamares/modules/shellprocess-cleanup.conf` | Ejecuta `configure-server` |

---

## Verificación hecha

- Cada nombre de paquete comprobado contra las bases de pacman de Arch; los 26 del purge existen en la lista de la edición, así que `pacman -Rns` no se encuentra con nombres fantasma.
- El `pacman -Rns` del purge simulado contra las bases `core` y `extra` de Arch (cierre completo de `packages.server.x86_64`, más los extras de `netinstall`): ningún paquete que se queda depende de uno que se quita, y `-s` arrastra 36 dependencias más. Con la lista anterior de 22 la transacción fallaba por `xfwm4`, `gvfs-mtp`, `thunar-archive-plugin`, `thunar-volman` y `libxfce4ui`.
- Los seis paquetes añadidos (`chrony`, `fail2ban`, `htop`, `tmux`, `lsof`, `jq`, `strace`, `git`, `procps-ng`, `pciutils`) existen en los repos.
- `bash -n` en los scripts tocados, YAML del módulo de Calamares válido y `./churros check` en verde.

**Lo que no está verificado: el build y el arranque.** En el entorno donde se escribió esto no hay `mkarchiso`. Antes de dar la edición por buena hay que construir la ISO y arrancar un servidor instalado desde ella.
