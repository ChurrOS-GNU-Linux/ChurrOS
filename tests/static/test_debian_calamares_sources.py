"""Fuentes de apt del sistema instalado (ChurrOS 2.0, Debian).

El calamares-sources-final de calamares-settings-debian escribe un
/etc/apt/sources.list completo, pero la imagen ya trae los mismos
repositorios en /etc/apt/sources.list.d/debian.sources: apt avisaba en cada
actualización de que estaban "configured multiple times" (visto en QEMU).
install-in-chroot.sh lo desvía con dpkg-divert y pone
debian/calamares-helpers/calamares-sources-final en su lugar.
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "debian/calamares-helpers/calamares-sources-final"
EDITIONS = ("niri", "xfce")
DEBIAN_SOURCES = """Types: deb
URIs: http://deb.debian.org/debian
Suites: trixie trixie-updates
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
"""


class SourcesFinal(unittest.TestCase):
    def run_helper(self, with_debian_sources=True, mounted=True):
        tmp = Path(tempfile.mkdtemp(prefix="churros-sources-"))
        self.addCleanup(subprocess.run, ["rm", "-rf", str(tmp)])
        target = tmp / "calamares-root-abc"
        (target / "etc/apt/sources.list.d").mkdir(parents=True)
        if with_debian_sources:
            (target / "etc/apt/sources.list.d/debian.sources").write_text(DEBIAN_SOURCES)
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        mount = bin_dir / "mount"
        mount.write_text("#!/bin/sh\n" + (f"echo 'proc on {target}/proc type proc (rw)'\n" if mounted else "") +
                         "echo 'sysfs on /sys type sysfs (rw)'\n")
        mount.chmod(0o755)
        debian = tmp / "debian-helper"
        debian.write_text(f"#!/bin/sh\necho 'deb http://deb.debian.org/debian trixie main' > {target}/etc/apt/sources.list\n")
        debian.chmod(0o755)
        env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "CHURROS_SOURCES_FINAL_DEBIAN": str(debian)}
        result = subprocess.run(["sh", str(HELPER)], capture_output=True, text=True, env=env)
        sources_list = target / "etc/apt/sources.list"
        return result, sources_list.read_text() if sources_list.exists() else None

    def test_no_repository_twice(self):
        result, sources_list = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNotNone(sources_list)
        active = [line for line in sources_list.splitlines() if line.strip() and not line.startswith("#")]
        self.assertEqual(active, [], "[debian-fuentes] sources.list repite lo que ya está en debian.sources")
        self.assertIn("debian.sources", sources_list)

    def test_falls_back_to_debian_without_debian_sources(self):
        result, sources_list = self.run_helper(with_debian_sources=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("deb http://deb.debian.org/debian trixie main", sources_list or "",
                      "[debian-fuentes] sin debian.sources el sistema quedaría sin repositorios")

    def test_fails_without_a_target(self):
        result, _ = self.run_helper(mounted=False)
        self.assertNotEqual(result.returncode, 0, "[debian-fuentes] escribiría en el /etc/apt del Live")

    def test_both_editions_divert_the_debian_helper(self):
        self.assertTrue(os.access(HELPER, os.X_OK))
        for edition in EDITIONS:
            with self.subTest(edition=edition):
                stage = (ROOT / f"debian/{edition}/stage-into-cubic.sh").read_text()
                install = (ROOT / f"debian/{edition}/install-in-chroot.sh").read_text()
                self.assertIn("debian/calamares-helpers/calamares-sources-final", stage, f"[debian-fuentes] {edition}")
                self.assertIn('dpkg-divert --local --rename --divert "$SOURCES_FINAL.debian" --add "$SOURCES_FINAL"',
                              install, f"[debian-fuentes] {edition}")
                self.assertIn('install -m0755 "$HERE/calamares-helpers/calamares-sources-final" "$SOURCES_FINAL"',
                              install, f"[debian-fuentes] {edition}")


if __name__ == "__main__":
    unittest.main()
