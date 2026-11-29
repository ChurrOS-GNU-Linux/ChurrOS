"""Lógica de tests/vm/install_e2e.py que no necesita una VM (#297).

La prueba de instalación borra un disco: lo que decide cuál, y lo que decide
si el sistema instalado quedó limpio, se prueba aquí con entradas fijas.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.vm import install_e2e as e2e  # noqa: E402

SIZE = e2e.DISK_SIZE
SERIAL = e2e.TARGET_SERIAL


def lsblk(*disks: dict, extra: tuple = ()) -> str:
    devices = [{"name": "loop0", "type": "loop", "size": 1, "serial": None},
               {"name": "sr0", "type": "rom", "size": 2, "serial": "QM00001"},
               {"name": "zram0", "type": "disk", "size": 3, "serial": None}, *extra]
    return json.dumps({"blockdevices": devices + list(disks)})


def disk(**over) -> dict:
    base = {"name": "vda", "type": "disk", "size": SIZE, "serial": SERIAL, "fstype": None, "pttype": None}
    base.update(over)
    return base


class TargetDisk(unittest.TestCase):
    """[e2e-target] Solo se borra el QCOW2 vacío de la prueba."""

    def test_accepts_the_empty_test_disk(self):
        self.assertEqual(e2e.check_target(lsblk(disk()), SERIAL, SIZE), ("vda", []))

    def test_rejects_a_disk_with_another_serial(self):
        name, problems = e2e.check_target(lsblk(disk(serial="WD-1234")), SERIAL, SIZE)
        self.assertIsNone(name, "[e2e-target] un disco con otro número de serie no es el de la prueba")
        self.assertTrue(any("serie" in p for p in problems), problems)

    def test_rejects_a_second_disk(self):
        # Mismo número de serie en los dos: solo la cuenta de discos puede pararlo.
        name, problems = e2e.check_target(lsblk(disk(), disk(name="vdb")), SERIAL, SIZE)
        self.assertIsNone(name, "[e2e-target] con dos discos la prueba no puede saber cuál borra")
        self.assertTrue(any("un solo disco" in p for p in problems), f"[e2e-target] {problems}")

    def test_rejects_wrong_size_partitions_or_signatures(self):
        for case in (disk(size=SIZE * 2), disk(children=[{"name": "vda1"}]), disk(pttype="gpt"),
                     disk(fstype="btrfs")):
            with self.subTest(case=case):
                name, problems = e2e.check_target(lsblk(case), SERIAL, SIZE)
                self.assertIsNone(name, f"[e2e-target] aceptó un disco que no es el QCOW2 vacío: {case}")
                self.assertTrue(problems)

    def test_rejects_garbage(self):
        self.assertIsNone(e2e.check_target("lsblk: error", SERIAL, SIZE)[0])


class CalamaresLog(unittest.TestCase):
    """[e2e-calamares] Lo que la prueba lee del registro de `calamares -d`."""

    QUEUE = """02:40:24 [6]: void PartitionCoreModule::dumpQueue() const
    # Queue:
    .. ## Device: "/dev/sda"
    .. - CreatePartitionTableJob
02:40:30 [6]: void PartitionCoreModule::dumpQueue() const
    # Queue:
    .. ## Device: "/dev/vda"
    .. - CreatePartitionTableJob
    .. - CreatePartitionJob
02:40:31 [6]: void ChoicePage::updateActionChoicePreview(InstallChoice)
    .. ## Device: "/dev/sdb"
"""

    def test_only_the_last_queue_counts(self):
        self.assertEqual(e2e.queued_devices(self.QUEUE), ["/dev/vda"],
                         "[e2e-calamares] la cola que cuenta es la última que volcó Calamares")
        self.assertEqual(e2e.queued_devices("sin cola"), [])

    def test_outcome(self):
        self.assertIsNone(e2e.install_outcome("Starting job \"mount\" ( 12 / 38 )"))
        self.assertEqual(e2e.install_outcome("x\nInstallation finished. No error reported.\n"), "completa")
        failed = 'Starting job "Running shell processes…" ( 13 / 38 )\n' \
                 '    "Error: ChurrOS Live image is corrupt"\n    ERROR: Installation failed: "External command"\n'
        self.assertEqual(e2e.install_outcome(failed), "error",
                         "[e2e-calamares] un fallo de Calamares no puede contar como instalación completa")
        self.assertIn("Live image is corrupt", e2e.failure_reason(failed))


class InstalledSystem(unittest.TestCase):
    """[e2e-installed] Restos del Live en el sistema instalado."""

    def test_greetd_autologin(self):
        regreet = '[terminal]\nvt = 7\n[default_session]\ncommand = "cage -s -- regreet"\nuser = "greeter"\n'
        self.assertFalse(e2e.greetd_autologin(regreet))
        self.assertTrue(e2e.greetd_autologin(regreet + '[initial_session]\ncommand = "niri-session"\nuser = "x"\n'),
                        "[e2e-installed] [initial_session] es autologin")
        self.assertTrue(e2e.greetd_autologin('[default_session]\ncommand = "niri-session"\nuser = "churros"\n'),
                        "[e2e-installed] una sesión de escritorio en default_session es autologin")

    def test_active_nopasswd(self):
        sudoers = ("# %wheel ALL=(ALL:ALL) NOPASSWD: ALL\n"
                   "  # No se permiten excepciones NOPASSWD\n"
                   "churros ALL=(ALL) NOPASSWD: ALL\n")
        self.assertEqual(e2e.active_nopasswd(sudoers), ["churros ALL=(ALL) NOPASSWD: ALL"],
                         "[e2e-installed] la regla del Live sin comentar tiene que salir")

    def test_leaked_host_keys(self):
        live = "ssh-ed25519 AAAAlive root@churros\nssh-rsa AAAArsa root@churros\n"
        self.assertEqual(e2e.leaked_host_keys(live, "ssh-ed25519 AAAAnueva root@pc\n"), [])
        self.assertEqual(e2e.leaked_host_keys(live, "ssh-ed25519 AAAAlive root@pc\n"), ["ssh-ed25519"],
                         "[e2e-installed] una clave de host del Live copiada al disco")


class SlowAgent:
    """qemu-guest-agent de un invitado lento: cada comando tarda `seconds` y,
    como el de verdad (GuestAgent.exec), falla si el límite es menor."""

    def __init__(self, seconds: float, state: str = "running"):
        self.seconds, self.state, self.calls = seconds, state, []

    def sh(self, script: str, timeout: float = 60) -> tuple[int, str, str]:
        self.calls.append((script, timeout))
        if timeout < self.seconds:
            raise e2e.VMError(f"'{script}' no terminó en {timeout:.0f} s")
        return 0, self.state + "\n", ""


class BootWait(unittest.TestCase):
    """[e2e-boot-wait] El primer arranque puede pasar de un minuto en un runner sin GPU."""

    def test_a_slow_boot_is_waited_for(self):
        agent = SlowAgent(seconds=95)
        try:
            ok, state = e2e.wait_boot(agent, timeout=420)
        except e2e.VMError as exc:
            self.fail(f"[e2e-boot-wait] un arranque de 95 s abortó la prueba: {exc}")
        self.assertEqual((ok, state), (True, "running"))
        script, limit = agent.calls[0]
        self.assertIn("timeout 420", script, "[e2e-boot-wait] el invitado tiene que cortar --wait por su cuenta")
        self.assertGreater(limit, 420, "[e2e-boot-wait] el agente tiene que esperar más que el propio comando")

    def test_states(self):
        self.assertEqual(e2e.wait_boot(SlowAgent(1, "degraded"), 60), (True, "degraded"))
        self.assertEqual(e2e.wait_boot(SlowAgent(1, "starting"), 60), (False, "starting"))
        self.assertEqual(e2e.wait_boot(SlowAgent(1, ""), 60), (False, ""))


class Keys(unittest.TestCase):
    def test_text_keys(self):
        self.assertEqual(e2e.text_keys("Ab 1"), [["shift", "a"], ["b"], ["spc"], ["1"]])
        with self.assertRaises(ValueError):
            e2e.text_keys("ñ")  # cambia de sitio entre teclados

    def test_password_is_random_and_typeable(self):
        first, second = e2e.new_password(), e2e.new_password()
        self.assertNotEqual(first, second)
        e2e.text_keys(first)
        self.assertTrue(any(c.isdigit() for c in first) and any(c.isalpha() for c in first))


if __name__ == "__main__":
    unittest.main()
