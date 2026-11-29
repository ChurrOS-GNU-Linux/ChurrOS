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

Nada se simula: no hay chroot manual ni edición del sistema instalado. La
contraseña es aleatoria en cada ejecución y no se guarda.

Artefactos (también si falla): live/ e instalado/ (serie, línea de QEMU,
journal.txt, capturas), calamares.log, particiones.txt y report.json. El
campo "resultado" distingue completa, bloqueo-ui, error, timeout,
fallo-arranque y fallo-validacion.

Uso:
  python3 tests/vm/install_e2e.py out/ChurrOS-....iso [--artifacts DIR]
      [--timeout SEG] [--keep-disk]
Con KVM tarda unos 10 minutos. Por ahora solo la edición niri x86_64 por UEFI.
"""
from __future__ import annotations

import argparse
import base64
import json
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


def new_password() -> str:
    """Aleatoria en cada ejecución: letras y cifras (minclass=2 de users.conf)."""
    return "e2e" + secrets.token_hex(5) + "7"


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

    ok, out = wait_boot(agent, timeout)
    _, failed = guest_sh(agent, "systemctl --failed --no-legend --plain")
    report.check("ninguna unidad fallida", ok and not failed.strip(), failed or out)
    _, out = guest_sh(agent, "systemctl is-active NetworkManager greetd")
    report.check("NetworkManager y greetd activos", out.split() == ["active", "active"], out)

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

    ok, out = poll(agent, "id -u greeter; pgrep -x regreet", lambda o: len(o.split()) >= 2, timeout)
    if not report.check("ReGreet en pantalla", ok, out):
        return
    greeter_uid = int(out.split()[0])
    time.sleep(5)
    screenshot(agent, "greeter", greeter_uid, done / "01-regreet.png")
    keyboard = Keyboard(vm)
    try:
        # ReGreet propone el único usuario y la sesión niri: Intro pide la contraseña.
        keyboard.press("ret"); time.sleep(3)
        keyboard.type(password)
        keyboard.press("ret")
    finally:
        keyboard.close()
    ok, out = poll(agent, f"loginctl list-sessions --no-legend | grep -w {LOGIN}; pgrep -u {LOGIN} -x niri",
                   lambda o: LOGIN in o and len(o.splitlines()) >= 2, timeout)
    if not report.check(f"inicio de sesión de {LOGIN} con su contraseña", ok, out):
        screenshot(agent, "greeter", greeter_uid, done / "02-login-fallido.png")
        return
    _, uid = guest_sh(agent, f"id -u {LOGIN}")
    time.sleep(15)
    screenshot(agent, LOGIN, int(uid), done / "02-sesion.png")
    _, failed = guest_sh(agent, as_user(LOGIN, int(uid), "systemctl --user --failed --no-legend --plain"))
    report.check(f"unidades de usuario de {LOGIN} sin fallos", not failed.strip(), failed)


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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("iso", type=Path)
    parser.add_argument("--artifacts", type=Path, default=None)
    parser.add_argument("--timeout", type=float, default=None, help="segundos para cada espera larga")
    parser.add_argument("--keep-disk", action="store_true", help="no borrar el QCOW2 instalado al terminar")
    args = parser.parse_args()

    iso = args.iso.resolve()
    artifacts = (args.artifacts or testlib.ROOT / "out" / f"install-{iso.stem}").resolve()
    for sub in ("live", "instalado"):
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
        try:
            guest_sh(agent, "systemctl poweroff --no-block", timeout=20)
        except VMError:
            pass  # el agente puede morir antes de contestar: lo que cuenta es que QEMU salga
        agent.close()
        agent = None
        if not report.check("el Live se apaga", wait_poweroff(vm, 180)):
            raise Stop("timeout", "el Live no se apagó")
        vm.stop()

        stage = "instalado"
        vm = VM(disk=disk, disk_serial=TARGET_SERIAL, artifacts=artifacts / "instalado")
        vm.start()
        try:
            agent = vm.wait_for_agent(timeout)
        except VMError as exc:
            report.check("el disco instalado arranca", False, str(exc))
            raise Stop("fallo-arranque", "el sistema instalado no arrancó") from exc
        report.check("el disco instalado arranca", True)
        _, target = guest_sh(agent, f"readlink -f /dev/disk/by-id/virtio-{TARGET_SERIAL}")
        first_boot(vm, agent, report, artifacts, password, target, edition, version,
                   report.facts.pop("live_host_keys", ""), timeout)
        dump_journal(agent, artifacts / "instalado" / "journal.txt")
        if any(not c["ok"] for c in report.checks):
            result = "fallo-validacion"
    except Stop as stop:
        result = stop.result
        report.facts["detalle"] = str(stop)
        print(f"  ✗ {stop}")
        if agent is not None:
            dump_journal(agent, artifacts / stage / "journal.txt")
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
            dump_journal(agent, artifacts / stage / "journal.txt")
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
