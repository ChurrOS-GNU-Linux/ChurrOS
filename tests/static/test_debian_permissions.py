"""Dueños y setuid de las ISO de ChurrOS 2.0 (Debian).

churros-live-niri-2.0-alpha.iso (26 de diciembre de 2026) se rehízo desde un
squashfs extraído sin root: todo el sistema con UID 1000 y ningún bit setuid.
El primer usuario de una instalación era el dueño de /usr y podía hacerse
root, y sudo, su, passwd y pkexec no funcionaban. Dos guardas lo impiden:

- debian/check-system-permissions.sh, que install-in-chroot.sh (niri y xfce)
  ejecuta al final dentro de Cubic;
- tests/iso/check_iso.py (`./churros test --iso`), que audita la ISO hecha.
"""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
CHECK = ROOT / "debian/check-system-permissions.sh"

spec = importlib.util.spec_from_file_location("check_iso", ROOT / "tests/iso/check_iso.py")
check_iso = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_iso)

# Formato real de `unsquashfs -lln -d ""`: la raíz acaba en un espacio.
GOOD = """\
drwxr-xr-x 0/0 355 2026-12-23 20:41 
drwxr-xr-x 0/0 10 2026-12-23 20:41 usr
drwxr-xr-x 0/0 10 2026-12-23 20:41 usr/bin
-rwsr-xr-x 0/0 310552 2026-12-23 00:44 usr/bin/sudo
-rwsr-xr-x 0/0 84360 2026-07-31 10:34 usr/bin/su
-rwsr-xr-x 0/0 121656 2026-12-15 11:18 usr/bin/passwd
-rwsr-xr-x 0/0 30952 2025-01-17 14:37 usr/bin/pkexec
drwxr-x--- 0/991 10 2026-12-23 20:41 var/lib/greetd
drwxr-xr-x 1000/1000 10 2026-12-23 20:41 home/ana
-rw-r--r-- 1000/1000 10 2026-12-23 20:41 home/ana/notas.txt
"""

# Como churros-live-niri-2.0-alpha.iso.
BAD = """\
drwxr-xr-x 1000/1000 355 2026-12-25 21:27 
drwxr-xr-x 1000/1000 10 2026-12-23 20:41 usr
drwxr-xr-x 1000/1000 10 2026-12-23 20:41 usr/bin
-rwxr-xr-x 1000/1000 310552 2026-12-23 00:44 usr/bin/sudo
-rwxr-xr-x 1000/1000 84360 2026-07-31 10:34 usr/bin/su
-rwxr-xr-x 1000/1000 121656 2026-12-15 11:18 usr/bin/passwd
-rwxr-xr-x 1000/1000 30952 2025-01-17 14:37 usr/bin/pkexec
"""


class IsoAudit(unittest.TestCase):
    """[debian-permisos] check_iso.py ve una ISO rehecha sin root."""

    def test_good_listing_passes(self):
        entries = check_iso.parse_listing(GOOD)
        self.assertEqual((entries["/"]["uid"], entries["/"]["gid"]), (0, 0))
        self.assertEqual(check_iso.user_owned(entries), [], "lo de /home sí puede ser de un usuario")
        self.assertEqual(check_iso.setuid_problems(entries), [])

    def test_rebuilt_without_root_is_caught(self):
        entries = check_iso.parse_listing(BAD)
        self.assertEqual(check_iso.user_owned(entries), ["/usr", "/usr/bin", "/usr/bin/passwd", "/usr/bin/pkexec",
                                                         "/usr/bin/su", "/usr/bin/sudo"],
                         "[debian-permisos] ficheros del sistema de un usuario no se detectan")
        problems = dict(check_iso.setuid_problems(entries))
        self.assertEqual(sorted(problems), ["setuid:/usr/bin/passwd", "setuid:/usr/bin/pkexec",
                                            "setuid:/usr/bin/su", "setuid:/usr/bin/sudo"],
                         "[debian-permisos] sudo sin setuid no se detecta")

    def test_setuid_owned_by_a_user_is_not_enough(self):
        entries = check_iso.parse_listing(GOOD.replace("-rwsr-xr-x 0/0 310552", "-rwsr-xr-x 1000/0 310552"))
        self.assertIn("setuid:/usr/bin/sudo", dict(check_iso.setuid_problems(entries)),
                      "[debian-permisos] un sudo setuid de un usuario es root para ese usuario")

    def test_debian_iso_is_recognised(self):
        source = (ROOT / "tests/iso/check_iso.py").read_text()
        self.assertIn("if DEBIAN_SQUASHFS in iso_files(iso):\n        return audit_debian(iso, audit_)", source)


class ChrootCheck(unittest.TestCase):
    """[debian-permisos] check-system-permissions.sh en un árbol de prueba."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="churros-permisos-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "root"
        (self.root / "usr/bin").mkdir(parents=True)
        (self.root / "home/ana").mkdir(parents=True)
        for name in ("sudo", "su", "passwd"):
            (self.root / "usr/bin" / name).write_text("")

    def run_check(self, env=None):
        return subprocess.run(["bash", str(CHECK), str(self.root)], capture_output=True, text=True, env=env)

    def stubbed(self, stat_answer: str) -> dict:
        """find y stat falsos: el resultado no depende del UID de quien prueba."""
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir(exist_ok=True)
        (bin_dir / "find").write_text("#!/bin/sh\nexit 0\n")
        (bin_dir / "stat").write_text(f"#!/bin/sh\necho '{stat_answer}'\n")
        for tool in bin_dir.iterdir():
            tool.chmod(0o755)
        return {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    def test_setuid_root_passes(self):
        result = self.run_check(self.stubbed("0 4755"))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_setuid_fails(self):
        for answer in ("0 755", "1000 4755", "1000 755"):
            with self.subTest(answer=answer):
                result = self.run_check(self.stubbed(answer))
                self.assertEqual(result.returncode, 1, "[debian-permisos] sudo sin setuid de root pasa")
                self.assertIn("/usr/bin/sudo no es setuid de root", result.stderr)

    def test_missing_sudo_fails(self):
        (self.root / "usr/bin/sudo").unlink()
        result = self.run_check(self.stubbed("0 4755"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("falta /usr/bin/sudo", result.stderr)

    def test_user_owned_system_files_fail(self):
        uid = os.geteuid()
        if uid == 0:
            for path in (self.root, *self.root.rglob("*")):
                os.lchown(path, 1000, 1000)
            os.lchown(self.root / "home/ana", 1000, 1000)
        elif not 1000 <= uid < 60000:
            self.skipTest(f"UID {uid}: no se pueden crear ficheros de un usuario")
        result = self.run_check()
        self.assertEqual(result.returncode, 1, "[debian-permisos] un sistema de UID 1000 pasa")
        self.assertIn("tienen dueño de usuario", result.stderr, "[debian-permisos] un sistema de UID 1000 pasa")
        self.assertIn("  /usr/bin/sudo", result.stderr)
        self.assertNotIn("/home/ana", result.stderr, "lo de /home sí puede ser de un usuario")


class Wiring(unittest.TestCase):
    """Las dos ediciones ejecutan la comprobación en el chroot de Cubic."""

    def test_both_editions_stage_and_run_it(self):
        for edition in ("niri", "xfce"):
            with self.subTest(edition=edition):
                stage = (ROOT / f"debian/{edition}/stage-into-cubic.sh").read_text()
                install = (ROOT / f"debian/{edition}/install-in-chroot.sh").read_text()
                self.assertIn('install -m0755 "$REPO/debian/check-system-permissions.sh" "$DEST/"', stage)
                call = 'bash "$HERE/check-system-permissions.sh" /'
                self.assertIn(call, install, f"[debian-permisos-chroot] {edition} no comprueba los permisos")
                # Antes de la limpieza: la limpieza borra $HERE, que es donde está.
                self.assertLess(install.index(call), install.index('echo "==> Limpieza"'))


if __name__ == "__main__":
    unittest.main()
