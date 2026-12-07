#!/usr/bin/env python3
"""Prueba de arranque de la ISO en QEMU: ¿llega la sesión Live al escritorio?

Arranca la ISO sin pantalla por el camino real (UEFI -> GRUB -> entrada por
defecto, o BIOS -> syslinux con --firmware bios), espera a qemu-guest-agent
y comprueba desde dentro lo que una persona vería al arrancar:

- systemd termina el arranque y no hay unidades fallidas;
- greetd, NetworkManager y pacman-init funcionan;
- greetd abre la sesión del usuario churros (autologin) y está activa;
- el gestor de usuario de churros no tiene unidades fallidas ni mal
  escritas y los temporizadores del skel (churros-update.timer) están
  activos;
- los procesos del escritorio siguen vivos (niri + noctalia + bienvenida,
  o xfce4-session + xfwm4 + panel...) y, en niri, la ventana de la
  bienvenida existe (niri msg windows) y Ajustes y el centro de control
  abren su ventana (niri msg action spawn);
- no hay core dumps, ni 'Permission denied' al ejecutar scripts de
  ChurrOS, ni errores de configuración de niri, ni opciones desconocidas
  en los lanzadores;
- la pantalla no está negra ni en una consola de texto.

Deja en el directorio de artefactos serial.log, journal.txt, screen.png,
report.json y la línea de QEMU. Los fallos ya conocidos de una edición se
apuntan en tests/known_issues.toml con la categoría boot-<edición>-<arquitectura>.

Uso:
  python3 tests/vm/boot_smoke.py out/ChurrOS-....iso [--firmware uefi|bios]
      [--timeout SEG] [--artifacts DIR] [--edition niri]
Con KVM tarda 2-4 minutos; sin KVM (TCG, con virgl) unos 8-10.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
import time
import traceback
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests import testlib  # noqa: E402
from tests.vm.qemu import VM, VMError  # noqa: E402

# Lo que tiene que estar vivo en la sesión de cada escritorio (pgrep -x,
# nombre de proceso de 15 caracteres como mucho).
DESKTOPS = {
    "niri": {
        "processes": ["niri", "noctalia", "churros-welcome"],
        "windows": ["org.churros.welcome"],
    },
    "xfce": {
        "processes": ["xfce4-session", "xfwm4", "xfce4-panel", "churros-welcome"],
        "windows": [],
    },
    "labwc": {
        "processes": ["labwc"],
        "windows": [],
    },
}

# Apps que la sesión no abre sola (Ajustes: Mod+P en niri; el centro de
# control: Super+A/Super+C en XFCE): binario y app_id de su ventana.
NIRI_APPS = [("churros-settings", "org.churros.preferences"),
             ("churros-control-center", "org.churros.controlcenter")]

# Temporizadores de usuario que el skel habilita (useradd copia el enlace).
SKEL_USER_UNITS = testlib.AIROOTFS / "etc/skel/.config/systemd/user"

# Unidades que la ISO Live tiene que tener activas.
ACTIVE_UNITS = ["greetd.service", "NetworkManager.service", "qemu-guest-agent.service"]
# Unidades oneshot que tienen que haber terminado bien.
SUCCEEDED_UNITS = ["pacman-init.service"]

# Mensajes de la consola serie que significan que el arranque ya ha muerto.
FATAL_SERIAL = (
    "Kernel panic",
    "You are now being dropped into an emergency shell",
    "Entering emergency mode",
    "ERROR: '/dev/disk/by-uuid/",
    "Failed to mount live image",
)


class Report:
    def __init__(self):
        self.checks: list[dict] = []
        self.findings: dict[str, str] = {}
        self.facts: dict = {}

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"name": name, "ok": ok, "detail": detail})
        mark = "✓" if ok else "✗"
        print(f"  {mark} {name}" + (f": {detail}" if detail and not ok else ""), flush=True)
        return ok

    def finding(self, key: str, message: str) -> None:
        self.findings[key] = message


def guest_sh(agent, script: str, timeout: float = 60) -> tuple[int, str]:
    code, out, err = agent.sh(script, timeout=timeout)
    return code, (out + err).strip()


def poll(agent, script: str, accept, timeout: float, interval: float = 5):
    """Repite script hasta que accept(salida) sea cierto o se acabe el tiempo."""
    deadline = time.monotonic() + timeout
    output = ""
    while True:
        _, output = guest_sh(agent, script)
        if accept(output):
            return True, output
        if time.monotonic() > deadline:
            return False, output
        time.sleep(interval)


# ---------------------------------------------------------------- pantalla

def read_ppm(path: Path) -> tuple[int, int, bytes]:
    data = path.read_bytes()
    # Cabecera P6: "P6\n<ancho> <alto>\n<max>\n" seguida de RGB.
    tokens, index = [], 0
    while len(tokens) < 4:
        while data[index:index + 1].isspace():
            index += 1
        if data[index:index + 1] == b"#":
            index = data.index(b"\n", index) + 1
            continue
        start = index
        while not data[index:index + 1].isspace():
            index += 1
        tokens.append(data[start:index])
    width, height = int(tokens[1]), int(tokens[2])
    return width, height, data[index + 1:index + 1 + width * height * 3]


def write_png(path: Path, width: int, height: int, rgb: bytes) -> None:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    stride = width * 3
    raw = b"".join(b"\x00" + rgb[row * stride:(row + 1) * stride] for row in range(height))
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")
    path.write_bytes(png)


def screen_stats(rgb: bytes) -> tuple[float, int]:
    """(fracción de píxeles no oscuros, colores distintos) sobre una muestra."""
    pixels = len(rgb) // 3
    step = max(1, pixels // 20000)
    bright, colours, total = 0, set(), 0
    for index in range(0, pixels, step):
        r, g, b = rgb[index * 3:index * 3 + 3]
        total += 1
        if r + g + b > 60:
            bright += 1
        colours.add((r >> 3, g >> 3, b >> 3))
    return bright / max(total, 1), len(colours)


def capture(vm: VM, artifacts: Path, name: str) -> tuple[float, int] | None:
    shot = vm.screenshot(artifacts / name)
    if shot is None or shot.suffix != ".ppm":
        return None
    width, height, rgb = read_ppm(shot)
    write_png(shot.with_suffix(".png"), width, height, rgb)
    shot.unlink()
    return screen_stats(rgb)


# ------------------------------------------------------------- comprobaciones

def zram_is_active(swaps: str) -> bool:
    """True if /proc/swaps reports /dev/zram0 as an active swap device."""
    return any(line.split()[:1] == ["/dev/zram0"] for line in swaps.splitlines()[1:])


def check_zram(agent, report: Report) -> None:
    """The Live session must activate the zram swap configured in its profile."""
    _, swaps = guest_sh(agent, "cat /proc/swaps")
    active = zram_is_active(swaps)
    _, zram = guest_sh(agent, "cat /sys/block/zram0/mm_stat 2>/dev/null || true")
    report.facts["zram"] = {"active": active, "proc_swaps": swaps, "mm_stat": zram}
    report.check("zram0 swap active", active, swaps or "no active swap")


def parse_memory_profile(meminfo_text: str, swaps_text: str, zram_stat: str, process_text: str,
                         qemu_memory_mib: int, edition: str | None) -> dict:
    """Normalize procfs and ps readings to bytes for report.json."""
    meminfo = {}
    for line in meminfo_text.splitlines():
        match = re.match(r"([^:]+):\s+(\d+)(?:\s+(kB))?", line)
        if match:
            meminfo[match.group(1)] = int(match.group(2)) * (1024 if match.group(3) else 1)
    swaps = []
    for line in swaps_text.splitlines()[1:]:
        fields = line.split()
        if len(fields) >= 5:
            swaps.append({"name": fields[0], "type": fields[1], "size_bytes": int(fields[2]) * 1024,
                          "used_bytes": int(fields[3]) * 1024, "priority": int(fields[4])})
    processes = []
    for line in process_text.splitlines()[1:]:
        fields = line.split(None, 2)
        if len(fields) == 3 and fields[0].isdigit() and fields[2].isdigit():
            processes.append({"pid": int(fields[0]), "name": fields[1], "rss_bytes": int(fields[2]) * 1024})
    return {"qemu_memory_mib": qemu_memory_mib, "edition": edition, "meminfo_bytes": meminfo,
            "swap": swaps, "zram_mm_stat": zram_stat, "top_rss_processes": processes}


# PSS (Proportional Set Size) reparte cada página compartida entre los
# procesos que la usan: a diferencia de RSS, la suma se acerca a la memoria
# física real y dice cuánto se libera al cerrar un proceso. Una línea por
# proceso: pid, PSS en kB, comm y línea de comandos (recortada).
PSS_SCRIPT = r"""
for d in /proc/[0-9]*; do
  pss=$(awk '/^Pss:/{print $2; exit}' "$d/smaps_rollup" 2>/dev/null)
  [ -n "$pss" ] || continue
  printf '%s\t%s\t%s\t%s\n' "${d#/proc/}" "$pss" "$(cat "$d/comm" 2>/dev/null)" \
    "$(tr '\0' ' ' < "$d/cmdline" 2>/dev/null | cut -c1-200)"
done | sort -t "$(printf '\t')" -k2,2nr | head -40
"""

# Procesos conectados al servidor X (Xwayland en niri): en una sesión
# Wayland en reposo debería estar vacío, porque niri arranca Xwayland
# (xwayland-satellite) solo cuando un cliente X lo pide. ss solo pone la ruta
# del socket en el extremo del servidor; el cliente se encuentra por el
# inodo de su par (parse_x11_clients).
X11_CLIENTS_SCRIPT = "ss -xpaH 2>/dev/null"

# Ventanas de ChurrOS que la sesión abre sola o que abre la prueba: la
# muestra "en reposo" se toma con todas cerradas.
CHURROS_GUI = ("churros-welcome", "churros-settings", "churros-control-center", "churros-tour")


def parse_x11_clients(ss_text: str) -> list[str]:
    """`ss -xpaH` -> nombres de los procesos conectados a un socket X11-unix.

    Cada línea: Netid State Recv-Q Send-Q Local Port Peer PeerPort [Process].
    El extremo del servidor lleva la ruta (/tmp/.X11-unix/X0 o @/tmp/...) y
    el inodo del cliente como PeerPort; el cliente es la línea cuyo Port es
    ese inodo.
    """
    rows = []
    for line in ss_text.splitlines():
        fields = line.split()
        if len(fields) >= 8 and fields[0] in ("u_str", "u_seq") and fields[5].isdigit():
            rows.append((fields[4], fields[5], fields[7], " ".join(fields[8:])))
    peers = {peer for local, _, peer, _ in rows if "X11-unix" in local and peer.isdigit() and peer != "0"}
    names = set()
    for local, inode, _, process in rows:
        if inode in peers and "X11-unix" not in local:
            names.update(re.findall(r'\("([^"]+)"', process))
    return sorted(names)


def parse_pss(text: str) -> list[dict]:
    """Salida de PSS_SCRIPT -> [{pid, name, pss_bytes, cmdline}] (de mayor a menor)."""
    processes = []
    for line in text.splitlines():
        fields = line.split("\t", 3)
        if len(fields) >= 3 and fields[0].isdigit() and fields[1].isdigit():
            processes.append({"pid": int(fields[0]), "name": fields[2], "pss_bytes": int(fields[1]) * 1024,
                              "cmdline": fields[3].strip() if len(fields) == 4 else ""})
    return sorted(processes, key=lambda item: item["pss_bytes"], reverse=True)


def memory_sample(agent, qemu_memory_mib: int, edition: str | None) -> dict:
    """Una foto de la memoria: meminfo, swap/zram, RSS, PSS y clientes X."""
    _, meminfo_text = guest_sh(agent, "cat /proc/meminfo")
    _, swaps_text = guest_sh(agent, "cat /proc/swaps")
    _, zram_stat = guest_sh(agent, "cat /sys/block/zram0/mm_stat 2>/dev/null || true")
    _, process_text = guest_sh(agent, "ps -eo pid,comm,rss --sort=-rss | head -21")
    profile = parse_memory_profile(meminfo_text, swaps_text, zram_stat, process_text, qemu_memory_mib, edition)
    _, pss_text = guest_sh(agent, PSS_SCRIPT, timeout=120)
    profile["top_pss_processes"] = parse_pss(pss_text)
    _, x11 = guest_sh(agent, X11_CLIENTS_SCRIPT)
    profile["x11_clients"] = parse_x11_clients(x11)
    return profile


def collect_memory_profile(agent, report: Report, qemu_memory_mib: int) -> None:
    """Capture RAM, swap/zram and largest RSS/PSS processes after login."""
    profile = memory_sample(agent, qemu_memory_mib, report.facts.get("edition"))
    report.facts["memory_profile"] = profile
    report.check("memory profile collected", bool(profile["meminfo_bytes"]), "could not read /proc/meminfo")


def collect_idle_memory_profile(agent, report: Report, qemu_memory_mib: int, settle: float = 20) -> None:
    """Segunda foto con las ventanas de ChurrOS cerradas: el escritorio en reposo.

    La primera se toma con la bienvenida abierta (y en niri, la prueba abre
    después Ajustes y el centro de control). Esta mide lo que el escritorio
    mantiene por sí mismo, que es lo que cuenta en un equipo de 2 GiB.
    """
    # pkill admite un solo patrón y -x compara con comm, recortado a 15
    # caracteres (churros-control-center es "churros-control"): se compara la
    # línea de comandos con una expresión que las reúne a todas.
    pattern = "^(/usr/bin/)?(" + "|".join(CHURROS_GUI) + ")( |$)"
    guest_sh(agent, f"pkill -f '{pattern}' || true")
    time.sleep(settle)
    report.facts["memory_profile_idle"] = memory_sample(agent, qemu_memory_mib, report.facts.get("edition"))


def check_system(agent, report: Report, timeout: float) -> None:
    code, state = guest_sh(agent, f"timeout {int(timeout)} systemctl is-system-running --wait", timeout=timeout + 30)
    report.facts["system_state"] = state
    report.check("systemd terminó el arranque", state in ("running", "degraded"), state)
    check_zram(agent, report)

    _, failed = guest_sh(agent, "systemctl list-units --state=failed --plain --no-legend --no-pager | awk '{print $1}'")
    failed_units = [unit for unit in failed.split() if unit]
    report.facts["failed_units"] = failed_units
    for unit in failed_units:
        _, status = guest_sh(agent, f"systemctl status --no-pager -l -n 20 {unit}")
        report.finding(f"failed-unit:{unit}", f"unidad fallida {unit}:\n{status}")
    report.check("sin unidades fallidas", not failed_units, ", ".join(failed_units))

    for unit in ACTIVE_UNITS:
        _, state = guest_sh(agent, f"systemctl is-active {unit}")
        report.check(f"{unit} activo", state == "active", state)
    for unit in SUCCEEDED_UNITS:
        _, result = guest_sh(agent, f"systemctl show -p Result --value {unit}")
        report.check(f"{unit} terminó bien", result == "success", result)


def check_session(agent, report: Report, desktop: str, timeout: float) -> str | None:
    expected = DESKTOPS[desktop]
    script = (
        "for s in $(loginctl list-sessions --no-legend | awk '{print $1}'); do "
        "loginctl show-session \"$s\" -p Name -p Type -p Class -p Active -p State --value | paste -sd' '; done"
    )
    # logind guarda el Type que hay en el entorno PAM al abrir la sesión, y
    # greetd no exporta XDG_SESSION_TYPE: sus sesiones salen como 'tty'
    # aunque lancen niri o XFCE. Lo gráfico se comprueba después por los
    # procesos, el IPC del compositor y la pantalla.
    ok, sessions = poll(
        agent, script,
        lambda out: any(line.split()[:1] == ["churros"] and line.split()[2:5] == ["user", "yes", "active"]
                        for line in out.splitlines() if len(line.split()) >= 5),
        timeout,
    )
    report.facts["sessions"] = sessions.splitlines()
    report.check("sesión activa de churros (autologin de greetd)", ok, sessions or "sin sesiones")

    uid_code, uid = guest_sh(agent, "id -u churros")
    uid = uid if uid_code == 0 else "1000"
    missing = []
    for process in expected["processes"]:
        alive, _ = poll(agent, f"pgrep -u churros -x {process} >/dev/null && echo yes",
                        lambda out: out == "yes", timeout=120 if not missing else 10)
        if not alive:
            missing.append(process)
            report.finding(f"process:{process}", f"el proceso {process} no está vivo en la sesión de churros")
    report.check("procesos del escritorio vivos", not missing, ", ".join(missing))
    return uid


def screensaver_is_active(output: str) -> bool:
    """Recognize the active state without mistaking 'inactive' for active."""
    normalized = output.lower()
    return bool(re.search(r"\bactive\b", normalized)) and not bool(re.search(r"\binactive\b", normalized))


def xfce_session_command(agent, uid: str, action: str, timeout: float = 30) -> tuple[int, str]:
    """Run the installed XFCE locker command with the live session's X/DBus env."""
    if not uid.isdigit() or action not in {"--query", "--deactivate", "xflock4"}:
        return 2, "invalid test arguments"
    script = f"""python3 - {uid} {action} <<'PY'
import os, pwd, subprocess, sys
uid, action = sys.argv[1], sys.argv[2]
pids = subprocess.run(["pgrep", "-u", uid, "-x", "xfce4-session"], capture_output=True, text=True).stdout.split()
if not pids:
    print("xfce4-session not found")
    raise SystemExit(2)
allowed = {{"DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE"}}
env = {{}}
with open(f"/proc/{{pids[0]}}/environ", "rb") as stream:
    for entry in stream.read().split(b"\\0"):
        if b"=" not in entry:
            continue
        key, value = entry.split(b"=", 1)
        key = key.decode("utf-8", "replace")
        if key in allowed:
            env[key] = value.decode("utf-8", "replace")
home = pwd.getpwnam("churros").pw_dir
env.update({{"HOME": home, "USER": "churros", "LOGNAME": "churros",
             "XDG_RUNTIME_DIR": f"/run/user/{{uid}}",
             "DBUS_SESSION_BUS_ADDRESS": f"unix:path=/run/user/{{uid}}/bus"}})
if not env.get("DISPLAY"):
    print("XFCE session has no DISPLAY")
    raise SystemExit(2)
if not env.get("XAUTHORITY") and os.path.exists(os.path.join(home, ".Xauthority")):
    env["XAUTHORITY"] = os.path.join(home, ".Xauthority")
command = ["xflock4"] if action == "xflock4" else ["xfce4-screensaver-command", action]
result = subprocess.run(["runuser", "-u", "churros", "--", "env",
                         *[f"{{key}}={{value}}" for key, value in env.items()], *command],
                        capture_output=True, text=True, timeout=20)
print((result.stdout + result.stderr).strip())
raise SystemExit(result.returncode)
PY"""
    code, output = guest_sh(agent, script, timeout=timeout)
    return code, output


def check_xfce_locker(agent, report: Report, uid: str) -> None:
    """Exercise Super+L's xflock4 path and confirm the session enters locked state."""
    deactivated, deactivate_output = xfce_session_command(agent, uid, "--deactivate")
    if deactivated != 0:
        report.check("XFCE screensaver responde antes de bloquear", False,
                     deactivate_output or f"exit {deactivated}")
        return
    query_code, query = xfce_session_command(agent, uid, "--query")
    if query_code != 0:
        report.check("XFCE screensaver responde a --query", False, query or f"exit {query_code}")
        return
    inactive = not screensaver_is_active(query)
    if not report.check("XFCE screensaver queda desbloqueado antes de la prueba", inactive, query):
        return

    lock_code, lock_output = xfce_session_command(agent, uid, "xflock4")
    deadline = time.monotonic() + 15
    active_output = ""
    active = False
    while time.monotonic() < deadline:
        query_code, active_output = xfce_session_command(agent, uid, "--query")
        active = query_code == 0 and screensaver_is_active(active_output)
        if active:
            break
        time.sleep(1)
    report.facts["xfce_locker"] = {
        "command": "xflock4 (Super+L)",
        "lock_command_exit": lock_code,
        "lock_command_output": lock_output,
        "query_after_lock": active_output,
        "locked": active,
    }
    report.check("xflock4 (atajo Super+L) bloquea la sesión XFCE", active,
                 active_output or lock_output or f"xflock4 exit {lock_code}")


def user_units_problems(listing: str) -> dict[str, str]:
    """Unidades de `systemctl --user list-units --all` fallidas o que systemd no pudo cargar."""
    problems = {}
    for line in listing.splitlines():
        fields = line.split(None, 4)
        if len(fields) < 4:
            continue
        unit, load, active = fields[:3]
        if load in ("error", "bad-setting") or active == "failed":
            problems[unit] = f"{load}/{active}"
    return problems


def check_user_units(agent, report: Report, uid: str, timeout: float) -> None:
    """El gestor de usuario de churros: lo que check_system no ve."""
    user = (f"runuser -u churros -- env XDG_RUNTIME_DIR=/run/user/{uid} "
            f"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{uid}/bus systemctl --user --no-pager")
    ok, listing = poll(agent, f"{user} list-units --all --plain --no-legend",
                       lambda out: ".target" in out, timeout=min(timeout, 120))
    if not ok:
        report.check("gestor de usuario de churros responde", False, listing[:300])
        return
    problems = user_units_problems(listing)
    for unit, state in problems.items():
        _, status = guest_sh(agent, f"{user} status -l -n 20 {unit}")
        report.finding(f"user-unit:{unit}", f"unidad de usuario {unit} {state}:\n{status}")
    wanted = sorted(p.name for p in SKEL_USER_UNITS.glob("*.wants/*"))
    for unit in wanted:
        _, state = guest_sh(agent, f"{user} is-active {unit}")
        if state != "active":
            report.finding(f"user-unit:{unit}", f"{unit} (habilitada en el skel) está {state}")
            problems.setdefault(unit, state)
    report.check("unidades de usuario de churros cargadas y activas (" + ", ".join(wanted) + ")", not problems,
                 ", ".join(f"{u} {s}" for u, s in problems.items()))


def check_niri(agent, report: Report, uid: str, timeout: float) -> None:
    env = f"XDG_RUNTIME_DIR=/run/user/{uid}"
    sock = f"$(ls /run/user/{uid}/niri.*.sock 2>/dev/null | head -n1)"
    cmd = f"runuser -u churros -- env {env} NIRI_SOCKET={sock} niri msg -j"
    code, outputs = guest_sh(agent, f"{cmd} outputs")
    try:
        output_count = len(json.loads(outputs)) if code == 0 else 0
    except json.JSONDecodeError:
        output_count = 0
    detail = outputs[:300]
    if output_count == 0:
        # niri 26.04 rechaza los renderizadores EGL por software ("software EGL
        # renderers are skipped"): sin virgl no abre ninguna salida.
        detail += " (niri sin salidas: ¿la VM tiene 3D? mira /dev/vcs7 en la VM o usa --gpu virgl)"
    report.check("niri responde por IPC y tiene una salida", output_count > 0, detail)

    def has_windows(out: str) -> bool:
        try:
            ids = {window.get("app_id") for window in json.loads(out)}
        except (json.JSONDecodeError, AttributeError, TypeError):
            return False
        return all(app in ids for app in DESKTOPS["niri"]["windows"])

    ok, windows = poll(agent, f"{cmd} windows", has_windows, timeout)
    try:
        report.facts["windows"] = [w.get("app_id") for w in json.loads(windows)]
    except (json.JSONDecodeError, AttributeError, TypeError):
        report.facts["windows"] = windows[:500]
    report.check("ventanas esperadas abiertas (" + ", ".join(DESKTOPS["niri"]["windows"]) + ")", ok,
                 str(report.facts["windows"]))
    for app in DESKTOPS["niri"]["windows"]:
        if not ok:
            report.finding(f"window:{app}", f"no hay ventana {app} en niri")

    # Ajustes y el centro de control no arrancan solos: se abren como lo haría
    # un atajo (spawn de niri) y se espera a su ventana. Un panic al construir
    # la ventana (panic = "abort" en release) solo se ve así.
    missing = []
    for binary, app_id in NIRI_APPS:
        guest_sh(agent, f"{cmd} action spawn -- {binary}")
        opened, windows = poll(agent, f"{cmd} windows",
                               lambda out, app_id=app_id: f'"{app_id}"' in out, timeout=min(timeout, 120))
        if not opened:
            missing.append(binary)
            report.finding(f"app:{binary}", f"{binary} no abre su ventana {app_id} en niri")
    report.check("Ajustes y centro de control abren su ventana", not missing, ", ".join(missing))


# Errores del diario que nunca deberían salir en la Live. Cada patrón
# captura lo que identifica el fallo (ruta, opción, unidad, mensaje): un id
# de tests/known_issues.toml tapa ese fallo y no cualquier otro del mismo tipo.
JOURNAL_PATTERNS = [
    (re.compile(r"(/usr/(?:local/)?bin/\S+|/usr/share/churros/\S+).*Permission denied"
                r"|Permission denied.*(/usr/(?:local/)?bin/\S+|/usr/share/churros/\S+)"), "permission"),
    (re.compile(r"niri.*?(?:error loading config|failed to parse config|error parsing)[:\s]*(.*)", re.I), "niri-config"),
    (re.compile(r"Unknown option (\S+)"), "unknown-option"),
    (re.compile(r"(?:Failed to execute|Failed at step EXEC spawning) (\S+?):"), "exec"),
    # systemd ignora la línea o la unidad entera (OnCalendar= mal escrito...).
    (re.compile(r"(?:\S*/)?([\w@.-]+\.(?:service|timer|socket|path|target))(?::\d+)?: .*(?:Failed to parse"
                r"|bad unit file setting|lacks value setting)"), "unit-setting"),
]
TIMESTAMP = re.compile(r"^\[\s*\d+\.\d+\]\s*|\[\d+\]|\b\d+\b")


def journal_findings(journal: str) -> dict[str, str]:
    """{journal:<tipo>:<detalle>: línea} de los errores conocidos del diario."""
    findings = {}
    for line in journal.splitlines():
        for pattern, kind in JOURNAL_PATTERNS:
            match = pattern.search(line)
            if not match:
                continue
            detail = next((g for g in match.groups() if g), "").strip()
            if kind == "niri-config":
                detail = TIMESTAMP.sub("N", detail)[:80]
            if not detail:
                # Sin nada que capturar, el mensaje sin marcas de tiempo ni PID.
                detail = hashlib.sha1(TIMESTAMP.sub("", line).encode()).hexdigest()[:10]
            findings[f"journal:{kind}:{detail}"] = line.strip()
    return findings


def check_journal(agent, report: Report, artifacts: Path) -> None:
    _, journal = guest_sh(agent, "journalctl -b --no-pager -o short-monotonic", timeout=120)
    (artifacts / "journal.txt").write_text(journal + "\n")
    findings = journal_findings(journal)
    for key, line in findings.items():
        report.finding(key, line)
    report.check("diario sin errores de ejecución, permisos ni configuración", not findings,
                 f"{len(findings)} errores distintos")

    _, dumps = guest_sh(agent, "coredumpctl --json=short --no-pager list 2>/dev/null || true")
    crashed = parse_coredumps(dumps)
    for exe in crashed:
        report.finding(f"coredump:{exe}", f"core dump de {exe}")
    report.check("sin core dumps", not crashed, ", ".join(crashed))


def parse_coredumps(text: str) -> list[str]:
    """Ejecutables con core dump según `coredumpctl --json=short list`.

    Sin volcados coredumpctl no imprime nada (o un aviso que no es JSON).
    """
    try:
        entries = json.loads(text) if text.strip().startswith("[") else []
    except json.JSONDecodeError:
        return []
    names = {Path(entry.get("exe") or entry.get("comm") or "desconocido").name
             for entry in entries if isinstance(entry, dict)}
    return sorted(names)


def check_screen(vm: VM, report: Report, artifacts: Path) -> None:
    stats = capture(vm, artifacts, "screen")
    if stats is None:
        report.check("captura de pantalla", False, "QMP screendump no devolvió imagen")
        return
    bright, colours = stats
    report.facts["screen"] = {"bright_fraction": round(bright, 3), "colours": colours}
    # Una consola de texto o una pantalla negra tienen casi todo negro y
    # pocos colores; un escritorio con fondo, muchos.
    report.check("la pantalla muestra un escritorio (no negro ni consola)", bright > 0.2 and colours > 64,
                 f"{bright:.0%} píxeles claros, {colours} colores")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("iso", type=Path)
    parser.add_argument("--firmware", choices=("uefi", "bios"), default="uefi")
    parser.add_argument("--timeout", type=float, default=None, help="segundos para cada espera larga")
    parser.add_argument("--artifacts", type=Path, default=None)
    parser.add_argument("--edition", default=None, help="por defecto, /etc/churros-edition de la ISO")
    parser.add_argument("--memory", type=int, default=4096)
    parser.add_argument("--gpu", choices=("auto", "virgl", "plain"), default="auto",
                        help="virgl da 3D al invitado (niri lo necesita); plain, virtio-vga sin 3D")
    parser.add_argument("--keep", action="store_true", help="no apagar la VM al terminar")
    parser.add_argument("--headless-system-only", action="store_true",
                        help="validar firmware/kernel/systemd/QGA y journal; no afirmar GUI ni capturar pantalla")
    args = parser.parse_args()

    iso = args.iso.resolve()
    match = re.search(r"-(x86_64|aarch64|i686)(?:-|\.iso)", iso.name)
    arch = match.group(1) if match else "x86_64"
    artifacts = (args.artifacts or testlib.ROOT / "out" / f"boot-{iso.stem}-{args.firmware}").resolve()
    artifacts.mkdir(parents=True, exist_ok=True)
    report = Report()

    vm = VM(iso=iso, arch=arch, firmware=args.firmware, memory=args.memory, artifacts=artifacts, gpu=args.gpu)
    # El acelerador que usa la VM, no si existe /dev/kvm: una ISO i686 o
    # aarch64 en un equipo x86_64 va por TCG aunque haya KVM.
    timeout = args.timeout or (420 if vm.accel == "kvm" else 2400)
    report.facts["gpu"] = vm.gpu
    report.facts["accel"] = vm.accel
    report.facts["validation_scope"] = (
        "system-only: firmware, kernel, systemd, live services and guest agent; desktop/GUI not checked"
        if args.headless_system_only else "full configured smoke checks, including desktop processes and display"
    )
    print(f"== Arranque de {iso.name} ({arch}, {args.firmware}, {vm.accel.upper()}, espera {timeout:.0f} s)")
    print(f"   artefactos: {artifacts}")
    started = time.monotonic()
    edition_name = args.edition
    completed = False
    agent = None
    try:
        vm.start()
        agent = vm.wait_for_agent(timeout, abort_patterns=FATAL_SERIAL)
        report.facts["agent_seconds"] = round(time.monotonic() - started)
        report.check("qemu-guest-agent responde", True)
        if not edition_name:
            _, edition_name = guest_sh(agent, "cat /etc/churros-edition")
        report.facts["edition"] = edition_name
        try:
            item = testlib.edition(edition_name, arch)
        except KeyError:
            report.check("edición conocida", False, f"{edition_name}/{arch} no está en testlib.EDITIONS")
            item = None
        check_system(agent, report, timeout)
        if item and item.desktop is None and not args.headless_system_only:
            collect_memory_profile(agent, report, args.memory)
        if item and item.desktop and not args.headless_system_only:
            uid = check_session(agent, report, item.desktop, timeout)
            check_user_units(agent, report, uid, timeout)
            collect_memory_profile(agent, report, args.memory)
            if item.desktop == "niri":
                check_niri(agent, report, uid, timeout=min(timeout, 300))
        check_journal(agent, report, artifacts)
        if item and item.desktop and not args.headless_system_only:
            check_screen(vm, report, artifacts)
            collect_idle_memory_profile(agent, report, args.memory)
            if item.desktop == "xfce":
                check_xfce_locker(agent, report, uid)
        elif args.headless_system_only:
            report.check("alcance: arranque del sistema, sin validación de escritorio", True,
                         report.facts["validation_scope"])
        agent.close()
        completed = True
    except Exception as exc:  # noqa: BLE001 - cualquier error tiene que acabar en report.json
        if not isinstance(exc, VMError):
            report.facts["traceback"] = traceback.format_exc()
        if agent is None:
            report.check("la VM arrancó", False, f"{type(exc).__name__}: {exc}")
        else:
            # qemu-guest-agent ya respondía: falló una comprobación a medias
            # (un niri colgado, un comando que no termina). El diario sigue
            # siendo lo que más ayuda a diagnosticarlo.
            report.check("el arnés terminó (fallo tras arrancar)", False, f"{type(exc).__name__}: {exc}")
            try:
                _, journal = guest_sh(agent, "journalctl -b --no-pager -o short-monotonic", timeout=120)
                (artifacts / "journal.txt").write_text(journal + "\n")
            except Exception as dump:  # noqa: BLE001
                report.facts["journal_error"] = f"{type(dump).__name__}: {dump}"
        try:
            capture(vm, artifacts, "screen")
        except Exception as shot:  # noqa: BLE001
            report.facts["screen_error"] = f"{type(shot).__name__}: {shot}"
    finally:
        report.facts["seconds"] = round(time.monotonic() - started)
        if not args.keep:
            vm.stop()

    category = f"boot-{edition_name or 'unknown'}-{arch}"
    findings = {f"{category}:{key}": msg for key, msg in report.findings.items()}
    known = {k: v for k, v in testlib.known_issues().items() if k.startswith(category + ":")}
    new = {k: v for k, v in findings.items() if k not in known}
    # Si la prueba no llegó al final, un fallo conocido que no salió puede ser
    # solo una comprobación que no se ejecutó: no se manda borrar nada.
    fixed = sorted(k for k in known if k not in findings) if completed else []
    failed_checks = [c for c in report.checks if not c["ok"]]
    # Un check que falla solo por hallazgos ya apuntados no cuenta.
    explained = {"sin unidades fallidas", "procesos del escritorio vivos", "sin core dumps",
                 "diario sin errores de ejecución, permisos ni configuración",
                 "Ajustes y centro de control abren su ventana"}
    explained |= {c["name"] for c in report.checks if c["name"].startswith("unidades de usuario de churros")}
    real_failures = [c for c in failed_checks if not (c["name"] in explained and not new)]
    if any(c["name"].startswith("ventanas esperadas") for c in failed_checks) and not new:
        real_failures = [c for c in real_failures if not c["name"].startswith("ventanas esperadas")]

    (artifacts / "report.json").write_text(json.dumps(
        {"iso": iso.name, "firmware": args.firmware, "checks": report.checks, "findings": findings,
         "new_findings": sorted(new), "fixed_known_issues": fixed, "facts": report.facts},
        indent=2, ensure_ascii=False) + "\n")

    print()
    if new:
        print(f"{len(new)} problema(s) nuevo(s):")
        for key, message in sorted(new.items()):
            print(f"  - [{key}] {message.splitlines()[0]}")
    if known and not completed:
        print(f"La prueba no terminó: los {len(known)} fallo(s) conocido(s) de {category} no se han comprobado.")
    if fixed:
        print("Ya no fallan; borra su entrada de tests/known_issues.toml:")
        for key in fixed:
            print(f"  - {key}")
    status = 1 if (real_failures or new or fixed) else 0
    print(f"{'OK' if status == 0 else 'FALLO'}: {len(report.checks) - len(failed_checks)}/{len(report.checks)} "
          f"comprobaciones en {report.facts['seconds']} s")
    return status


if __name__ == "__main__":
    sys.exit(main())
