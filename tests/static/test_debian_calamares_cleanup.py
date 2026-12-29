"""Lo que Calamares quita del sistema instalado (ChurrOS 2.0, Debian).

Calamares (packages.conf de calamares-settings-debian) quita live-boot,
live-config, live-task-* y calamares-settings-debian con `apt-get --purge
autoremove`. En la base Debian, sudo, pkexec, cryptsetup, lvm2… vienen como
automáticos de live-task-recommended: el autoremove se los llevaba y la
instalación abortaba en "Refusing to remove sudo" (visto en QEMU).

- packages.txt los instala, lo que los marca como manuales.
- install-in-chroot.sh simula esa limpieza y no deja construir la ISO si se
  llevaría algo de packages.txt.
"""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EDITIONS = ("niri", "xfce")
MUST_SURVIVE = ("sudo", "pkexec", "polkitd", "cryptsetup", "lvm2", "os-prober")
PACKAGES_CONF = """---
backend: apt
operations:
  - remove:
      - 'live-boot'
      - 'live-config'
      - 'live-task-recommended'
      - 'calamares-settings-debian'
"""


def packages(edition: str) -> list[str]:
    return [line.strip() for line in (ROOT / f"debian/{edition}/packages.txt").read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


def check_block(edition: str) -> str:
    script = (ROOT / f"debian/{edition}/install-in-chroot.sh").read_text()
    match = re.search(r'echo "==> Lo que Calamares quita al instalar"\n(.*?)\necho "==> Dueños', script, re.S)
    if match is None:
        raise AssertionError(f"[debian-calamares-limpieza] {edition}: install-in-chroot.sh no simula la limpieza")
    return match.group(1)


class CalamaresCleanup(unittest.TestCase):
    def run_check(self, edition, purged, apt_fails=False):
        with tempfile.TemporaryDirectory() as tmp:
            conf = Path(tmp) / "packages.conf"
            conf.write_text(PACKAGES_CONF)
            calls = Path(tmp) / "calls"
            block = check_block(edition).replace("/etc/calamares/modules/packages.conf", str(conf))
            fake_apt = "apt-get() { echo \"$*\" >> \"$CALLS\"; %s }\n" % (
                "return 100;" if apt_fails else "for p in $PURGED; do echo \"Purg $p [1.0]\"; done;")
            script = ("set -euo pipefail\nmapfile -t PKGS < \"$1\"\n" + fake_apt + block + "\necho FIN\n")
            listing = Path(tmp) / "packages"
            listing.write_text("\n".join(packages(edition)) + "\n")
            result = subprocess.run(["bash", "-c", script, "prueba", str(listing)], capture_output=True, text=True,
                                    env={"PATH": "/usr/bin:/bin", "PURGED": " ".join(purged), "CALLS": str(calls)})
            return result, calls.read_text() if calls.exists() else ""

    def test_simulates_what_calamares_removes(self):
        for edition in EDITIONS:
            with self.subTest(edition=edition):
                result, calls = self.run_check(edition, ["live-boot", "calamares", "libkpmcore12"])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("FIN", result.stdout)
                self.assertEqual(calls.split(), ["-s", "--purge", "--auto-remove", "remove", "live-boot",
                                                 "live-config", "live-task-recommended",
                                                 "calamares-settings-debian"],
                                 "[debian-calamares-limpieza] no simula lo mismo que packages.conf")

    def test_stops_if_it_would_remove_a_listed_package(self):
        for edition in EDITIONS:
            with self.subTest(edition=edition):
                result, _ = self.run_check(edition, ["live-boot", "sudo", "cryptsetup"])
                self.assertNotEqual(result.returncode, 0,
                                    f"[debian-calamares-limpieza] {edition}: la ISO saldría y la instalación abortaría")
                self.assertNotIn("FIN", result.stdout)
                self.assertIn("sudo cryptsetup", result.stderr)

    def test_stops_if_the_simulation_fails(self):
        for edition in EDITIONS:
            with self.subTest(edition=edition):
                result, _ = self.run_check(edition, [], apt_fails=True)
                self.assertNotEqual(result.returncode, 0,
                                    f"[debian-calamares-limpieza] {edition}: un apt-get que falla da por buena la ISO")

    def test_admin_and_disk_tools_are_manual(self):
        for edition in EDITIONS:
            with self.subTest(edition=edition):
                listed = packages(edition)
                for package in MUST_SURVIVE:
                    self.assertIn(package, listed,
                                  f"[debian-calamares-limpieza] {edition}: Calamares se llevaría {package}")


    def test_encryption_does_not_depend_on_the_install_media(self):
        # calamares-bootloader-config instala cryptsetup-initramfs en el sistema
        # cifrado con apt-get: desde /pool de la ISO o desde Internet. En la
        # imagen no depende de ninguno de los dos.
        for edition in EDITIONS:
            with self.subTest(edition=edition):
                self.assertIn("cryptsetup-initramfs", packages(edition),
                              f"[debian-cifrado] {edition}: el disco cifrado depende del repo de la ISO")


if __name__ == "__main__":
    unittest.main()
