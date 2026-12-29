"""Migración de ChurrOS 1.x (Arch) a 2.0 (Debian): docs/migracion-arch-debian.md.

Lo que corre como root se prueba en un árbol falso, cargando las funciones
con `source` (main no se ejecuta) y sustituyendo por funciones de bash las
órdenes que tocarían el equipo (findmnt, btrfs, grub-install...):

- churros-update-utils: manifiesto firmado y estricto (sin caer a niri),
  requisitos del equipo, usuarios con su UID y su contraseña, fstab, ajustes
  del equipo, entrada de GRUB de un solo arranque y órdenes admitidas;
- churros-migration-firstboot (Debian): confirma solo si instala su GRUB,
  guarda el escritorio de Arch en ~/.arch-old y marca la migración;
- la regla polkit admite migrate y migrate-cancel por argv exacto;
- upload-release.py no sube una migración que no cuadre con su manifiesto.

La prueba con btrfs, GRUB y QEMU reales está en el documento.
"""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
UPDATE_UTILS = ROOT / "archiso/airootfs/usr/bin/churros-update-utils"
FIRSTBOOT = ROOT / "debian/migration/rootfs/usr/lib/churros/churros-migration-firstboot"
UNIT = ROOT / "debian/migration/rootfs/usr/lib/systemd/system/churros-migration-firstboot.service"
BUILD = ROOT / "debian/migration/build-migration-release.sh"
RULES = ROOT / "archiso/airootfs/etc/polkit-1/rules.d/50-churros-store.rules"
SETTINGS = ROOT / "rust/preferences/src/services/update.rs"
DOC = ROOT / "docs/migracion-arch-debian.md"

HAS_MINISIGN = shutil.which("minisign") is not None
STRICT = os.environ.get("CHURROS_STRICT") == "1"
SHA = "a" * 64


def bash(script: str, *args, env=None, source=UPDATE_UTILS) -> subprocess.CompletedProcess:
    """`script` con las funciones de SOURCE cargadas; args son $1, $2..."""
    return subprocess.run(
        ["bash", "-c", f'source "$1"; shift\n{script}', "prueba", str(source), *map(str, args)],
        capture_output=True, text=True, env=env,
    )


def manifest(**overrides) -> dict:
    data = {
        "schema": 1,
        "arch": "x86_64",
        "from": {"min": "1.6", "max": "1.99"},
        "to": "2.0",
        "date": "2027-01-01",
        "editions": {"niri": {"file": "churros-rootfs-niri-2.0-x86_64.tar.zst", "sha256": SHA, "size": 3000}},
        "min_free_mb": 12000,
    }
    data.update(overrides)
    return data


class ManifestIsStrict(unittest.TestCase):
    """[migracion-manifiesto] solo lo que el manifiesto ofrece a esta edición y versión."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="churros-migracion-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def parse(self, data, edition="niri", installed="1.6", arch="x86_64"):
        path = self.tmp / "migration.json"
        path.write_text(json.dumps(data) if isinstance(data, dict) else data)
        return bash('parse_migration_manifest "$1" "$2" "$3" "$4"', path, edition, installed, arch)

    def test_valid_manifest(self):
        result = self.parse(manifest())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), f"2.0|churros-rootfs-niri-2.0-x86_64.tar.zst|{SHA}|3000|12000")

    def test_another_edition_does_not_fall_back_to_niri(self):
        for edition in ("xfce", "server", "pi"):
            with self.subTest(edition=edition):
                result = self.parse(manifest(), edition=edition)
                self.assertEqual(result.returncode, 3, "[migracion-manifiesto] una edición sin entrada recibe niri")
                self.assertIn("edición", result.stderr)

    def test_version_outside_range_is_not_offered(self):
        for installed in ("1.5.7", "2.0", "1.100"):
            with self.subTest(installed=installed):
                self.assertEqual(self.parse(manifest(), installed=installed).returncode, 3)
        self.assertEqual(self.parse(manifest(), installed="1.6.3").returncode, 0)
        self.assertEqual(self.parse(manifest(), installed="").returncode, 3)

    def test_malformed_manifests_fail(self):
        cases = {
            "otra arquitectura": manifest(arch="aarch64"),
            "sin esquema": {k: v for k, v in manifest().items() if k != "schema"},
            "esquema futuro": manifest(schema=2),
            "ruta en el fichero": manifest(editions={"niri": {"file": "../../etc/shadow.tar.zst", "sha256": SHA, "size": 1}}),
            "sha corto": manifest(editions={"niri": {"file": "x.tar.zst", "sha256": "abc", "size": 1}}),
            "sin tamaño": manifest(editions={"niri": {"file": "x.tar.zst", "sha256": SHA}}),
            "destino raro": manifest(to="2.0; rm -rf /"),
            "espacio no numérico": manifest(min_free_mb="mucho"),
            "updates.json": {"version": "1.7", "arch": "x86_64", "file": "x.tar.zst", "sha256": SHA},
            "ilegible": "{",
        }
        for name, data in cases.items():
            with self.subTest(caso=name):
                self.assertEqual(self.parse(data).returncode, 1, name)


@unittest.skipUnless(HAS_MINISIGN or STRICT, "falta minisign")
class ManifestSignature(unittest.TestCase):
    """[migracion-firma] firma de la clave de releases y comentario de migración."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="churros-migracion-firma-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.pub, self.key = self.tmp / "e2e.pub", self.tmp / "e2e.key"
        subprocess.run(["minisign", "-G", "-W", "-f", "-p", self.pub, "-s", self.key],
                       check=True, capture_output=True)
        self.served = self.tmp / "servidor"
        self.served.mkdir()

    def publish(self, comment: str, data=None):
        path = self.served / "migration.json"
        path.write_text(json.dumps(data or manifest()))
        subprocess.run(["minisign", "-S", "-s", self.key, "-t", comment, "-m", path,
                        "-x", self.served / "migration.json.minisig"], check=True, capture_output=True)

    def fetch(self):
        served = self.served
        return bash(f'''
PUBKEY="$1"
download() {{ cp "{served}/${{2##*/}}" "$1"; }}
http_code() {{ if [ -f "{served}/${{2##*/}}" ]; then cp "{served}/${{2##*/}}" "$1"; echo 200; else echo 404; fi; }}
fetch_migration_manifest "$2" && echo "rc=0" || echo "rc=$?"
''', self.pub, self.tmp / "descargado.json")

    def test_signed_migration_manifest_is_accepted(self):
        self.publish("ChurrOS migration manifest")
        result = self.fetch()
        self.assertIn("rc=0", result.stdout, result.stderr)

    def test_updates_signature_is_not_a_migration(self):
        self.publish("ChurrOS updates 1.7")
        result = self.fetch()
        self.assertNotEqual(result.returncode, 0, "[migracion-firma] una firma de updates.json pasa: no como manifiesto de migración")
        self.assertIn("no como manifiesto de migración", result.stderr)

    def test_tampered_manifest_is_rejected(self):
        self.publish("ChurrOS migration manifest")
        (self.served / "migration.json").write_text(json.dumps(manifest(to="9.9")))
        result = self.fetch()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("firma minisign inválida", result.stderr)

    def test_no_manifest_on_the_server_is_not_an_error(self):
        result = self.fetch()
        self.assertIn("rc=4", result.stdout, result.stderr)


class Blockers(unittest.TestCase):
    """[migracion-requisitos] lo que impide migrar en el sitio se dice, no se intenta."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="churros-migracion-req-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "efi").mkdir()
        self.power = self.tmp / "power"
        self.power.mkdir()

    def blockers(self, fs="btrfs", root="/@", home="/@home", home_uuid="u1", source="/dev/vda2[/@]",
                 esp="vfat", efi=True, free=50000, battery=None, ac=None):
        if not efi:
            shutil.rmtree(self.tmp / "efi")
        if battery is not None:
            (self.power / "BAT0").mkdir()
            (self.power / "BAT0/type").write_text("Battery\n")
            (self.power / "BAT0/capacity").write_text(f"{battery}\n")
        if ac is not None:
            (self.power / "AC").mkdir()
            (self.power / "AC/type").write_text("Mains\n")
            (self.power / "AC/online").write_text(f"{ac}\n")
        return bash(f'''
LIVE_MARKER="$1/no-live"; EFI_FIRMWARE_DIR="$1/efi"; POWER_DIR="$1/power"; ESP_DIR=/boot/efi
findmnt() {{
    case "$*" in
        "-no FSTYPE /") echo {fs} ;;
        "-no FSROOT /") echo {root} ;;
        "-no FSROOT /home") echo {home} ;;
        "-no UUID /") echo u1 ;;
        "-no UUID /home") echo {home_uuid} ;;
        "-no SOURCE /") echo "{source}" ;;
        "-no FSTYPE /boot/efi") echo {esp} ;;
    esac
}}
df() {{ printf 'Filesystem 1M-blocks Used Available\\n/dev/vda2 100000 1 {free}\\n'; }}
migration_blockers 12000
''', self.tmp)

    def test_standard_install_has_no_blockers(self):
        result = self.blockers()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "", "[migracion-requisitos] una instalación normal no se puede migrar")

    def test_each_problem_is_reported(self):
        cases = {
            "btrfs": dict(fs="ext4"),
            "subvolumen @": dict(root="/"),
            "@home": dict(home="/"),
            "mismo sistema": dict(home_uuid="u2"),
            "cifrado": dict(source="/dev/mapper/luks-1[/@]"),
            "BIOS": dict(efi=False),
            "partición EFI": dict(esp=""),
            "MB libres": dict(free=100),
            "cargador": dict(battery=20),
        }
        for needle, kwargs in cases.items():
            with self.subTest(needle=needle):
                self.setUp()
                result = self.blockers(**kwargs)
                self.assertIn(needle, result.stdout, f"[migracion-requisitos] {kwargs} no bloquea")

    def test_low_battery_on_ac_is_fine(self):
        self.assertEqual(self.blockers(battery=10, ac=1).stdout, "")


class Identity(unittest.TestCase):
    """[migracion-usuarios] mismo UID, misma contraseña, wheel -> sudo; un conflicto no escribe nada."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="churros-migracion-id-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.arch, self.deb = self.tmp / "arch", self.tmp / "debian"
        for root in (self.arch, self.deb):
            (root / "etc").mkdir(parents=True)
            (root / "bin").mkdir()
            (root / "bin/bash").write_text("")
        (self.arch / "etc/passwd").write_text(
            "root:x:0:0::/root:/bin/bash\n"
            "ana:x:1000:1000:Ana:/home/ana:/usr/bin/zsh\n"
            "beto:x:1001:984::/home/beto:/bin/bash\n"
            "nobody:x:65534:65534::/:/usr/bin/nologin\n")
        (self.arch / "etc/shadow").write_text(
            "root:!:1::::::\nana:$y$j9T$hashana:19000:0:99999:7:::\nbeto:$6$hashbeto:19000::::::\n")
        (self.arch / "etc/group").write_text(
            "root:x:0:root\nwheel:x:998:ana\nusers:x:984:ana\naudio:x:995:ana,beto\nstorage:x:990:ana\n"
            "ana:x:1000:\n")
        (self.deb / "etc/passwd").write_text("root:x:0:0:root:/root:/bin/bash\n_greetd:x:991:991::/var/lib/greetd:/usr/sbin/nologin\n")
        (self.deb / "etc/shadow").write_text("root:*:20000:0:99999:7:::\n_greetd:!:20000::::::\n")
        (self.deb / "etc/group").write_text("root:x:0:\nsudo:x:27:\naudio:x:29:\nusers:x:100:\n_greetd:x:991:\n")
        (self.deb / "etc/gshadow").write_text("root:*::\nsudo:*::\naudio:*::\nusers:*::\n_greetd:!::\n")
        for name in ("shadow", "gshadow"):
            (self.deb / "etc" / name).chmod(0o640)

    def merge(self):
        return bash('merge_identity "$1" "$2"', self.arch, self.deb)

    def table(self, name):
        return {row.split(":")[0]: row.split(":") for row in (self.deb / "etc" / name).read_text().splitlines()}

    def test_users_keep_uid_password_and_admin(self):
        result = self.merge()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(), ["ana:1000:1000:/home/ana", "beto:1001:100:/home/beto"])
        passwd, shadow, group = self.table("passwd"), self.table("shadow"), self.table("group")
        self.assertEqual(passwd["ana"][2:4], ["1000", "1000"])
        self.assertEqual(passwd["ana"][6], "/bin/bash", "un shell que Debian no tiene deja la cuenta sin login")
        self.assertEqual(passwd["beto"][3], "100", "users de Arch (984) pasa al users de Debian")
        self.assertEqual(shadow["ana"][1], "$y$j9T$hashana", "[migracion-usuarios] la contraseña cambia")
        self.assertEqual(group["ana"][2], "1000")
        self.assertIn("ana", group["sudo"][3].split(","), "[migracion-usuarios] wheel no pasa a sudo")
        self.assertEqual(group["audio"][3], "ana,beto")
        self.assertNotIn("storage", group, "un grupo que Debian no tiene no se crea")
        self.assertIn("ana", self.table("gshadow")["sudo"][3])
        self.assertEqual((self.deb / "etc/shadow").stat().st_mode & 0o777, 0o640)

    def test_build_reads_arch_from_the_real_root(self):
        # Con ARCH_ROOT=/ (el valor real), "${ARCH_ROOT%/}" deja una cadena
        # vacía y python leería etc/passwd relativo al directorio actual.
        script = UPDATE_UTILS.read_text()
        self.assertIn('merge_identity "$ARCH_ROOT" "$target"', script)
        self.assertIn("ARCH_ROOT=/\n", script)

    def test_conflict_writes_nothing(self):
        before = (self.deb / "etc/passwd").read_text()
        (self.deb / "etc/passwd").write_text(before + "intruso:x:1000:1000::/home/i:/bin/bash\n")
        before = (self.deb / "etc/passwd").read_text()
        result = self.merge()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.deb / "etc/passwd").read_text(), before)
        self.assertEqual(self.table("shadow").get("ana"), None)


class SystemFiles(unittest.TestCase):
    """[migracion-sistema] fstab, red, idioma, teclado y la entrada de vuelta a Arch."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="churros-migracion-sys-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.arch, self.deb = self.tmp / "arch", self.tmp / "debian"
        (self.arch / "etc/NetworkManager/system-connections").mkdir(parents=True)
        (self.arch / "etc/NetworkManager/system-connections/Casa.nmconnection").write_text("psk=secreto\n")
        (self.arch / "etc/X11/xorg.conf.d").mkdir(parents=True)
        (self.arch / "etc/X11/xorg.conf.d/00-keyboard.conf").write_text(
            'Section "InputClass"\n        Option "XkbLayout" "latam"\n        Option "XkbModel" "pc105"\nEndSection\n')
        (self.arch / "etc/locale.conf").write_text("LANG=es_MX.UTF-8\n")
        (self.arch / "etc/hostname").write_text("portatil\n")
        (self.arch / "etc/machine-id").write_text("0123456789abcdef0123456789abcdef\n")
        (self.arch / "etc/localtime").symlink_to("../usr/share/zoneinfo/America/Mexico_City")
        (self.arch / "etc/fstab").write_text(
            "# fstab de Calamares\n"
            "UUID=u1 / btrfs subvol=/@,noatime,compress=zstd:1 0 0\n"
            "UUID=u1 /home btrfs subvol=/@home,noatime,compress=zstd:1 0 0\n"
            "UUID=u1 /var/cache btrfs subvol=/@cache,noatime 0 0\n"
            "UUID=EF12 /boot/efi vfat defaults,umask=0077 0 2\n"
            "UUID=u1 /swap btrfs subvol=/@swap,defaults 0 0\n"
            "/swap/swapfile swap swap defaults 0 0\n")
        (self.arch / "boot").mkdir()
        for name in ("vmlinuz-linux", "initramfs-linux.img", "intel-ucode.img"):
            (self.arch / "boot" / name).write_text("")
        (self.deb / "etc/default").mkdir(parents=True)
        (self.deb / "etc/locale.gen").write_text("# en_US.UTF-8 UTF-8\n")
        (self.deb / "usr/share/zoneinfo/America").mkdir(parents=True)
        (self.deb / "usr/share/zoneinfo/America/Mexico_City").write_text("")

    def run_fn(self, call):
        return bash(f'ARCH_ROOT="$1"; {call}', self.arch, self.deb)

    def test_fstab_keeps_only_esp_and_swap(self):
        result = self.run_fn('write_fstab "$2" u1')
        self.assertEqual(result.returncode, 0, result.stderr)
        fstab = (self.deb / "etc/fstab").read_text()
        self.assertIn("UUID=u1 / btrfs subvol=/@debian,", fstab, "[migracion-sistema] / no apunta a @debian")
        self.assertIn("UUID=u1 /home btrfs subvol=/@home,", fstab)
        self.assertIn("UUID=EF12 /boot/efi vfat", fstab)
        self.assertIn("/swap/swapfile swap swap", fstab)
        self.assertIn("subvol=/@swap", fstab)
        self.assertNotIn("@cache", fstab, "un subvolumen de Arch no se monta en Debian")
        self.assertNotIn("subvol=/@,", fstab)

    def test_network_language_keyboard_and_clock(self):
        result = self.run_fn('copy_system_settings "$2"')
        self.assertEqual(result.returncode, 0, result.stderr)
        wifi = self.deb / "etc/NetworkManager/system-connections/Casa.nmconnection"
        self.assertTrue(wifi.is_file(), "[migracion-sistema] se pierde el Wi-Fi")
        self.assertEqual(wifi.read_text(), "psk=secreto\n", "[migracion-sistema] se pierde el Wi-Fi")
        self.assertEqual((self.deb / "etc/default/locale").read_text(), "LANG=es_MX.UTF-8\n")
        self.assertIn("es_MX.UTF-8 UTF-8", (self.deb / "etc/locale.gen").read_text())
        keyboard = (self.deb / "etc/default/keyboard").read_text()
        self.assertIn('XKBLAYOUT="latam"', keyboard)
        self.assertIn('XKBMODEL="pc105"', keyboard)
        self.assertEqual(os.readlink(self.deb / "etc/localtime"), "/usr/share/zoneinfo/America/Mexico_City")
        self.assertEqual((self.deb / "etc/hostname").read_text(), "portatil\n")
        self.assertEqual((self.deb / "etc/machine-id").read_text(), "0123456789abcdef0123456789abcdef\n")

    def test_arch_entry_boots_the_old_root(self):
        result = self.run_fn("arch_grub_entry u1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("linux /@/boot/vmlinuz-linux root=UUID=u1 rw rootflags=subvol=@", result.stdout)
        self.assertIn("initrd /@/boot/intel-ucode.img /@/boot/initramfs-linux.img", result.stdout)
        script = self.tmp / "41_churros_arch"
        script.write_text(result.stdout)
        out = subprocess.run(["sh", str(script)], capture_output=True, text=True).stdout
        self.assertTrue(out.startswith("menuentry 'ChurrOS 1.x (Arch"), "grub-mkconfig recibiría basura")


class OneShotBoot(unittest.TestCase):
    """[migracion-arranque] Debian arranca una vez; lo del usuario en custom.cfg se respeta."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="churros-migracion-grub-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "grub").mkdir()
        (self.tmp / "esp").mkdir()
        self.cfg = self.tmp / "grub/custom.cfg"

    def run_fn(self, call):
        return bash(f'''
GRUB_DIR="$1/grub"; ESP_DIR="$1/esp"
grub-editenv() {{ echo "$2" >> "$1"; }}
{call}''', self.tmp)

    def test_block_is_one_shot_and_removable(self):
        self.cfg.write_text("menuentry 'Mío' {\n}\n")
        result = self.run_fn("install_grub_oneshot u1 EF12 vmlinuz-6.12 initrd.img-6.12")
        self.assertEqual(result.returncode, 0, result.stderr)
        cfg = self.cfg.read_text()
        self.assertIn("menuentry 'Mío'", cfg)
        block = cfg[cfg.index("### BEGIN churros-migracion"):]
        # GRUB no escribe en btrfs: el contador vive en la ESP (FAT).
        self.assertIn("search --no-floppy --fs-uuid --set=churros_esp EF12", block)
        self.assertIn('set churros_try=0\n\t\t\tsave_env -f ($churros_esp)/churros-migracion.env churros_try\n\t\t\tset default="churros-debian"',
                      block, "[migracion-arranque] Debian quedaría como arranque fijo")
        self.assertIn("linux /@debian/boot/vmlinuz-6.12 root=UUID=u1 rootflags=subvol=@debian rw", block)
        self.assertIn("initrd /@debian/boot/initrd.img-6.12", block)
        self.assertEqual((self.tmp / "esp/churros-migracion.env").read_text(), "create\nset\n")
        again = self.run_fn("install_grub_oneshot u1 EF12 k i")
        self.assertEqual(again.returncode, 0)
        self.assertEqual(self.cfg.read_text().count("### BEGIN churros-migracion"), 1)
        self.assertEqual(self.run_fn('strip_custom_block "$GRUB_DIR/custom.cfg"').returncode, 0)
        self.assertEqual(self.cfg.read_text(), "menuentry 'Mío' {\n}\n")
        self.cfg.write_text("\n")
        self.run_fn("install_grub_oneshot u1 EF12 k i")
        self.run_fn('strip_custom_block "$GRUB_DIR/custom.cfg"')
        self.assertFalse(self.cfg.exists(), "un custom.cfg que solo era nuestro se queda")


class Commands(unittest.TestCase):
    """[migracion-ordenes] solo las tres órdenes; las que escriben, solo como root."""

    def test_unknown_arguments_are_rejected(self):
        for args in (["--help"], ["https://evil.example/"], ["migrate", "extra"], ["migrate-check", "x"]):
            with self.subTest(args=args):
                result = subprocess.run(["bash", str(UPDATE_UTILS), *args], capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("argumentos no válidos", result.stderr)

    @unittest.skipIf(os.geteuid() == 0, "como root sí se ejecutaría")
    def test_writing_commands_need_root(self):
        for cmd in ("migrate", "migrate-cancel"):
            with self.subTest(cmd=cmd):
                result = subprocess.run(["bash", str(UPDATE_UTILS), cmd], capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("root", result.stderr)

    def test_polkit_rule_matches_exact_argv(self):
        rules = RULES.read_text()
        self.assertIn("[/^migrate$/, ADMIN_KEEP]", rules)
        self.assertIn("[/^migrate-cancel$/, ADMIN_KEEP]", rules)
        self.assertNotIn("migrate-check$/", rules, "migrate-check solo lee: no necesita root")
        settings = SETTINGS.read_text()
        self.assertIn('"/usr/bin/churros-update-utils", "migrate-check"]', settings)
        self.assertNotIn('"churros-pkexec", "/usr/bin/churros-update-utils", "migrate-check"', settings)

    def test_state_is_readable_by_settings(self):
        # Ajustes ejecuta migrate-check como el usuario y el primer arranque
        # copia la lista de paquetes como cada usuario: con 0700 ninguno ve nada.
        tmp = Path(tempfile.mkdtemp(prefix="churros-migracion-estado-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        state = tmp / "migration"
        result = bash('MIGRATION_DIR="$1"; set_migration_state preparada', state)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(state.stat().st_mode & 0o777, 0o755, "[migracion-estado] el usuario no puede leer el estado")
        self.assertEqual((state / "estado").stat().st_mode & 0o777, 0o644)
        script = UPDATE_UTILS.read_text()
        self.assertIn('state_dir "$target/var/lib/churros/migration"', script)
        self.assertNotIn('chmod 0700 -- "$MIGRATION_DIR"', script)

    def test_check_reports_prepared_without_network(self):
        tmp = Path(tempfile.mkdtemp(prefix="churros-migracion-check-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "estado").write_text("preparada\n")
        (tmp / "destino").write_text("2.0\n")
        result = bash('MIGRATION_DIR="$1"; download() { echo red >&2; return 1; }; cmd_migrate_check', tmp)
        self.assertEqual((result.returncode, result.stdout), (0, "PREPARADA 2.0\n"), result.stderr)
        (tmp / "estado").write_text("completada\n")
        result = bash('MIGRATION_DIR="$1"; cmd_migrate_check', tmp)
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stdout.startswith("NO_DISPONIBLE"))


class FirstBoot(unittest.TestCase):
    """[migracion-primer-arranque] confirma solo con el GRUB de Debian instalado."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="churros-migracion-fb-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "root"
        state = self.root / "var/lib/churros/migration"
        state.mkdir(parents=True)
        (self.root / "var/log").mkdir(parents=True)
        self.esp = self.tmp / "esp"
        self.esp.mkdir()
        (self.esp / "churros-migracion.env").write_text("x")
        self.home = self.tmp / "home/ana"
        (self.home / ".config/niri").mkdir(parents=True)
        (self.home / ".config/niri/config.kdl").write_text("spawn-at-startup \"noctalia\"\n")
        (self.home / ".config/firefox-cosas").mkdir()
        (self.home / "Documentos").mkdir()
        (self.home / "Documentos/tesis.odt").write_text("tesis")
        skel = self.root / "etc/skel/.config"
        (skel / "niri").mkdir(parents=True)
        (skel / "niri/config.kdl").write_text("// ChurrOS 2.0\n")
        (skel / "waybar").mkdir()
        (skel / "waybar/config.jsonc").write_text("{}\n")
        (state / "paquetes-arch.txt").write_text("gimp\nyay\n")
        (state / "pending").write_text(
            f"ESP_DIR={self.esp}\nENV_FILE=churros-migracion.env\nARCH_VERSION=1.6\nUSER=ana:1000:1000:{self.home}\n")
        self.state = state

    def run_firstboot(self, grub_ok=True):
        return bash(f'''
CHURROS_ROOT="$1"
STATE_DIR="$CHURROS_ROOT/var/lib/churros/migration"; PENDING="$STATE_DIR/pending"
SKEL_CONFIG="$CHURROS_ROOT/etc/skel/.config"; LOG="$CHURROS_ROOT/var/log/churros-migration.log"
locale-gen() {{ :; }}
grub-install() {{ echo "grub-install $*" >> "$CHURROS_ROOT/llamadas"; {'true' if grub_ok else 'false'}; }}
update-grub() {{ echo update-grub >> "$CHURROS_ROOT/llamadas"; }}
runuser() {{ shift 3; "$@"; }}
mark_arch_completed() {{ echo marcado >> "$CHURROS_ROOT/llamadas"; }}
main
''', self.root, source=FIRSTBOOT)

    def test_confirms_and_keeps_the_old_desktop(self):
        result = self.run_firstboot()
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        calls = (self.root / "llamadas").read_text()
        self.assertIn(f"--efi-directory={self.esp} --bootloader-id=ChurrOS-Debian", calls)
        self.assertIn("--removable", calls)
        self.assertIn("update-grub", calls)
        self.assertIn("marcado", calls)
        self.assertFalse((self.state / "pending").exists())
        self.assertTrue((self.state / "completada").exists())
        self.assertFalse((self.esp / "churros-migracion.env").exists())
        self.assertEqual((self.home / ".config/niri/config.kdl").read_text(), "// ChurrOS 2.0\n")
        old = self.home / ".arch-old/config/niri/config.kdl"
        self.assertTrue(old.is_file(), "[migracion-primer-arranque] el escritorio de Arch se pierde")
        self.assertEqual(old.read_text(), "spawn-at-startup \"noctalia\"\n",
                         "[migracion-primer-arranque] el escritorio de Arch se pierde")
        self.assertTrue((self.home / ".config/firefox-cosas").is_dir(), "lo que no es del escritorio se toca")
        self.assertEqual((self.home / "Documentos/tesis.odt").read_text(), "tesis")
        self.assertEqual((self.home / ".arch-old/paquetes-arch.txt").read_text(), "gimp\nyay\n")
        self.assertTrue((self.home / ".config/waybar/config.jsonc").exists())

    def test_without_grub_nothing_is_confirmed(self):
        result = self.run_firstboot(grub_ok=False)
        self.assertNotEqual(result.returncode, 0, "[migracion-primer-arranque] confirma sin cargador")
        self.assertTrue((self.state / "pending").exists(), "[migracion-primer-arranque] confirma sin cargador")
        self.assertFalse((self.state / "completada").exists())
        self.assertTrue((self.esp / "churros-migracion.env").exists())
        self.assertFalse((self.home / ".arch-old").exists())

    def test_without_pending_it_does_nothing(self):
        (self.state / "pending").unlink()
        result = self.run_firstboot()
        self.assertEqual(result.returncode, 0)
        self.assertFalse((self.root / "llamadas").exists())

    def test_unit_runs_before_login_only_when_pending(self):
        unit = UNIT.read_text()
        self.assertIn("ConditionPathExists=/var/lib/churros/migration/pending", unit)
        self.assertIn("Before=greetd.service", unit)
        self.assertIn("ExecStart=/usr/lib/churros/churros-migration-firstboot", unit)


class ReleaseBuild(unittest.TestCase):
    """El rootfs publicado no lleva nada del Live y el manifiesto va firmado."""

    def test_build_script_contract(self):
        script = BUILD.read_text()
        for needle in ("live-boot", "live-config", "calamares", "grub-efi-amd64", "btrfs-progs",
                       "churros-migration-firstboot.service", "--numeric-owner", "--xattrs",
                       '-t "$COMMENT"', 'COMMENT="ChurrOS migration manifest"', "initial_session",
                       "$3 >= 1000", "1000 <= st.st_uid < 60000", "-uid +999 -a -uid -60000",
                       "os.chmod(path, stat.S_IMODE(st.st_mode))", "full-upgrade", "install --reinstall",
                       "usr/bin/sudo usr/bin/su usr/bin/passwd usr/bin/pkexec", "0 4755",
                       'rm -f "$OUT/migration.json" "$OUT/migration.json.minisig"'):
            self.assertIn(needle, script)

    def test_upload_refuses_a_mismatched_migration(self):
        spec = importlib.util.spec_from_file_location("upload_release", ROOT / "scripts/upload-release.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        tmp = Path(tempfile.mkdtemp(prefix="churros-migracion-up-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        rootfs = tmp / "churros-rootfs-niri-2.0-x86_64.tar.zst"
        rootfs.write_bytes(b"rootfs")
        import hashlib
        data = manifest()
        data["editions"]["niri"].update(sha256=hashlib.sha256(b"rootfs").hexdigest(), size=6)
        (tmp / "migration.json").write_text(json.dumps(data))
        (tmp / "migration.json.minisig").write_text("firma")

        def verified(comment):
            return lambda *a, **k: subprocess.CompletedProcess(a, 0, f"Trusted comment: {comment}\n", "")

        files, problems = module.migration_problems(tmp, run=verified("ChurrOS migration manifest"))
        self.assertEqual(problems, [])
        self.assertEqual([p.name for p in files], [rootfs.name, "migration.json.minisig", "migration.json"],
                         "el manifiesto se sube el último")
        _, problems = module.migration_problems(tmp, run=verified("ChurrOS updates 1.7"))
        self.assertTrue(problems, "una firma de updates.json pasa por migración")
        rootfs.write_bytes(b"otro!!")
        _, problems = module.migration_problems(tmp, run=verified("ChurrOS migration manifest"))
        self.assertTrue(any("SHA-256" in p for p in problems))


class Documented(unittest.TestCase):
    def test_doc_explains_publishing(self):
        doc = DOC.read_text()
        for needle in ("build-migration-release.sh", "upload-release.py --migration-only", "migrate-check"):
            self.assertIn(needle, doc)


if __name__ == "__main__":
    unittest.main()
