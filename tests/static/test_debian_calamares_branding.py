"""Calamares de la base Debian con el branding de ChurrOS (no el de Debian)."""
import configparser
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEBIAN = REPO / "debian"
OVERLAY = DEBIAN / "calamares-branding"
UPSTREAM = REPO / "installer/calamares/branding/churros"
EDITIONS = {"niri": "Niri", "xfce": "XFCE"}

try:
    import yaml
except ImportError:  # pragma: no cover - CHURROS_STRICT lo marca como fallo
    yaml = None


class DebianCalamaresBrandingTest(unittest.TestCase):
    def _desc(self):
        if yaml is None:
            self.skipTest("PyYAML no disponible")
        return yaml.safe_load((OVERLAY / "branding.desc").read_text())

    def test_branding_desc_is_churros_2_0(self):
        desc = self._desc()
        self.assertEqual(desc["componentName"], "churros", "[debian-calamares-branding]")
        self.assertEqual(str(desc["strings"]["version"]), "2.0", "[debian-calamares-version]")
        self.assertIn("2.0", desc["strings"]["versionedName"], "[debian-calamares-version]")
        self.assertEqual(desc["strings"]["bootloaderEntryName"], "ChurrOS")

    def test_branding_resources_exist_after_overlay(self):
        desc = self._desc()
        files = {p.name for p in UPSTREAM.iterdir()} | {p.name for p in OVERLAY.iterdir()}
        wanted = list(desc["images"].values()) + [desc["slideshow"]]
        for name in wanted:
            self.assertIn(name, files, f"[debian-calamares-branding] falta {name}")

    def test_slideshow_matches_debian_base(self):
        show = (OVERLAY / "show.qml").read_text()
        self.assertIn("@EDITION@", show)
        self.assertNotIn("Arch", show.split("*/", 1)[1], "[debian-calamares-slideshow] dice Arch")
        self.assertNotIn('"Inter"', show, "[debian-calamares-slideshow] Inter no está en trixie")
        self.assertIn("import calamares.slideshow 1.0", show)

    def test_stage_scripts_ship_overlay_with_edition(self):
        for edition, label in EDITIONS.items():
            stage = (DEBIAN / edition / "stage-into-cubic.sh").read_text()
            upstream_at = stage.find("installer/calamares/branding/churros/*")
            overlay_at = stage.find("debian/calamares-branding/*")
            self.assertGreaterEqual(upstream_at, 0, f"[debian-calamares-branding] {edition}")
            self.assertGreater(overlay_at, upstream_at,
                               f"[debian-calamares-branding] {edition}: la variante Debian va encima")
            self.assertIn(f"s/@EDITION@/{label}/g", stage, f"[debian-calamares-slideshow] {edition}")

    def test_install_scripts_select_churros_branding(self):
        sample = "---\nmodules-search: [ local ]\nbranding: debian\nprompt-install: false\n"
        for edition in EDITIONS:
            install = (DEBIAN / edition / "install-in-chroot.sh").read_text()
            self.assertIn('install -m0644 "$HERE"/calamares-branding/* /etc/calamares/branding/churros/',
                          install, f"[debian-calamares-branding] {edition}")
            match = re.search(r"sed -i -E '([^']+)' /etc/calamares/settings\.conf", install)
            self.assertIsNotNone(match, f"[debian-calamares-branding] {edition}: no cambia settings.conf")
            with tempfile.NamedTemporaryFile("w+", suffix=".conf") as conf:
                conf.write(sample)
                conf.flush()
                subprocess.run(["sed", "-i", "-E", match.group(1), conf.name], check=True)
                result = Path(conf.name).read_text()
            self.assertIn("\nbranding: churros\n", result, f"[debian-calamares-branding] {edition}")
            self.assertNotIn("branding: debian", result, f"[debian-calamares-branding] {edition}")


class DebianCalamaresLauncherTest(unittest.TestCase):
    """El menú y el escritorio del Live decían "Install Debian" con el logo de Debian."""

    LAUNCHER = DEBIAN / "calamares-launcher/calamares-install-debian.desktop"

    def _entry(self):
        cfg = configparser.ConfigParser(interpolation=None, strict=True)
        cfg.optionxform = str
        cfg.read_string(self.LAUNCHER.read_text())
        return cfg["Desktop Entry"]

    def test_launcher_says_churros_with_churros_logo(self):
        entry = self._entry()
        self.assertEqual(entry["Name"], "Install ChurrOS", "[debian-calamares-launcher]")
        self.assertEqual(entry["Name[es]"], "Instalar ChurrOS", "[debian-calamares-launcher]")
        self.assertEqual(entry["Icon"], "churros-logo", "[debian-calamares-logo]")
        self.assertNotIn("debian", " ".join(v.lower() for k, v in entry.items()
                                            if k.startswith(("Name", "Comment", "Icon", "GenericName"))))

    def test_launcher_hidden_on_installed_system(self):
        entry = self._entry()
        self.assertEqual(entry["Exec"], "calamares-install-debian")
        self.assertEqual(entry["TryExec"], "calamares-install-debian", "[debian-calamares-tryexec]")

    def test_install_scripts_divert_debian_launcher(self):
        for edition in EDITIONS:
            install = (DEBIAN / edition / "install-in-chroot.sh").read_text()
            stage = (DEBIAN / edition / "stage-into-cubic.sh").read_text()
            self.assertIn('dpkg-divert --local --rename --divert "$LAUNCHER.debian" --add "$LAUNCHER"',
                          install, f"[debian-calamares-launcher] {edition}")
            self.assertIn('"$HERE/calamares-launcher/calamares-install-debian.desktop" "$LAUNCHER"',
                          install, f"[debian-calamares-launcher] {edition}")
            self.assertIn("debian/calamares-launcher/calamares-install-debian.desktop", stage,
                          f"[debian-calamares-launcher] {edition}")
            self.assertIn("/usr/share/icons/hicolor/scalable/apps/churros-logo.svg", install,
                          f"[debian-calamares-logo] {edition}")
            self.assertIn("churros-logo.svg", stage, f"[debian-calamares-logo] {edition}")


if __name__ == "__main__":
    unittest.main()
