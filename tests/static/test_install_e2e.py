"""Lógica de tests/vm/install_e2e.py que no necesita una VM (#297).

La prueba de instalación borra un disco: lo que decide cuál, y lo que decide
si el sistema instalado quedó limpio, se prueba aquí con entradas fijas.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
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

    def test_media_reread(self):
        command = ('2026-12-01 - 00:24:40 [6]:     .. Running QList("/bin/sh", "-c", "cd x && '
                   '{ sha512sum -c a || { echo \\"Warning: airootfs.sfs checksum mismatch on first read; '
                   'dropping the page cache and reading it again.\\" >&2; }; }")\n')
        self.assertFalse(e2e.media_reread(command),
                         "[e2e-reread] la línea del comando no es el aviso: saldría en cada instalación")
        reread = command + ("2026-12-01 - 00:24:52 [6]:     .. Finished. Exit code: 0 output:\n"
                            "Warning: airootfs.sfs checksum mismatch on first read; dropping the page cache "
                            "and reading it again.\n")
        self.assertTrue(e2e.media_reread(reread), "[e2e-reread] la salida del comando trae el aviso")

    def test_reread_warning_matches_the_installer(self):
        conf = (Path(__file__).resolve().parents[2]
                / "installer/calamares/modules/shellprocess-boot-nocow.conf").read_text()
        self.assertIn(f'echo \\"{e2e.REREAD_WARNING}', conf,
                      "[e2e-reread] el aviso que busca la prueba tiene que ser el que escribe boot-nocow")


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

    def test_regreet_remembers_the_last_user(self):
        self.assertFalse(e2e.regreet_remembers(""))
        self.assertTrue(e2e.regreet_remembers('last_user = "prueba"\n\n[user_to_last_sess]\nprueba = "Niri"\n'),
                        "[e2e-installed] en el segundo arranque ReGreet ya pide la contraseña: Intro la enviaría vacía")
        self.assertFalse(e2e.regreet_remembers('[user_to_last_sess]\nprueba = "Niri"\n'))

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


MANIFEST = {
    "version": "1.5.7", "arch": "x86_64", "date": "2026-11-29",
    "file": "churros-utils-1.5.7-x86_64.tar.zst", "sha256": "a" * 64,
    "editions": {
        "niri": {"file": "churros-utils-niri-1.5.7-x86_64.tar.zst", "sha256": "a" * 64},
        "xfce": {"file": "churros-utils-xfce-1.5.7-x86_64.tar.zst", "sha256": "a" * 64},
    },
}


class Upgrade(unittest.TestCase):
    """[e2e-upgrade] Qué versión se ofrece y cuándo cuenta como actualizado."""

    def test_offered_version(self):
        self.assertEqual(e2e.offered_version("1.6", "1.5.7"), ("1.6", False))
        self.assertEqual(e2e.offered_version("1.5.10", "1.5.9"), ("1.5.10", False),
                         "[e2e-upgrade] las versiones se comparan por números, como sort -V del cliente")
        self.assertEqual(e2e.offered_version("1.5.7", "1.5.7"), ("1.5.7.1", True),
                         "[e2e-upgrade] con la misma versión el cliente no instalaría nada")
        self.assertEqual(e2e.offered_version("1.5.6", "1.5.7"), ("1.5.7.1", True))

    def test_offered_version_is_newer_for_the_client(self):
        # El mismo version_gt que churros-update-utils (sort -V).
        for bundle, installed in (("1.5.7", "1.5.7"), ("1.6", "1.5.7"), ("1.5.9", "1.5.10")):
            offered, _ = e2e.offered_version(bundle, installed)
            newest = subprocess.run(["sort", "-V"], input=f"{offered}\n{installed}\n", capture_output=True,
                                    text=True, check=True).stdout.split()[-1]
            self.assertEqual(newest, offered, f"[e2e-upgrade] el cliente no vería {offered} > {installed}")
            self.assertRegex(offered, r"^[0-9]+(\.[0-9]+)*$")

    def test_restamp_manifest(self):
        new = e2e.restamp_manifest(MANIFEST, "1.5.7.1", "b" * 64)
        self.assertEqual(new["version"], "1.5.7.1")
        self.assertEqual(e2e.manifest_files(new), ["churros-utils-1.5.7.1-x86_64.tar.zst",
                                                   "churros-utils-niri-1.5.7.1-x86_64.tar.zst",
                                                   "churros-utils-xfce-1.5.7.1-x86_64.tar.zst"])
        shas = {new["sha256"], *(entry["sha256"] for entry in new["editions"].values())}
        self.assertEqual(shas, {"b" * 64}, "[e2e-upgrade] cada edición apunta al tarball reetiquetado")
        self.assertEqual(MANIFEST["version"], "1.5.7", "no modifica el manifiesto original")
        mixed = json.loads(json.dumps(MANIFEST))
        mixed["editions"]["xfce"]["sha256"] = "c" * 64
        with self.assertRaises(ValueError):
            e2e.restamp_manifest(mixed, "1.5.7.1", "b" * 64)

    def test_signed_manifest_is_served_byte_for_byte(self):
        # El heredoc de build-churros-release.sh (con "arch" sangrado de más)
        # no sale igual de json.dumps: su firma minisign cubre estos bytes.
        raw = ('{\n  "version": "1.6",\n    "arch": "x86_64",\n'
               '  "file": "churros-utils-1.6-x86_64.tar.zst",\n  "sha256": "' + "a" * 64 + '"\n}\n').encode()
        self.assertNotEqual((json.dumps(json.loads(raw), indent=2) + "\n").encode(), raw)
        self.assertEqual(e2e.manifest_to_serve(raw, json.loads(raw), restamp=False), raw,
                         "[e2e-upgrade] sin reetiquetar, updates.json se sirve tal cual se firmó")
        restamped = e2e.restamp_manifest(MANIFEST, "1.5.7.1", "b" * 64)
        served = e2e.manifest_to_serve(b"{}", restamped, restamp=True)
        self.assertEqual(json.loads(served), restamped, "[e2e-upgrade] reetiquetado se sirve el manifiesto nuevo")

    def test_update_problems(self):
        ok = ("Comprobando utilidades de ChurrOS\nFirma del manifiesto verificada.\n"
              "Utilidades de ChurrOS actualizadas a v1.5.7.1.\n")
        self.assertEqual(e2e.update_problems(0, ok, "1.5.7.1"), [])
        self.assertTrue(e2e.update_problems(1, ok, "1.5.7.1"))
        self.assertTrue(e2e.update_problems(0, ok.replace("Firma del manifiesto verificada.\n", ""), "1.5.7.1"),
                        "[e2e-upgrade] una actualización sin firma verificada no cuenta")
        self.assertTrue(e2e.update_problems(0, "Firma del manifiesto verificada.\nUtilidades de ChurrOS al día (v1.5.7).\n", "1.5.7.1"),
                        "[e2e-upgrade] «al día» no es haber actualizado")


class UpgradeTls(unittest.TestCase):
    """[e2e-tls] The temporary OTA test CA must be accepted by p11-kit."""

    def test_temporary_tls_certificate_pins_p11kit_supported_rsa_signature(self):
        expected = "-sha256 -sigopt rsa_padding_mode:pkcs1"
        self.assertEqual(e2e.TLS_CERT_SIGNATURE_OPTIONS, expected,
                         "[e2e-tls-signature-options]")
        source = (Path(__file__).resolve().parents[2] / "tests/vm/install_e2e.py").read_text()
        self.assertIn("{TLS_CERT_SIGNATURE_OPTIONS}", source,
                      "[e2e-tls-options-used]")
        self.assertIn("trust anchor --store tls.crt", source,
                      "[e2e-tls-trust-anchor]")

    def test_openssl_generates_pkcs1_sha256_test_certificate(self):
        executable = shutil.which("openssl")
        if executable is None:
            self.skipTest("openssl unavailable")
        with tempfile.TemporaryDirectory(prefix="churros-e2e-tls-") as temp:
            root = Path(temp)
            cert, key = root / "tls.crt", root / "tls.key"
            result = subprocess.run(
                [executable, "req", "-x509", "-newkey", "rsa:2048", "-sha256",
                 "-sigopt", "rsa_padding_mode:pkcs1", "-nodes", "-days", "2",
                 "-subj", "/CN=download.churroslinux.org",
                 "-addext", "subjectAltName=DNS:download.churroslinux.org",
                 "-keyout", str(key), "-out", str(cert)],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            inspect = subprocess.run([executable, "x509", "-in", str(cert), "-noout", "-text"],
                                     capture_output=True, text=True, timeout=10)
            self.assertEqual(inspect.returncode, 0, inspect.stderr)
            self.assertIn("Signature Algorithm: sha256WithRSAEncryption", inspect.stdout,
                          "[e2e-tls-pkcs1-sha256]")


class UpgradeTls(unittest.TestCase):
    """[e2e-tls] The temporary OTA test CA must be accepted by p11-kit."""

    def test_temporary_tls_certificate_pins_p11kit_supported_rsa_signature(self):
        expected = "-sha256 -sigopt rsa_padding_mode:pkcs1"
        self.assertEqual(e2e.TLS_CERT_SIGNATURE_OPTIONS, expected,
                         "[e2e-tls-signature-options]")
        source = (Path(__file__).resolve().parents[2] / "tests/vm/install_e2e.py").read_text()
        self.assertIn("{TLS_CERT_SIGNATURE_OPTIONS}", source,
                      "[e2e-tls-options-used]")
        self.assertIn("trust anchor --store tls.crt", source,
                      "[e2e-tls-trust-anchor]")

    def test_openssl_generates_pkcs1_sha256_test_certificate(self):
        executable = shutil.which("openssl")
        if executable is None:
            self.skipTest("openssl unavailable")
        with tempfile.TemporaryDirectory(prefix="churros-e2e-tls-") as temp:
            root = Path(temp)
            cert, key = root / "tls.crt", root / "tls.key"
            result = subprocess.run(
                [executable, "req", "-x509", "-newkey", "rsa:2048", "-sha256",
                 "-sigopt", "rsa_padding_mode:pkcs1", "-nodes", "-days", "2",
                 "-subj", "/CN=download.churroslinux.org",
                 "-addext", "subjectAltName=DNS:download.churroslinux.org",
                 "-keyout", str(key), "-out", str(cert)],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            inspect = subprocess.run([executable, "x509", "-in", str(cert), "-noout", "-text"],
                                     capture_output=True, text=True, timeout=10)
            self.assertEqual(inspect.returncode, 0, inspect.stderr)
            self.assertIn("Signature Algorithm: sha256WithRSAEncryption", inspect.stdout,
                          "[e2e-tls-pkcs1-sha256]")


class PreviousIso(unittest.TestCase):
    """[e2e-upgrade-iso] La ISO anterior de ./churros test --upgrade se comprueba
    con la suma de su release de GitHub antes de usarla."""

    def run_fetch(self, published_sum: str) -> tuple[subprocess.CompletedProcess, Path]:
        text = (e2e.testlib.ROOT / "scripts/cli/test.sh").read_text()
        match = re.search(r"(?ms)^    fetch_previous_iso\(\) \{\n.*?^    \}\n", text)
        self.assertIsNotNone(match, "test.sh ya no define fetch_previous_iso")
        tmp = Path(tempfile.mkdtemp(prefix="churros-prev-iso-"))
        self.addCleanup(subprocess.run, ["rm", "-rf", str(tmp)])
        stubs = tmp / "bin"
        stubs.mkdir()
        # curl falso: la ISO es "iso\n"; SHA256SUMS lleva la suma que diga la prueba.
        (stubs / "curl").write_text(
            "#!/bin/sh\nout=''\nwhile [ $# -gt 0 ]; do case $1 in -o) out=$2; shift;; esac; last=$1; shift; done\n"
            f"case $last in *SHA256SUMS*) printf '%s  ChurrOS-1.5.7-niri-x86_64.iso\\n' {published_sum} > \"$out\";;"
            " *) printf 'iso\\n' > \"$out\";; esac\n")
        (stubs / "curl").chmod(0o755)
        env = dict(os.environ, PATH=f"{stubs}:{os.environ['PATH']}", UPGRADE_FROM="1.5.7")
        result = subprocess.run(["bash", "-c", match.group(0) + "fetch_previous_iso"], cwd=tmp, env=env,
                                capture_output=True, text=True, timeout=30)
        return result, tmp / "out/anteriores/ChurrOS-1.5.7-niri-x86_64.iso"

    def test_good_sum(self):
        result, iso = self.run_fetch(hashlib.sha256(b"iso\n").hexdigest())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "out/anteriores/ChurrOS-1.5.7-niri-x86_64.iso")

    def test_bad_sum_is_rejected_and_removed(self):
        result, iso = self.run_fetch("0" * 64)
        self.assertNotEqual(result.returncode, 0,
                            "[e2e-upgrade-iso] una ISO que no coincide con su suma publicada no se usa")
        self.assertFalse(iso.exists(), "[e2e-upgrade-iso] la ISO mala se borra para que no se reutilice")


    def test_ci_cache_follows_the_previous_version(self):
        text = (e2e.testlib.ROOT / "scripts/cli/test.sh").read_text()
        version = re.search(r"(?m)^UPGRADE_FROM=([0-9.]+)$", text)
        self.assertIsNotNone(version, "test.sh ya no fija UPGRADE_FROM")
        workflow = (e2e.testlib.ROOT / ".github/workflows/iso.yml").read_text()
        self.assertIn(f"key: churros-iso-anterior-{version.group(1)}-niri-x86_64", workflow,
                      "[e2e-upgrade-iso] la caché de iso.yml guardaría la ISO de otra versión")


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
