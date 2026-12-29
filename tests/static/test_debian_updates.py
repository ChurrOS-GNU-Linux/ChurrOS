"""Actualizaciones de ChurrOS 2.0 (Debian): docs/actualizaciones-debian.md.

- package-update-indicator avisa en la bandeja (waybar en niri, el panel en
  XFCE) y abre gpk-update-viewer; instalar pide la contraseña (PackageKit).
  Nada se instala solo.
- /etc/apt/apt.conf.d/80churros-snapshot llama a churros-apt-snapshot antes
  de cada cambio de paquetes: snapshot btrfs de la raíz, nunca en un chroot,
  y sin snapshot en btrfs no se instala nada.
- install-in-chroot.sh escribe /etc/churros-version y /etc/churros-edition.
"""
import datetime
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
UPDATES = ROOT / "debian/updates/rootfs"
SNAPSHOT = UPDATES / "usr/local/sbin/churros-apt-snapshot"
APT_CONF = UPDATES / "etc/apt/apt.conf.d/80churros-snapshot"
EDITIONS = ("niri", "xfce")
PACKAGES = ("packagekit", "package-update-indicator", "gnome-package-updater")


def stamp(seconds_ago: int) -> str:
    when = datetime.datetime.now() - datetime.timedelta(seconds=seconds_ago)
    return when.strftime("apt-%Y%m%d-%H%M%S")


class AptSnapshot(unittest.TestCase):
    """[debian-snapshot] churros-apt-snapshot con btrfs, findmnt y mount falsos."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="churros-apt-snapshot-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.top = self.tmp / "top"
        (self.top / "@debian").mkdir(parents=True)
        (self.top / "@snapshots").mkdir()
        self.log = self.tmp / "log"

    def run_main(self, fstype="btrfs", chroot=False, snapshot_ok=True):
        script = f'''
TOP="$1"; LOG="$2"
ischroot() {{ {"return 0" if chroot else "return 1"}; }}
systemd-detect-virt() {{ return 1; }}
findmnt() {{
    case "$*" in
        "-no FSTYPE /") echo {fstype} ;;
        "-no FSROOT /") echo /@debian ;;
        "-no SOURCE /") echo "/dev/vda3[/@debian]" ;;
    esac
}}
mountpoint() {{ return 0; }}
umount() {{ :; }}
btrfs() {{
    echo "btrfs $*" >> "$LOG"
    case "$1 $2" in
        "subvolume snapshot") {"mkdir -p \"$5\"" if snapshot_ok else "return 1"} ;;
        "subvolume create") mkdir -p "$3" ;;
        "subvolume delete") rm -rf "$3" ;;
    esac
}}
main
'''
        return subprocess.run(["bash", "-c", f'source "$1"; shift\n{script}', "prueba", str(SNAPSHOT),
                               str(self.top), str(self.log)], capture_output=True, text=True)

    def calls(self) -> str:
        return self.log.read_text() if self.log.exists() else ""

    def snapshots(self) -> list[str]:
        return sorted(p.name for p in (self.top / "@snapshots").iterdir())

    def test_btrfs_root_gets_a_read_only_snapshot(self):
        result = self.run_main()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(self.calls(), rf"btrfs subvolume snapshot -r {self.top}/@debian {self.top}/@snapshots/apt-\d{{8}}-\d{{6}}")
        self.assertEqual(len(self.snapshots()), 1)

    def test_nothing_inside_a_chroot(self):
        result = self.run_main(chroot=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls(), "", "[debian-snapshot] dentro de Cubic tocaría la raíz del equipo que construye")

    def test_nothing_without_btrfs(self):
        result = self.run_main(fstype="ext4")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls(), "")

    def test_failed_snapshot_stops_apt(self):
        result = self.run_main(snapshot_ok=False)
        self.assertNotEqual(result.returncode, 0, "[debian-snapshot] instala sin snapshot en btrfs")
        self.assertIn("no se instala nada", result.stderr)

    def test_keeps_the_five_newest_and_leaves_others(self):
        for seconds in (9000, 8000, 7000, 6000, 5000, 4000):
            (self.top / "@snapshots" / stamp(seconds)).mkdir()
        (self.top / "@snapshots" / "20261228-153843").mkdir()  # de ChurrOS 1.x (Arch)
        result = self.run_main()
        self.assertEqual(result.returncode, 0, result.stderr)
        names = self.snapshots()
        self.assertIn("20261228-153843", names, "[debian-snapshot] borra snapshots que no son suyos")
        self.assertEqual(len([n for n in names if n.startswith("apt-")]), 5)
        self.assertNotIn(stamp(9000), names)

    def test_one_snapshot_per_apt_run(self):
        (self.top / "@snapshots" / stamp(10)).mkdir()
        result = self.run_main()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("snapshot", self.calls(), "apt llama a dpkg varias veces: un snapshot basta")


class Wiring(unittest.TestCase):
    """Lo que hace falta en la ISO para que el sistema se actualice."""

    def test_apt_calls_the_snapshot(self):
        conf = APT_CONF.read_text()
        self.assertIn('DPkg::Pre-Invoke { "/usr/local/sbin/churros-apt-snapshot"; };', conf,
                      "[debian-actualizaciones] apt no hace snapshot antes de instalar")

    def test_both_editions_install_the_updater(self):
        for edition in EDITIONS:
            with self.subTest(edition=edition):
                packages = (ROOT / f"debian/{edition}/packages.txt").read_text().split()
                for package in PACKAGES:
                    self.assertIn(package, packages, f"[debian-actualizaciones] {edition} sin {package}")
                stage = (ROOT / f"debian/{edition}/stage-into-cubic.sh").read_text()
                self.assertIn('cp -r "$REPO/debian/updates/rootfs" "$DEST/updates-rootfs"', stage)
                install = (ROOT / f"debian/{edition}/install-in-chroot.sh").read_text()
                self.assertIn('cp -r --no-preserve=ownership "$HERE/updates-rootfs/." /', install)
                self.assertIn("chmod 0755 /usr/local/sbin/churros-apt-snapshot", install)
                self.assertIn(f"printf '{edition}\\n' > /etc/churros-edition", install)
                self.assertIn('> /etc/churros-version', install)
                self.assertIn("apt-get purge -y unattended-upgrades", install, "nada se instala solo")
                # Antes de la comprobación de permisos, que mira también estos ficheros.
                self.assertLess(install.index("updates-rootfs"), install.index("check-system-permissions.sh"))

    def test_niri_starts_the_indicator(self):
        kdl = (ROOT / "debian/niri/rootfs/etc/skel/.config/niri/config.kdl").read_text()
        self.assertIn('spawn-at-startup "package-update-indicator"', kdl,
                      "[debian-actualizaciones] niri no lanza el aviso de actualizaciones")
        waybar = (ROOT / "debian/niri/rootfs/etc/skel/.config/waybar/config.jsonc").read_text()
        self.assertIn('"tray"', waybar, "sin bandeja en waybar el aviso no se ve")

    def test_xfce_autostart_is_not_hidden(self):
        # En XFCE lo arranca /etc/xdg/autostart (del paquete).
        hidden = (ROOT / "debian/xfce/hidden-apps.txt").read_text().split()
        self.assertFalse([h for h in hidden if "package-update-indicator" in h or "PackageUpdater" in h])

    def test_snapshot_tool_is_installed(self):
        for edition in EDITIONS:
            packages = (ROOT / f"debian/{edition}/packages.txt").read_text().split()
            self.assertIn("btrfs-progs", packages, f"[debian-btrfs] {edition}: churros-apt-snapshot llama a btrfs")

    def test_version_comes_from_the_branding(self):
        branding = (ROOT / "debian/calamares-branding/branding.desc").read_text()
        self.assertRegex(branding, r'(?m)^ *version: *"\d+(\.\d+)+"$')
        script = subprocess.run(
            ["bash", "-c", r"""sed -n 's/^ *version: *"\(.*\)"$/\1/p' "$1" """, "x",
             str(ROOT / "debian/calamares-branding/branding.desc")],
            capture_output=True, text=True).stdout.strip()
        self.assertRegex(script, r"^\d+(\.\d+)+$", "la orden de install-in-chroot no saca la versión")


class InstallsOnBtrfs(unittest.TestCase):
    """[debian-btrfs] Calamares instala en btrfs por defecto (/ en @, /home en @home).

    La base Debian no trae partition.conf y Calamares usaba ext4: ahí
    churros-apt-snapshot no hace nada y una actualización no tiene vuelta atrás.
    """

    MODULES = ROOT / "debian/calamares-modules"

    def load(self, name):
        try:
            import yaml
        except ImportError:  # pragma: no cover - CHURROS_STRICT lo marca como fallo
            self.skipTest("PyYAML no disponible")
        return yaml.safe_load((self.MODULES / name).read_text())

    def test_partition_defaults_to_btrfs(self):
        conf = self.load("partition.conf")
        self.assertEqual(conf["defaultFileSystemType"], "btrfs", "[debian-btrfs] Calamares instala en ext4")
        self.assertIn("btrfs", conf["availableFileSystemTypes"])
        self.assertEqual(conf["efiSystemPartition"], "/boot/efi")

    def test_root_and_home_in_their_own_subvolumes(self):
        conf = self.load("mount.conf")
        subvolumes = {s["mountPoint"]: s["subvolume"] for s in conf["btrfsSubvolumes"]}
        self.assertEqual(subvolumes, {"/": "/@", "/home": "/@home"},
                         "[debian-btrfs] el snapshot de la raíz se llevaría /home")
        # El mount.conf entero sustituye al de calamares-settings-debian: no
        # se puede perder ningún montaje del chroot de instalación.
        mounts = {m["mountPoint"] for m in conf["extraMounts"]}
        self.assertEqual(mounts, {"/proc", "/sys", "/dev", "/run", "/run/udev",
                                  "/sys/firmware/efi/efivars", "/dev/pts"})

    def test_both_editions_install_the_modules(self):
        for edition in EDITIONS:
            with self.subTest(edition=edition):
                stage = (ROOT / f"debian/{edition}/stage-into-cubic.sh").read_text()
                self.assertIn('install -m0644 "$REPO"/debian/calamares-modules/*.conf "$DEST/calamares-modules/"',
                              stage, f"[debian-btrfs] {edition} no copia partition.conf/mount.conf")
                install = (ROOT / f"debian/{edition}/install-in-chroot.sh").read_text()
                self.assertIn('install -m0644 "$HERE"/calamares-modules/partition.conf '
                              '"$HERE"/calamares-modules/mount.conf /etc/calamares/modules/',
                              install, f"[debian-btrfs] {edition} no instala partition.conf/mount.conf")


if __name__ == "__main__":
    unittest.main()
