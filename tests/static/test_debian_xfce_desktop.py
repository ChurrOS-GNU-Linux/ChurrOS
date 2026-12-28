"""Edición XFCE de ChurrOS 2.0 sobre Debian 13 (debian/xfce, se arma con Cubic)."""
import configparser
import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "debian/xfce"
SKEL = ROOT / "rootfs/etc/skel/.config"
XFCONF = SKEL / "xfce4/xfconf/xfce-perchannel-xml"

# Comando -> paquete de trixie que lo trae (comprobado con dpkg -c).
COMMAND_PACKAGE = {
    "xfce4-popup-whiskermenu": "xfce4-whiskermenu-plugin",
    "thunar": "thunar",
    "xfce4-terminal": "xfce4-terminal",
    "firefox-esr": "firefox-esr",
    "xfce4-settings-manager": "xfce4-settings",
    "xfce4-taskmanager": "xfce4-taskmanager",
    "xfce4-screenshooter": "xfce4-screenshooter",
    "xflock4": "xfce4-session",
    "xfce4-session-logout": "xfce4-session",
    "dm-tool": "lightdm",
}

# .desktop de los favoritos de Whisker -> paquete que lo instala.
DESKTOP_PACKAGE = {
    "calamares-install-debian.desktop": None,  # viene en la base ChurrOS 2.0
    "firefox-esr.desktop": "firefox-esr",
    "thunar.desktop": "thunar",
    "xfce4-terminal.desktop": "xfce4-terminal",
    "xfce-settings-manager.desktop": "xfce4-settings",
}


def packages():
    text = (ROOT / "packages.txt").read_text()
    return {line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")}


def channel(name):
    return ET.parse(XFCONF / f"{name}.xml").getroot()


def prop(node, path):
    for part in path.split("/"):
        node = next((p for p in node.findall("property") if p.get("name") == part), None)
        if node is None:
            return None
    return node


class DebianXfceCommandsTest(unittest.TestCase):
    def test_xfconf_xml_is_valid(self):
        for path in XFCONF.glob("*.xml"):
            root = ET.parse(path).getroot()
            self.assertEqual(root.get("name"), path.stem, f"[debian-xfce-xml] {path.name}")

    def test_commands_come_from_shipped_packages(self):
        pkgs = packages()
        commands = []
        shortcuts = channel("xfce4-keyboard-shortcuts")
        for p in prop(shortcuts, "commands/custom").findall("property"):
            if p.get("type") == "string":
                commands.append(p.get("value").split()[0])
        whisker = prop(channel("xfce4-panel"), "plugins/plugin-1")
        for p in whisker.findall("property"):
            if p.get("name").startswith("command-"):
                commands.append(p.get("value").split()[0])
        for launcher in SKEL.glob("xfce4/panel/launcher-*/*.desktop"):
            entry = configparser.ConfigParser(interpolation=None)
            entry.read(launcher)
            commands.append(entry["Desktop Entry"]["Exec"].split()[0])
        self.assertTrue(commands)
        for cmd in commands:
            self.assertIn(cmd, COMMAND_PACKAGE, f"[debian-xfce-commands] {cmd} sin paquete conocido")
            self.assertIn(COMMAND_PACKAGE[cmd], pkgs, f"[debian-xfce-commands] {cmd}")

    def test_whisker_favorites_exist(self):
        pkgs = packages()
        favorites = prop(channel("xfce4-panel"), "plugins/plugin-1/favorites")
        self.assertIsNotNone(favorites, "[debian-xfce-favorites] Whisker 2.9 lee los favoritos de xfconf")
        for value in favorites.findall("value"):
            name = value.get("value")
            self.assertIn(name, DESKTOP_PACKAGE, f"[debian-xfce-favorites] {name}")
            if DESKTOP_PACKAGE[name]:
                self.assertIn(DESKTOP_PACKAGE[name], pkgs, f"[debian-xfce-favorites] {name}")

    def test_no_arch_only_programs(self):
        arch_only = ("churros-settings", "churros-control-center", "churros-welcome",
                     "churros-tour", "bazaar", "pamixer", "picom", "churros-apply-wallpaper")
        for path in (ROOT / "rootfs").rglob("*"):
            if path.is_file() and path.suffix in {".xml", ".desktop", ".rc", ".conf", ".ini", ""}:
                text = path.read_text(errors="ignore")
                for name in arch_only:
                    self.assertNotIn(name, text, f"[debian-xfce-arch-only] {name} en {path.name}")


class DebianXfceKeysTest(unittest.TestCase):
    """Volumen y brillo los gestionan el plugin pulseaudio y el power manager."""

    def test_volume_and_brightness_keys_not_duplicated(self):
        custom = prop(channel("xfce4-keyboard-shortcuts"), "commands/custom")
        keys = [p.get("name") for p in custom.findall("property")]
        for key in keys:
            self.assertNotRegex(key, r"^XF86(Audio|MonBrightness)", f"[debian-xfce-keys] {key}")
        pulse = prop(channel("xfce4-panel"), "plugins/plugin-6")
        self.assertEqual(pulse.get("value"), "pulseaudio")
        self.assertEqual(prop(pulse, "enable-keyboard-shortcuts").get("value"), "true", "[debian-xfce-keys]")
        pm = prop(channel("xfce4-power-manager"), "xfce4-power-manager/handle-brightness-keys")
        self.assertEqual(pm.get("value"), "true", "[debian-xfce-keys]")


class DebianXfceLoginTest(unittest.TestCase):
    def test_lightdm_dropin(self):
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(ROOT / "rootfs/etc/lightdm/lightdm.conf.d/50-churros.conf")
        seat = cfg["Seat:*"]
        self.assertEqual(seat["user-session"], "xfce", "[debian-xfce-lightdm]")
        self.assertEqual(seat["greeter-session"], "lightdm-gtk-greeter", "[debian-xfce-lightdm]")
        # El autologin es de live-config (Live) y de Calamares (instalado).
        self.assertNotIn("autologin-user", seat, "[debian-xfce-lightdm] autologin fijo en el sistema instalado")
        self.assertTrue({"lightdm", "lightdm-gtk-greeter", "xfce4-session"} <= packages())

    def test_install_guards_live_autologin(self):
        install = (ROOT / "install-in-chroot.sh").read_text()
        self.assertIn("#.*autologin-user=", install, "[debian-xfce-lightdm]")
        self.assertIn("systemctl enable lightdm.service", install)
        guard = re.search(r"\^Purg \(([^)]*)\)", install).group(1).split("|")
        for pkg in ("calamares", "lightdm", "xfce4-session", "live-boot"):
            self.assertIn(pkg, guard, f"[debian-xfce-purge-guard] {pkg}")

    def test_polkit_agent_autostart(self):
        entry = configparser.ConfigParser(interpolation=None)
        entry.read(ROOT / "rootfs/etc/xdg/autostart/churros-polkit-mate.desktop")
        desk = entry["Desktop Entry"]
        self.assertEqual(desk["Exec"], "/usr/libexec/polkit-mate-authentication-agent-1", "[debian-xfce-polkit]")
        self.assertIn("XFCE", desk["OnlyShowIn"])
        self.assertIn("mate-polkit", packages(), "[debian-xfce-polkit]")
        self.assertIn("polkitd", packages(), "[debian-xfce-polkit]")


class DebianXfceWallpaperTest(unittest.TestCase):
    def test_wallpaper_set_per_output_once(self):
        desktop = (XFCONF / "xfce4-desktop.xml").read_text()
        self.assertNotIn("last-image", desktop, "[debian-xfce-wallpaper] monitor fijo en el skel")
        script = (ROOT / "rootfs/usr/local/bin/churros-xfce-wallpaper").read_text()
        self.assertIn("-n -t", script, "[debian-xfce-wallpaper] hay que crear la propiedad")
        self.assertIn('[ -e "$MARK" ] && exit 0', script, "[debian-xfce-wallpaper] no pisar el fondo del usuario")
        self.assertIn("/usr/share/churros/wallpapers/default.png", script)
        install = (ROOT / "install-in-chroot.sh").read_text()
        self.assertIn("chmod 0755 /usr/local/bin/churros-xfce-wallpaper", install, "[debian-xfce-wallpaper]")


class DebianXfceEmojiTest(unittest.TestCase):
    def test_symbola_not_shipped(self):
        self.assertNotIn("fonts-symbola", packages(), "[debian-xfce-emoji]")
        purge = (ROOT / "purge.txt").read_text().split()
        self.assertIn("fonts-symbola", purge, "[debian-xfce-emoji]")


if __name__ == "__main__":
    unittest.main()
