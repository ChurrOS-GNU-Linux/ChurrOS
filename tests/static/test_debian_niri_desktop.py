import configparser
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "debian/niri"


class DebianNiriDesktopTest(unittest.TestCase):
    def test_portal_preference(self):
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(ROOT / "rootfs/usr/share/xdg-desktop-portal/niri-portals.conf")
        self.assertEqual(cfg["preferred"]["default"], "gtk;", "[debian-portal] GTK must be default")
        self.assertEqual(cfg["preferred"]["org.freedesktop.impl.portal.Secret"], "gnome-keyring;")

    def test_waybar_single_start(self):
        kdl = (ROOT / "rootfs/etc/skel/.config/niri/config.kdl").read_text()
        install = (ROOT / "install-in-chroot.sh").read_text()
        self.assertNotRegex(kdl, r'(?m)^\s*spawn-at-startup\s+"waybar"', "[debian-waybar] duplicate startup")
        self.assertIn("systemctl --global enable waybar.service", install)

    def test_niri_runtime_library(self):
        # niri no está en trixie: va como binario aparte y enlaza libseat.so.1.
        # Con --no-install-recommends nada lo trae, y `niri validate` (y la
        # sesión) mueren con "libseat.so.1: cannot open shared object file".
        packages = (ROOT / "packages.txt").read_text().split()
        self.assertIn("libseat1", packages, "[debian-libseat] niri no arranca sin libseat1")

    def test_installer_window_fits_the_screen(self):
        # Flotante, Calamares se agrandaba para que cupiera cada página: a
        # 1280x800 el botón Instalar del resumen quedaba fuera de la pantalla.
        kdl = (ROOT / "rootfs/etc/skel/.config/niri/config.kdl").read_text()
        rule = re.search(r'window-rule \{\s*match app-id="\^calamares\$"(.*?)\n\}', kdl, re.S)
        self.assertIsNotNone(rule, "[debian-calamares-ventana] no hay regla para Calamares")
        self.assertIn("open-maximized true", rule.group(1), "[debian-calamares-ventana] Calamares no se maximiza")
        self.assertNotIn("open-floating true", rule.group(1),
                         "[debian-calamares-ventana] flotante, el resumen se sale de la pantalla")

    def test_foot_uses_login_shell(self):
        foot = (ROOT / "rootfs/etc/skel/.config/foot/foot.ini").read_text()
        self.assertIsNone(re.search(r"(?m)^\s*shell\s*=.*$", foot), "[debian-foot] use the user's installed login shell")

    def test_foot_legacy_colors_section(self):
        foot = (ROOT / "rootfs/etc/skel/.config/foot/foot.ini").read_text()
        self.assertIn("[colors]", foot, "[debian-foot-colors] Foot 1.21 uses colors")
        self.assertNotIn("[colors-dark]", foot)


class DebianNiriGtk4FallbackTest(unittest.TestCase):
    """Pavucontrol y Celluloid (GTK4) fallan en Wayland dentro de la VM: van por X11."""

    def test_gtk4_apps_use_x11_wrapper(self):
        for app in ("pavucontrol", "celluloid"):
            wrapper = (ROOT / "rootfs/usr/local/bin" / app).read_text()
            self.assertRegex(wrapper, r"(?m)^\s*GDK_BACKEND=x11$", f"[debian-gtk4-x11] {app}")
            self.assertIn(f'exec /usr/bin/{app} "$@"', wrapper, f"[debian-gtk4-x11] {app}")

    def test_celluloid_dbus_activation_uses_wrapper(self):
        service = (ROOT / "rootfs/usr/local/share/dbus-1/services/io.github.celluloid_player.Celluloid.service").read_text()
        self.assertIn("Exec=/usr/local/bin/celluloid ", service, "[debian-celluloid-dbus]")

    def test_wrappers_are_made_executable(self):
        install = (ROOT / "install-in-chroot.sh").read_text()
        for app in ("pavucontrol", "celluloid"):
            self.assertIn(f"/usr/local/bin/{app}", install, f"[debian-gtk4-x11] chmod {app}")


class DebianNiriEmojiTest(unittest.TestCase):
    """Fontconfig elegía Symbola antes que Noto Color Emoji."""

    def test_symbola_not_shipped(self):
        packages = (ROOT / "packages.txt").read_text().split()
        purge = (ROOT / "purge.txt").read_text().split()
        fonts = (ROOT / "rootfs/etc/fonts/conf.d/60-churros-emoji.conf").read_text()
        self.assertNotIn("fonts-symbola", packages, "[debian-emoji] Symbola gana a Noto Color Emoji")
        self.assertIn("fonts-symbola", purge, "[debian-emoji] Symbola gana a Noto Color Emoji")
        self.assertNotIn("<family>Symbola</family>", fonts, "[debian-emoji] Symbola gana a Noto Color Emoji")


class DebianNiriAppearanceTest(unittest.TestCase):
    """Keep icons within the Debian Font Awesome 4.7 repertoire."""
    def test_waybar_uses_compatible_glyphs(self):
        bar = (ROOT / "rootfs/etc/skel/.config/waybar/config.jsonc").read_text()
        # Checked against the cmap of Debian's FontAwesome.otf.
        verified = {0xf011, 0xf026, 0xf027, 0xf028, 0xf04b, 0xf04c,
                    0xf06e, 0xf070, 0xf071, 0xf0e7, 0xf0e8, 0xf11c,
                    0xf17c, 0xf185, 0xf186, 0xf1eb, 0xf233, 0xf240,
                    0xf241, 0xf242, 0xf243, 0xf244, 0xf293, 0xf2db}
        glyphs = {ord(c) for c in bar if 0xe000 <= ord(c) <= 0xf8ff}
        self.assertLessEqual(glyphs, verified, "[debian-waybar-icons] unsupported private-use glyph")
        css = (ROOT / "rootfs/etc/skel/.config/waybar/style.css").read_text()
        self.assertIn("'FontAwesome'", css)

    def test_launcher_opaque_and_emoji_fallback(self):
        for file in ("fuzzel/fuzzel.ini", "foot/foot.ini"):
            cfg = configparser.ConfigParser(interpolation=None, strict=False)
            cfg.read(ROOT / "rootfs/etc/skel/.config" / file)
            self.assertIn("Noto Color Emoji", cfg["main"]["font"], "[debian-font-fallback]")
            self.assertIn("Noto Sans Symbols 2", cfg["main"]["font"])
            if file.startswith("fuzzel/"):
                self.assertEqual(cfg["colors"]["background"][-2:].lower(), "ff", "[debian-fuzzel-solid]")

    def test_wlogout_assets_and_default_fallback(self):
        import json
        import xml.etree.ElementTree as ET
        cfg = ROOT / "rootfs/etc/skel/.config/wlogout"
        raw = (cfg / "layout").read_text()
        decoder = json.JSONDecoder()
        labels = []
        while raw.strip():
            item, end = decoder.raw_decode(raw.lstrip())
            labels.append(item["label"])
            raw = raw.lstrip()[end:]
        self.assertEqual(set(labels), {"lock", "logout", "suspend", "hibernate", "shutdown", "reboot"})
        css = (cfg / "style.css").read_text()
        for label in labels:
            icon_path = f"/usr/share/churros/wlogout/icons/{label}.svg"
            self.assertIn(icon_path, css, "[debian-wlogout-assets]")
            svg = ET.parse(ROOT / "rootfs" / icon_path.lstrip("/")).getroot()
            self.assertEqual(svg.attrib["stroke"].lower(), "#f4e5db")
        install = (ROOT / "install-in-chroot.sh").read_text()
        self.assertIn("/etc/wlogout/layout", install, "[debian-wlogout-default]")
        self.assertIn("/etc/wlogout/style.css", install)

    def test_session_menu_capability_guard(self):
        import runpy
        from unittest.mock import patch
        from subprocess import CompletedProcess
        script = ROOT / "rootfs/usr/local/bin/churros-session-menu"
        ns = runpy.run_path(str(script))
        for result, expected in (("yes", True), ("challenge", True), ("no", False), ("na", False)):
            with patch("subprocess.run", return_value=CompletedProcess([], 0, f's "{result}"\n', "")):
                self.assertEqual(ns["available"]("CanHibernate"), expected)
        self.assertIn('entry["action"] = "/usr/bin/true"', script.read_text())
        niri = (ROOT / "rootfs/etc/skel/.config/niri/config.kdl").read_text()
        bar = (ROOT / "rootfs/etc/skel/.config/waybar/config.jsonc").read_text()
        self.assertIn('spawn "churros-session-menu"', niri)
        self.assertIn('"on-click": "churros-session-menu"', bar)
