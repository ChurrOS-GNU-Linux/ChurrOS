#!/usr/bin/env python3
"""Prueba de instalación completa: Calamares de verdad y primer arranque del disco (#297).

Fase 1, sistema Live (ISO + un QCOW2 vacío y nuevo, único disco de la VM):
- comprueba que el único disco es el de la prueba (número de serie y tamaño
  exactos, sin particiones); si no, aborta antes de abrir Calamares;
- abre Calamares como lo abre la bienvenida (/usr/local/bin/calamares, usuario
  churros) y lo recorre con el teclado de QEMU: bienvenida, ubicación,
  teclado, particiones («Borrar disco»), usuarios y resumen;
- antes de pulsar Instalar exige en el registro de Calamares la elección
  «Borrar disco» y que la cola de particionado toque solo el disco de la prueba;
- espera el final de la instalación y apaga el Live.

Fase 2, primer arranque solo desde el disco (sin ISO, NVRAM UEFI nueva: arranca
por el cargador de respaldo EFI/BOOT/BOOTX64.EFI):
- raíz btrfs en el disco de la prueba, edición y versión de la ISO;
- sin usuario, reglas NOPASSWD ni claves SSH del Live; verify-install corrió;
- greetd con ReGreet y sin autologin; ninguna unidad fallida; NetworkManager;
- inicio de sesión real: usuario y contraseña escritos en ReGreet, y la sesión
  niri de la cuenta creada por Calamares sin unidades de usuario fallidas.

Fase 3, solo con --upgrade DIR (#429): actualiza el sistema instalado, que
suele ser de una ISO anterior (./churros test --upgrade instala la 1.5.7),
con el bundle que build-churros-release.sh dejó en DIR/x86_64, firmado con la
clave desechable de DIR/clave/e2e.key:
- solo mientras dura la fase, download.churroslinux.org apunta a 127.0.0.1,
  un servidor HTTPS del invitado sirve churros/x86_64/. El certificado temporal
  se pasa a curl mediante CURL_CA_BUNDLE para el healthcheck y el actualizador;
  no se instala en el almacén global de confianza; la clave minisign es desechable;
- si la versión del bundle no es mayor que la instalada (en main antes de
  cambiar VERSION), se reetiqueta como <instalada>.1 y se vuelve a firmar:
  churros-update-utils solo instala versiones más nuevas;
- ejecuta el churros-update-utils del sistema instalado (el de la versión
  anterior, el que usará la gente) como root: polkit y churros-pkexec los
  prueba polkit.yml; comprueba la firma, el snapshot previo, que cada fichero
  del bundle quedó tal cual y que la clave pública vuelve a ser la oficial;
- quita el servidor, el certificado y la entrada de /etc/hosts, apaga y
  arranca otra vez solo el disco: versión nueva, ninguna unidad fallida e
  inicio de sesión real en ReGreet.

Nada se simula: no hay chroot manual ni edición del sistema instalado (salvo
el origen de la actualización en la fase 3, que se deshace antes de
reiniciar). La contraseña es aleatoria en cada ejecución y no se guarda.

Artefactos (también si falla): live/, instalado/ y actualizado/ (serie,
línea de QEMU, journal.txt, capturas), calamares.log, particiones.txt,
actualizacion.txt (salida del actualizador) y report.json. Si la
comprobación de airootfs.sfs tuvo que leerlo dos veces (#427), facts lleva
"relectura_airootfs": true, se guarda dmesg-relectura.txt del Live y en
GitHub Actions sale un aviso en la ejecución; la prueba no falla por ello. El campo
"resultado" distingue completa, bloqueo-ui, error, timeout, fallo-arranque,
fallo-actualizacion y fallo-validacion.

Uso:
  python3 tests/vm/install_e2e.py out/ChurrOS-....iso [--artifacts DIR]
      [--timeout SEG] [--keep-disk] [--upgrade DIR]
Con KVM tarda unos 10 minutos (unos 15 con --upgrade). Por ahora solo la edición niri x86_64 por UEFI.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests import testlib  # noqa: E402
from tests.vm.boot_smoke import Report, guest_sh, poll  # noqa: E402
from tests.vm.qemu import QMP, VM, VMError  # noqa: E402

TARGET_SERIAL = "churros-e2e-target"
DISK_SIZE = 20 * 1024 ** 3
LIVE_UID = 1000
FULL_NAME = "Prueba"
LOGIN = "prueba"
CALAMARES_LOG = "/tmp/calamares-e2e.log"
# El registro propio de Calamares (corre como root por sudo, HOME=/root). La
# salida redirigida a CALAMARES_LOG llega con retraso: los módulos Python y
# shellprocess escriben con búfer y sus líneas aparecen después de
# «Installation finished».
SESSION_LOG = "/root/.cache/calamares/session.log"

# Marcas del registro de `calamares -d` que la prueba espera antes de seguir.
REQUIREMENTS_DONE = "All requirements have been checked."
ERASE_CHOICE = "InstallChoice Config::Erase"
SUMMARY_SHOWN = "Summary for Partition"
JOBS_STARTED = "Starting job"
INSTALL_OK = "Installation finished. No error reported."
INSTALL_FAILED = "Installation failed"
# shellprocess@boot-nocow lo escribe cuando la primera suma de airootfs.sfs no
# coincide y la repite (#427). No es un fallo: la instalación sigue si la
# segunda lectura es buena, pero la prueba lo anota para buscar la causa.
REREAD_WARNING = "Warning: airootfs.sfs checksum mismatch on first read"

# Fase 3: el origen fijo de churros-update-utils, servido dentro del invitado.
# The test uses a temporary self-signed HTTPS certificate. Pin its signature
# to RSA/SHA-256 with PKCS#1 v1.5, and pass it to curl only through
# CURL_CA_BUNDLE instead of importing it into the guest's global p11-kit store.
TLS_CERT_SIGNATURE_OPTIONS = "-sha256 -sigopt rsa_padding_mode:pkcs1"

OTA_HOST = "download.churroslinux.org"
OTA_DIR = "/var/tmp/churros-e2e-ota"
TEST_CA_BUNDLE = f"{OTA_DIR}/tls.crt"
OTA_PATH = "churros/x86_64"
OTA_MARK = "# churros-e2e"
PUBKEY = "/usr/share/churros/churros-release.pubkey"
UPDATER = "/usr/bin/churros-update-utils"
SIGNATURE_OK = "Firma del manifiesto verificada."


# ------------------------------------------------------- lógica sin VM

def text_keys(text: str) -> list[list[str]]:
    """Texto -> pulsaciones (qcodes de QEMU). Solo [A-Za-z0-9 ]: es igual en los
    teclados us y es, así que no depende de la distribución del Live."""
    keys = []
    for char in text:
        if char.isascii() and char.isdigit() or ("a" <= char <= "z"):
            keys.append([char])
        elif "A" <= char <= "Z":
            keys.append(["shift", char.lower()])
        elif char == " ":
            keys.append(["spc"])
        else:
            raise ValueError(f"carácter {char!r} no se escribe igual en todos los teclados")
    return keys


def check_target(lsblk_json: str, serial: str, size: int) -> tuple[str | None, list[str]]:
    """El único disco de la VM tiene que ser el de la prueba, vacío.

    Devuelve (nombre del dispositivo o None, problemas). Con cualquier problema
    la prueba aborta antes de abrir Calamares: nunca borra otro disco."""
    try:
        devices = json.loads(lsblk_json).get("blockdevices", [])
    except (json.JSONDecodeError, AttributeError):
        return None, [f"lsblk no devolvió JSON: {lsblk_json[:200]!r}"]
    disks = [d for d in devices if d.get("type") == "disk" and not str(d.get("name", "")).startswith(("zram", "loop"))]
    problems = []
    if len(disks) != 1:
        problems.append(f"se esperaba un solo disco y hay {len(disks)}: {[d.get('name') for d in disks]}")
    for disk in disks:
        name = disk.get("name")
        if disk.get("serial") != serial:
            problems.append(f"{name}: número de serie {disk.get('serial')!r}, no {serial!r}")
        if int(disk.get("size") or 0) != size:
            problems.append(f"{name}: {disk.get('size')} bytes, no {size}")
        if disk.get("children"):
            problems.append(f"{name}: ya tiene particiones: {[c.get('name') for c in disk['children']]}")
        if disk.get("fstype") or disk.get("pttype"):
            problems.append(f"{name}: no está vacío (fstype={disk.get('fstype')!r}, pttype={disk.get('pttype')!r})")
    if problems:
        return None, problems
    return disks[0]["name"], []


def queued_devices(log: str) -> list[str]:
    """Discos de la última cola de particionado que Calamares volcó en su registro."""
    blocks = log.split("# Queue:")
    if len(blocks) < 2:
        return []
    last = blocks[-1]
    # La cola termina en la siguiente línea con marca de tiempo de Calamares.
    end = re.search(r"^\d\d:\d\d:\d\d ", last, re.M)
    last = last[:end.start()] if end else last
    return re.findall(r'## Device: "([^"]+)"', last)


def install_outcome(log: str) -> str | None:
    """'completa', 'error' o None si la instalación sigue (o no empezó)."""
    if INSTALL_FAILED in log:
        return "error"
    if INSTALL_OK in log:
        return "completa"
    return None


def media_reread(log: str) -> bool:
    """La salida del comando trae el aviso; la línea del comando que lo
    contiene empieza por la fecha y no cuenta."""
    return re.search(rf"(?m)^\s*{re.escape(REREAD_WARNING)}", log) is not None


def failure_reason(log: str) -> str:
    """El mensaje del trabajo que falló, para el informe."""
    lines = log.splitlines()
    for index, line in enumerate(lines):
        if INSTALL_FAILED in line:
            context = [l.strip() for l in lines[max(0, index - 12):index + 1]]
            return "\n".join(context)
    return ""


def greetd_autologin(config: str) -> bool:
    """greetd inicia sesión sin pedir contraseña si hay [initial_session] o si
    default_session ejecuta algo que no es el greeter."""
    if re.search(r"(?m)^\s*\[initial_session\]", config):
        return True
    match = re.search(r"(?ms)^\s*\[default_session\](.*?)(?=^\s*\[|\Z)", config)
    if not match:
        return False
    command = re.search(r'(?m)^\s*command\s*=\s*"([^"]*)"', match.group(1))
    return bool(command) and not re.search(r"\b(regreet|tuigreet|agreety|gtkgreet)\b", command.group(1))


def active_nopasswd(sudoers: str) -> list[str]:
    """Líneas NOPASSWD que no están comentadas."""
    return [line.strip() for line in sudoers.splitlines()
            if "NOPASSWD" in line and not line.lstrip().startswith("#")]


def leaked_host_keys(live: str, installed: str) -> list[str]:
    """Claves de host SSH del Live que reaparecen en el sistema instalado."""
    live_keys = {line.split()[1] for line in live.splitlines() if len(line.split()) >= 2}
    return sorted(line.split()[0] for line in installed.splitlines()
                  if len(line.split()) >= 2 and line.split()[1] in live_keys)


def regreet_remembers(state_toml: str) -> bool:
    """ReGreet guarda en /var/lib/regreet/state.toml el último usuario que entró.
    Con él, al arrancar salta la elección de usuario y sesión y ya pide la
    contraseña: un Intro de más envía una contraseña vacía (AUTH_ERR) y el
    formulario se reinicia mientras se escribe la buena."""
    return bool(re.search(r'(?m)^\s*last_user\s*=\s*"[^"]+"', state_toml))


def new_password() -> str:
    """Aleatoria en cada ejecución: letras y cifras (minclass=2 de users.conf)."""
    return "e2e" + secrets.token_hex(5) + "7"


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def offered_version(bundle: str, installed: str) -> tuple[str, bool]:
    """(versión que se ofrece, hay que reetiquetar el bundle).

    churros-update-utils solo instala una versión estrictamente mayor
    (version_gt, sort -V). En main, antes de cambiar VERSION para la release,
    el bundle tiene la misma versión que la ISO publicada: se ofrece
    <instalada>.1, que el cliente acepta ([0-9]+(\\.[0-9]+)*) y ordena después."""
    if version_key(bundle) > version_key(installed):
        return bundle, False
    return f"{installed}.1", True


def restamp_manifest(manifest: dict, version: str, sha256: str) -> dict:
    """El updates.json de build-churros-release.sh con otra versión.

    Los bundles por edición son copias del mismo tarball (mismo sha256), así
    que todos pasan a ser el tarball reetiquetado. Los nombres cambian igual
    que si VERSION fuera `version`."""
    old = manifest["version"]
    entries = [manifest, *manifest.get("editions", {}).values()]
    if len({entry["sha256"] for entry in entries}) != 1:
        raise ValueError("los bundles del manifiesto no son el mismo tarball: no se puede reetiquetar")
    token = f"-{old}-"
    new = json.loads(json.dumps(manifest))
    new["version"] = version
    for entry in [new, *new.get("editions", {}).values()]:
        if token not in entry["file"]:
            raise ValueError(f"{entry['file']} no lleva la versión {old}")
        entry["file"] = entry["file"].replace(token, f"-{version}-")
        entry["sha256"] = sha256
    return new


def manifest_to_serve(raw: bytes, manifest: dict, restamp: bool) -> bytes:
    """Bytes de updates.json que se sirven al cliente.

    Sin reetiquetar se sirve el fichero tal cual lo escribió y firmó
    build-churros-release.sh: la firma cubre esos bytes, y volver a
    serializarlo (otro sangrado, otro orden) la invalidaría. Reetiquetado,
    el manifiesto cambia y la prueba lo vuelve a firmar en el invitado."""
    if not restamp:
        return raw
    return (json.dumps(manifest, indent=2) + "\n").encode()


def manifest_files(manifest: dict) -> list[str]:
    """Ficheros que puede pedir el cliente: el general y el de cada edición."""
    names = [manifest["file"], *(entry["file"] for entry in manifest.get("editions", {}).values())]
    return sorted(set(names))


def update_problems(code: int, output: str, version: str) -> list[str]:
    """Lo que falta en la salida de churros-update-utils para dar la
    actualización por hecha."""
    problems = []
    if code != 0:
        problems.append(f"salió con {code}")
    if SIGNATURE_OK not in output:
        problems.append("no verificó la firma del manifiesto")
    if f"Utilidades de ChurrOS actualizadas a v{version}." not in output:
        problems.append(f"no dice que instaló la v{version}")
    return problems


# --------------------------------------------------- manejo de la VM

class Keyboard:
    """Teclado de QEMU (QMP send-key): Calamares no tiene modo desatendido."""

    def __init__(self, vm: VM):
        self.qmp = QMP(vm.qmp_path)

    def press(self, *combos: str, pause: float = 0.3) -> None:
        for combo in combos:
            keys = combo.split("-") if combo != "minus" else [combo]
            self.qmp.execute("send-key", keys=[{"type": "qcode", "data": k} for k in keys])
            time.sleep(pause)

    def type(self, text: str) -> None:
        for keys in text_keys(text):
            self.qmp.execute("send-key", keys=[{"type": "qcode", "data": k} for k in keys])
            time.sleep(0.12)

    def close(self) -> None:
        self.qmp.close()


def session_env(uid: int) -> str:
    return (f"XDG_RUNTIME_DIR=/run/user/{uid} DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{uid}/bus "
            f"WAYLAND_DISPLAY=$(ls /run/user/{uid} | grep -m1 '^wayland-[0-9]*$') "
            f"NIRI_SOCKET=$(ls /run/user/{uid}/niri.*.sock 2>/dev/null | head -n1)")


def as_user(user: str, uid: int, command: str) -> str:
    return f"runuser -u {user} -- env {session_env(uid)} {command}"


def screenshot(agent, user: str, uid: int, path: Path) -> None:
    """Captura con grim dentro del invitado: funciona con cualquier salida de
    QEMU (screendump no sirve con virgl y egl-headless no tiene ventana)."""
    try:
        code, out = guest_sh(agent, as_user(user, uid, "grim -s 0.5 -t png -") + " | base64 -w0", timeout=60)
        if code == 0 and out:
            path.write_bytes(base64.b64decode(out))
    except (VMError, ValueError):
        pass


def push_file(agent, data: bytes, remote: str, chunk: int = 1 << 20) -> None:
    """Copia datos al invitado con guest-file-write, en trozos de 1 MiB."""
    handle = agent.call("guest-file-open", path=remote, mode="w")
    try:
        for start in range(0, len(data), chunk):
            agent.call("guest-file-write", handle=handle,
                       **{"buf-b64": base64.b64encode(data[start:start + chunk]).decode()})
    finally:
        agent.call("guest-file-close", handle=handle)


def read_log(agent) -> str:
    _, out = guest_sh(agent, f"cat {CALAMARES_LOG} 2>/dev/null", timeout=60)
    return out


def wait_log(agent, accept, timeout: float, interval: float = 2) -> tuple[bool, str]:
    deadline = time.monotonic() + timeout
    while True:
        log = read_log(agent)
        if accept(log):
            return True, log
        if time.monotonic() > deadline:
            return False, log
        time.sleep(interval)


class Stop(Exception):
    """Fin anticipado con un resultado del informe."""

    def __init__(self, result: str, detail: str):
        super().__init__(detail)
        self.result = result


# ------------------------------------------------------------ fase 1

def install(vm: VM, agent, report: Report, artifacts: Path, password: str, timeout: float) -> None:
    live = artifacts / "live"
    shot = lambda name: screenshot(agent, "churros", LIVE_UID, live / f"{name}.png")  # noqa: E731

    _, listing = guest_sh(agent, "lsblk -J -b -o NAME,TYPE,SIZE,SERIAL,FSTYPE,PTTYPE")
    target, problems = check_target(listing, TARGET_SERIAL, DISK_SIZE)
    if not report.check("el único disco es el QCOW2 vacío de la prueba", target is not None, "; ".join(problems)):
        raise Stop("error", "destino inseguro: no se abre Calamares")
    report.facts["target"] = f"/dev/{target}"

    ok, _ = poll(agent, f"ls /run/user/{LIVE_UID} | grep -q '^wayland-[0-9]*$' && pgrep -x niri", bool, timeout)
    if not report.check("sesión Live de churros lista", ok):
        raise Stop("fallo-arranque", "el Live no llegó al escritorio")
    _, live_keys = guest_sh(agent, "cat /etc/ssh/ssh_host_*_key.pub 2>/dev/null")
    report.facts["live_host_keys"] = live_keys

    keyboard = Keyboard(vm)
    try:
        # La bienvenida y el panel de atajos tapan Calamares y le quitan el foco.
        guest_sh(agent, "pkill -x churros-welcome || true")
        keyboard.press("esc")
        guest_sh(agent, as_user("churros", LIVE_UID,
                                f"setsid -f /usr/local/bin/calamares -d >{CALAMARES_LOG} 2>&1"))
        ok, _ = wait_log(agent, lambda log: REQUIREMENTS_DONE in log, 120)
        shot("01-bienvenida")
        if not report.check("Calamares abre y comprueba los requisitos", ok):
            raise Stop("bloqueo-ui", "Calamares no llegó a la bienvenida")
        time.sleep(3)
        _, focused = guest_sh(agent, as_user("churros", LIVE_UID, "niri msg --json focused-window"))
        if not report.check("Calamares tiene el foco", "calamares" in focused.lower(), focused[:200]):
            raise Stop("bloqueo-ui", "las teclas irían a otra ventana")

        keyboard.press("alt-n"); time.sleep(3)   # → ubicación
        keyboard.press("alt-n"); time.sleep(3)   # → teclado
        keyboard.press("alt-n"); time.sleep(4)   # → particiones
        # «Seleccionar dispositivo» (Alt+V) es el ancla; con el disco vacío, el
        # siguiente control es «Borrar disco». El registro confirma la elección.
        keyboard.press("alt-v", "tab", "spc")
        ok, log = wait_log(agent, lambda log: ERASE_CHOICE in log, 30)
        shot("02-particiones")
        if not report.check("elegido «Borrar disco»", ok):
            raise Stop("bloqueo-ui", "no se eligió «Borrar disco»")
        devices = queued_devices(log)
        if not report.check("la cola de particionado solo toca el disco de la prueba",
                            devices == [f"/dev/{target}"], f"cola: {devices}"):
            raise Stop("error", "destino inseguro: no se pulsa Instalar")

        keyboard.press("alt-n"); time.sleep(3)   # → usuarios (el foco empieza en el nombre)
        keyboard.type(FULL_NAME)
        keyboard.press("tab", "tab", "tab")      # nombre de acceso y equipo: los que propone
        keyboard.type(password)
        keyboard.press("tab")
        keyboard.type(password)
        time.sleep(2)
        shot("03-usuarios")
        keyboard.press("alt-n")                  # → resumen
        ok, log = wait_log(agent, lambda log: SUMMARY_SHOWN in log, 30)
        shot("04-resumen")
        if not report.check("resumen con «Borrar disco»", ok and queued_devices(log) == [f"/dev/{target}"]):
            raise Stop("bloqueo-ui", "Calamares no llegó al resumen (¿usuario o contraseña rechazados?)")

        keyboard.press("alt-i")                  # Instalar (prompt-install: false)
        ok, _ = wait_log(agent, lambda log: JOBS_STARTED in log, 60)
        if not report.check("la instalación empieza", ok):
            shot("05-sin-empezar")
            raise Stop("bloqueo-ui", "Instalar no arrancó los trabajos")
    finally:
        keyboard.close()

    started = time.monotonic()
    ok, log = wait_log(agent, lambda log: install_outcome(log) is not None, timeout, interval=10)
    report.facts["install_seconds"] = round(time.monotonic() - started)
    shot("06-final")
    outcome = install_outcome(log)
    if outcome is None:
        report.check("la instalación termina", False, f"sin final en {timeout:.0f} s")
        raise Stop("timeout", "Calamares no terminó")
    if not report.check("Calamares termina sin errores", outcome == "completa", failure_reason(log)):
        raise Stop("error", failure_reason(log).splitlines()[-1] if failure_reason(log) else "instalación fallida")
    ran, full = poll(agent, f"cat {SESSION_LOG} {CALAMARES_LOG} 2>/dev/null",
                     lambda out: "scripts/verify-install" in out, 90)
    (artifacts / "calamares.log").write_text(full + "\n")
    report.check("verify-install se ejecutó", ran)
    report.facts["relectura_airootfs"] = media_reread(full)
    if report.facts["relectura_airootfs"]:
        _, kernel = guest_sh(agent, "dmesg")
        (artifacts / "dmesg-relectura.txt").write_text(kernel + "\n")
        note = "la primera suma de airootfs.sfs no coincidió y la segunda sí (#427): ver dmesg-relectura.txt"
        print(f"  ! {note}", flush=True)
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print(f"::warning title=Lectura errónea del medio (#427)::{note}", flush=True)
    _, layout = guest_sh(agent, f"lsblk -f /dev/{target}; echo; sfdisk -d /dev/{target}")
    (artifacts / "particiones.txt").write_text(layout + "\n")


# ------------------------------------------------------------ fase 2

def wait_boot(agent, timeout: float) -> tuple[bool, str]:
    """Espera a que systemd termine de arrancar: (terminó bien, estado).

    `--wait` bloquea hasta el final del arranque, que en un runner sin GPU
    pasa de un minuto: el comando lleva todo el presupuesto (timeout de
    coreutils dentro del invitado) y el agente espera algo más que eso. Con
    el límite por defecto de guest_sh (60 s), la prueba abortaba en GitHub
    con un sistema que arrancaba bien (#426)."""
    _, out = guest_sh(agent, f"timeout {int(timeout)} systemctl is-system-running --wait", timeout=timeout + 30)
    state = out.strip().splitlines()[-1].strip() if out.strip() else ""
    return state in ("running", "degraded"), state


def first_boot(vm: VM, agent, report: Report, artifacts: Path, password: str, target: str,
               edition: str, version: str, live_keys: str, timeout: float) -> None:
    done = artifacts / "instalado"
    _, out = guest_sh(agent, "findmnt -no SOURCE,FSTYPE /; test -e /run/archiso && echo LIVE")
    report.check("arranca desde el disco, sin la ISO",
                 out.startswith(f"{target}") and "btrfs" in out and "LIVE" not in out, out)
    _, out = guest_sh(agent, "cat /etc/churros-edition; . /etc/os-release; echo $VERSION_ID")
    report.check("edición y versión de la ISO", out.split() == [edition, version], out)

    system_health(agent, report, timeout)

    _, out = guest_sh(agent, "getent passwd churros; id -nG " + LOGIN)
    report.check("sin el usuario churros del Live", "churros:" not in out, out)
    report.check(f"{LOGIN} está en wheel", "wheel" in out.split(), out)
    _, sudoers = guest_sh(agent, "cat /etc/sudoers /etc/sudoers.d/* 2>/dev/null")
    lines = active_nopasswd(sudoers)
    report.check("sin reglas NOPASSWD", not lines, "; ".join(lines))
    _, keys = guest_sh(agent, "cat /etc/ssh/ssh_host_*_key.pub 2>/dev/null; ls /root/.ssh/authorized_keys 2>/dev/null")
    leaked = leaked_host_keys(live_keys, keys)
    report.check("sin claves SSH del Live", not leaked and "authorized_keys" not in keys, ", ".join(leaked))
    _, config = guest_sh(agent, "cat /etc/greetd/config.toml")
    report.check("greetd con ReGreet y sin autologin", "regreet" in config and not greetd_autologin(config), config)

    regreet_login(vm, agent, report, done, password, timeout)


def system_health(agent, report: Report, timeout: float, suffix: str = "") -> None:
    ok, out = wait_boot(agent, timeout)
    _, failed = guest_sh(agent, "systemctl --failed --no-legend --plain")
    report.check("ninguna unidad fallida" + suffix, ok and not failed.strip(), failed or out)
    _, out = guest_sh(agent, "systemctl is-active NetworkManager greetd")
    report.check("NetworkManager y greetd activos" + suffix, out.split() == ["active", "active"], out)


def regreet_login(vm: VM, agent, report: Report, folder: Path, password: str, timeout: float,
                  suffix: str = "") -> None:
    """Inicio de sesión real: usuario y contraseña escritos en ReGreet."""
    ok, out = poll(agent, "id -u greeter; pgrep -x regreet", lambda o: len(o.split()) >= 2, timeout)
    if not report.check("ReGreet en pantalla" + suffix, ok, out):
        return
    greeter_uid = int(out.split()[0])
    _, state = guest_sh(agent, "cat /var/lib/regreet/state.toml 2>/dev/null")
    time.sleep(5)
    screenshot(agent, "greeter", greeter_uid, folder / "01-regreet.png")
    keyboard = Keyboard(vm)
    try:
        if not regreet_remembers(state):
            # Primera vez: ReGreet propone el único usuario y la sesión niri;
            # Intro pide la contraseña.
            keyboard.press("ret"); time.sleep(3)
        keyboard.type(password)
        keyboard.press("ret")
    finally:
        keyboard.close()
    ok, out = poll(agent, f"loginctl list-sessions --no-legend | grep -w {LOGIN}; pgrep -u {LOGIN} -x niri",
                   lambda o: LOGIN in o and len(o.splitlines()) >= 2, timeout)
    if not report.check(f"inicio de sesión de {LOGIN} con su contraseña" + suffix, ok, out):
        screenshot(agent, "greeter", greeter_uid, folder / "02-login-fallido.png")
        return
    _, uid = guest_sh(agent, f"id -u {LOGIN}")
    time.sleep(15)
    screenshot(agent, LOGIN, int(uid), folder / "02-sesion.png")
    _, failed = guest_sh(agent, as_user(LOGIN, int(uid), "systemctl --user --failed --no-legend --plain"))
    report.check(f"unidades de usuario de {LOGIN} sin fallos" + suffix, not failed.strip(), failed)


# ------------------------------------------------------------ fase 3

SERVER = """import functools, http.server, ssl, sys
root, cert, key = sys.argv[1:4]
handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=root)
httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 443), handler)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(cert, key)
httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
httpd.serve_forever()
"""


def upgrade(agent, report: Report, artifacts: Path, ota: Path, pubkey_sha: str) -> str:
    """Sirve el bundle de `ota` como download.churroslinux.org y lo instala
    con el churros-update-utils del sistema. Devuelve la versión instalada."""
    raw_manifest = (ota / "x86_64" / "updates.json").read_bytes()
    manifest = json.loads(raw_manifest)
    entry = manifest.get("editions", {}).get("niri", manifest)
    bundle = (ota / "x86_64" / entry["file"]).read_bytes()
    if hashlib.sha256(bundle).hexdigest() != entry["sha256"]:
        raise Stop("error", f"{entry['file']} no coincide con su sha256 de updates.json")
    _, installed = guest_sh(agent, "cat /etc/churros-version")
    version, restamp = offered_version(manifest["version"], installed)
    report.facts["actualizacion"] = {"de": installed, "a": version, "bundle": manifest["version"],
                                     "reetiquetado": restamp}
    print(f"   actualización: v{installed} -> v{version}"
          + (f" (bundle {manifest['version']} reetiquetado)" if restamp else ""))

    www = f"{OTA_DIR}/www/{OTA_PATH}"
    guest_sh(agent, f"rm -rf {OTA_DIR} && mkdir -p {OTA_DIR}/in {www}")
    push_file(agent, bundle, f"{OTA_DIR}/in/bundle.tar.zst")
    for name in ("updates.json.minisig",):
        push_file(agent, (ota / "x86_64" / name).read_bytes(), f"{www}/{name}")
    push_file(agent, (ota / "clave" / "e2e.key").read_bytes(), f"{OTA_DIR}/in/e2e.key")
    push_file(agent, (ota / "clave" / "e2e.pub").read_bytes(), f"{OTA_DIR}/in/e2e.pub")
    push_file(agent, SERVER.encode(), f"{OTA_DIR}/serve.py")

    if restamp:
        code, out = guest_sh(agent, f"""set -e
cd {OTA_DIR}; mkdir stage
tar --zstd -xf in/bundle.tar.zst -C stage
printf '%s\\n' {version} > stage/etc/churros-version
tar --zstd -cf in/bundle.tar.zst -C stage usr etc
rm -rf stage
sha256sum in/bundle.tar.zst""", timeout=300)
        if code != 0:
            raise Stop("error", f"no se pudo reetiquetar el bundle: {out[-300:]}")
        manifest = restamp_manifest(manifest, version, out.split()[0])
    push_file(agent, manifest_to_serve(raw_manifest, manifest, restamp), f"{www}/updates.json")
    copies = " ".join(f"{www}/{name}" for name in manifest_files(manifest))
    sign = (f"minisign -S -s {OTA_DIR}/in/e2e.key -m {www}/updates.json -x {www}/updates.json.minisig "
            f"-t 'ChurrOS e2e v{version}' >/dev/null" if restamp else "true")
    code, out = guest_sh(agent, f"""set -e
for f in {copies}; do cp {OTA_DIR}/in/bundle.tar.zst "$f"; done
{sign}
cp {OTA_DIR}/in/e2e.pub {PUBKEY}
cd {OTA_DIR}
openssl req -x509 -newkey rsa:2048 {TLS_CERT_SIGNATURE_OPTIONS} -nodes -days 2 -subj /CN={OTA_HOST} \\
    -addext subjectAltName=DNS:{OTA_HOST} -keyout tls.key -out tls.crt 2>/dev/null
echo '127.0.0.1 {OTA_HOST} {OTA_MARK}' >> /etc/hosts
python3 serve.py www tls.crt tls.key >serve.log 2>&1 </dev/null &
echo $! > serve.pid""", timeout=120)
    if code != 0:
        raise Stop("error", f"no se pudo montar el servidor de la prueba: {out[-300:]}")
    ok, out = poll(agent, f"CURL_CA_BUNDLE={TEST_CA_BUNDLE} curl -fsS https://{OTA_HOST}/{OTA_PATH}/updates.json | grep -c '\"version\"'",
                   lambda o: o.strip() == "1", 30, interval=2)
    if not report.check(f"{OTA_HOST} sirve el bundle desde el invitado", ok, out[-300:]):
        raise Stop("error", "el servidor HTTPS de la prueba no responde")

    started = time.monotonic()
    code, out, err = agent.sh(f"CURL_CA_BUNDLE={TEST_CA_BUNDLE} timeout 1200 {UPDATER} 2>&1", timeout=1260)
    report.facts["update_seconds"] = round(time.monotonic() - started)
    (artifacts / "actualizacion.txt").write_text(out + err)
    problems = update_problems(code, out + err, version)
    report.check(f"churros-update-utils de la v{installed} instala la v{version}", not problems,
                 "; ".join(problems) + "\n" + (out + err)[-800:])

    _, snaps = guest_sh(agent, "churros-snapshot list 2>&1")
    report.check("snapshot previo a la actualización", f"churros-utils-pre-{version}" in snaps, snaps[-500:])
    _, out = guest_sh(agent, f"""cd {OTA_DIR} && rm -rf check && mkdir check
tar --zstd -xf in/bundle.tar.zst -C check && cd check
find . -type f | while read -r f; do cmp -s "$f" "/${{f#./}}" || echo "DIFF ${{f#./}}"; done
echo "FILES $(find . -type f | wc -l)"
echo "VERSION $(cat /etc/churros-version)"
echo "PUBKEY $(sha256sum < {PUBKEY} | cut -d" " -f1)"
""", timeout=300)
    diffs = [line[5:] for line in out.splitlines() if line.startswith("DIFF ")]
    report.check("cada fichero del bundle quedó instalado tal cual",
                 not diffs and "FILES 0" not in out, ", ".join(diffs[:20]) or out[-300:])
    report.check(f"/etc/churros-version es {version}", f"VERSION {version}" in out, out[-200:])
    report.check("la clave pública vuelve a ser la oficial", f"PUBKEY {pubkey_sha}" in out, out[-200:])

    guest_sh(agent, f"""kill "$(cat {OTA_DIR}/serve.pid)" 2>/dev/null
sed -i '/ {OTA_MARK}$/d' /etc/hosts
rm -rf {OTA_DIR}""", timeout=60)
    _, out = guest_sh(agent, f"grep -c '{OTA_MARK}' /etc/hosts; test ! -e {OTA_DIR} && echo NO_OTA_TMP; "
                             f"test -e {OTA_DIR} && echo QUEDA; pgrep -f '[s]erve.py www' >/dev/null && echo SIRVE; true")
    report.check("la prueba no deja servidor, CA temporal ni /etc/hosts cambiados",
                 out.split() == ["0", "NO_OTA_TMP"], out)
    if problems:
        raise Stop("fallo-actualizacion", "; ".join(problems))
    return version


def after_upgrade(vm: VM, agent, report: Report, artifacts: Path, password: str, version: str,
                  timeout: float) -> None:
    suffix = " (tras actualizar)"
    _, out = guest_sh(agent, "cat /etc/churros-version")
    report.check(f"arranca con la v{version}", out.strip() == version, out)
    system_health(agent, report, timeout, suffix)
    regreet_login(vm, agent, report, artifacts / "actualizado", password, timeout, suffix)


# ------------------------------------------------------------------- main

def dump_journal(agent, path: Path) -> None:
    try:
        _, journal = guest_sh(agent, "journalctl -b --no-pager -o short-monotonic", timeout=120)
        path.write_text(journal + "\n")
    except Exception:  # noqa: BLE001 - diagnóstico: no tapa el error original
        pass


def wait_poweroff(vm: VM, timeout: float) -> bool:
    try:
        vm.proc.wait(timeout=timeout)
        return True
    except subprocess.TimeoutExpired:
        return False


def power_off(vm: VM, agent, report: Report, label: str) -> None:
    try:
        guest_sh(agent, "systemctl poweroff --no-block", timeout=20)
    except VMError:
        pass  # el agente puede morir antes de contestar: lo que cuenta es que QEMU salga
    agent.close()
    if not report.check(label, wait_poweroff(vm, 180)):
        raise Stop("timeout", f"{label}: no")
    vm.stop()


def boot_disk(disk: Path, artifacts: Path, report: Report, label: str, timeout: float):
    """Arranca solo el disco de la prueba (sin ISO): (vm, agente)."""
    vm = VM(disk=disk, disk_serial=TARGET_SERIAL, artifacts=artifacts)
    vm.start()
    try:
        agent = vm.wait_for_agent(timeout)
    except VMError as exc:
        report.check(label, False, str(exc))
        vm.stop()
        raise Stop("fallo-arranque", f"{label}: no") from exc
    report.check(label, True)
    return vm, agent


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("iso", type=Path)
    parser.add_argument("--artifacts", type=Path, default=None)
    parser.add_argument("--timeout", type=float, default=None, help="segundos para cada espera larga")
    parser.add_argument("--keep-disk", action="store_true", help="no borrar el QCOW2 instalado al terminar")
    parser.add_argument("--upgrade", type=Path, default=None, metavar="DIR",
                        help="después del primer arranque, actualizar con el bundle de DIR/x86_64 "
                             "(firmado con DIR/clave/e2e.key) y arrancar otra vez")
    args = parser.parse_args()
    ota = args.upgrade.resolve() if args.upgrade else None
    if ota:
        missing = [str(path) for path in (ota / "x86_64" / "updates.json", ota / "x86_64" / "updates.json.minisig",
                                          ota / "clave" / "e2e.key", ota / "clave" / "e2e.pub")
                   if not path.is_file()]
        if missing:
            parser.error(f"--upgrade: falta {', '.join(missing)} (lo deja ./churros test --upgrade)")
    pubkey_sha = hashlib.sha256((testlib.AIROOTFS / PUBKEY.lstrip("/")).read_bytes()).hexdigest()

    iso = args.iso.resolve()
    artifacts = (args.artifacts or testlib.ROOT / "out" / f"install-{iso.stem}").resolve()
    for sub in ("live", "instalado") + (("actualizado",) if ota else ()):
        (artifacts / sub).mkdir(parents=True, exist_ok=True)
    disk = artifacts / "target.qcow2"
    disk.unlink(missing_ok=True)
    subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", str(disk), str(DISK_SIZE)], check=True)
    report = Report()
    password = new_password()
    result, stage = "completa", "live"
    started = time.monotonic()
    vm = VM(iso=iso, disk=disk, disk_serial=TARGET_SERIAL, artifacts=artifacts / "live")
    timeout = args.timeout or (420 if vm.accel == "kvm" else 2400)
    print(f"== Instalación de {iso.name} ({vm.accel.upper()}, espera {timeout:.0f} s)")
    print(f"   artefactos: {artifacts}")
    agent = None
    try:
        vm.start()
        agent = vm.wait_for_agent(timeout)
        _, edition = guest_sh(agent, "cat /etc/churros-edition")
        _, version = guest_sh(agent, ". /etc/os-release; echo $VERSION_ID")
        report.facts.update(edition=edition, version=version, accel=vm.accel)
        if edition != "niri" or vm.arch != "x86_64":
            raise Stop("error", f"solo está probada la edición niri x86_64 (esta ISO: {edition}/{vm.arch})")
        install(vm, agent, report, artifacts, password, timeout=max(timeout, 1800))
        dump_journal(agent, artifacts / "live" / "journal.txt")
        power_off(vm, agent, report, "el Live se apaga")
        agent = None

        stage = "instalado"
        vm, agent = boot_disk(disk, artifacts / "instalado", report, "el disco instalado arranca", timeout)
        _, target = guest_sh(agent, f"readlink -f /dev/disk/by-id/virtio-{TARGET_SERIAL}")
        first_boot(vm, agent, report, artifacts, password, target, edition, version,
                   report.facts.pop("live_host_keys", ""), timeout)
        dump_journal(agent, artifacts / "instalado" / "journal.txt")

        if ota:
            stage = "actualizacion"
            new_version = upgrade(agent, report, artifacts, ota, pubkey_sha)
            dump_journal(agent, artifacts / "instalado" / "journal.txt")
            power_off(vm, agent, report, "el sistema instalado se apaga tras actualizar")
            agent = None
            stage = "actualizado"
            vm, agent = boot_disk(disk, artifacts / "actualizado", report,
                                  "el disco arranca después de actualizar", timeout)
            after_upgrade(vm, agent, report, artifacts, password, new_version, timeout)
            dump_journal(agent, artifacts / "actualizado" / "journal.txt")
        if any(not c["ok"] for c in report.checks):
            result = "fallo-validacion"
    except Stop as stop:
        result = stop.result
        report.facts["detalle"] = str(stop)
        print(f"  ✗ {stop}")
        if agent is not None:
            dump_journal(agent, artifacts / ("instalado" if stage == "actualizacion" else stage) / "journal.txt")
            if stage == "live":
                try:
                    _, full = guest_sh(agent, f"cat {SESSION_LOG} {CALAMARES_LOG} 2>/dev/null", timeout=60)
                    (artifacts / "calamares.log").write_text(full + "\n")
                except Exception:  # noqa: BLE001
                    pass
    except Exception as exc:  # noqa: BLE001 - todo error acaba en report.json
        result = "error"
        report.facts["traceback"] = traceback.format_exc()
        report.check("el arnés terminó", False, f"{type(exc).__name__}: {exc}")
        if agent is not None:
            dump_journal(agent, artifacts / ("instalado" if stage == "actualizacion" else stage) / "journal.txt")
    finally:
        report.facts["seconds"] = round(time.monotonic() - started)
        vm.stop()
        if not args.keep_disk:
            disk.unlink(missing_ok=True)

    report.facts.pop("live_host_keys", None)
    (artifacts / "report.json").write_text(json.dumps(
        {"iso": iso.name, "resultado": result, "fase": stage, "checks": report.checks, "facts": report.facts},
        indent=2, ensure_ascii=False) + "\n")
    failed = [c for c in report.checks if not c["ok"]]
    print(f"\n{'OK' if result == 'completa' else 'FALLO'} ({result}, fase {stage}): "
          f"{len(report.checks) - len(failed)}/{len(report.checks)} comprobaciones en {report.facts['seconds']} s")
    return 0 if result == "completa" else 1


if __name__ == "__main__":
    sys.exit(main())
