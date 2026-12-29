"""scripts/upload-release.py: qué sumas de verificación se publican."""

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests import testlib


def load_upload_release():
    spec = importlib.util.spec_from_file_location("upload_release", testlib.ROOT / "scripts/upload-release.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class IsoSums(unittest.TestCase):
    def test_each_version_keeps_its_own_sums(self):
        upload = load_upload_release()
        text = "a" * 64 + "  ChurrOS-1.5.7-niri-x86_64.iso\n"
        with tempfile.TemporaryDirectory() as tmp:
            files = upload.iso_sums_files(Path(tmp), "1.5.7", text)
            names = [path.name for path in files]
            self.assertIn("SHA256SUMS-1.5.7", names,
                          "[versioned-sha256sums] sin SHA256SUMS-<versión>, publicar una versión deja las ISO "
                          "anteriores del historial de la web sin suma con la que verificarlas")
            self.assertEqual(names[-1], "SHA256SUMS", "SHA256SUMS (la versión actual) se sube el último")
            for path in files:
                self.assertEqual(path.read_text(encoding="utf-8"), text)


class SignedSums(unittest.TestCase):
    """#315: SHA256SUMS va firmado con la clave de las actualizaciones, verificado antes de subirlo."""

    def setUp(self):
        testlib.require_tool(self, "minisign")
        self.upload = load_upload_release()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.tmp)
        self.keys = {}
        for name in ("buena", "otra"):
            subprocess.run(["minisign", "-G", "-W", "-f", "-p", str(self.tmp / f"{name}.pub"),
                            "-s", str(self.tmp / f"{name}.key")], check=True, capture_output=True)
            self.keys[name] = (self.tmp / f"{name}.key", self.tmp / f"{name}.pub")
        self.text = "a" * 64 + "  ChurrOS-9.9-niri-x86_64.iso\n"

    def sign(self, key: str, pubkey: str = "buena", version: str = "9.9"):
        def sign(path):
            return self.upload.sign_sums(path, version, self.keys[key][0], self.keys[pubkey][1])
        return sign

    def test_signed_and_verified_before_upload(self):
        files = self.upload.signed_sums_files(self.tmp, "9.9", self.text, self.sign("buena"))
        self.assertEqual([p.name for p in files],
                         ["SHA256SUMS-9.9", "SHA256SUMS-9.9.minisig", "SHA256SUMS", "SHA256SUMS.minisig"],
                         "[signed-sums] cada fichero de sumas sube con su firma")
        for sums, signature in (files[0:2], files[2:4]):
            self.assertIsNone(self.upload.sums_signature_problem(
                sums.read_text(), signature.read_text(), "9.9", self.keys["buena"][1]),
                f"[signed-sums] {signature.name} no verifica {sums.name}")

    def test_a_key_that_is_not_the_published_one_is_refused(self):
        with self.assertRaises(RuntimeError, msg="[signed-sums] se firmó con una clave que no es la publicada"):
            self.upload.signed_sums_files(self.tmp, "9.9", self.text, self.sign("otra", pubkey="buena"))
        self.assertFalse((self.tmp / "SHA256SUMS-9.9.minisig").exists(), "una firma rechazada no se queda")

    def test_a_signature_is_bound_to_its_version_and_content(self):
        files = self.upload.signed_sums_files(self.tmp, "9.9", self.text, self.sign("buena"))
        signature = files[1].read_text()
        pub = self.keys["buena"][1]
        self.assertIn("comentario", self.upload.sums_signature_problem(self.text, signature, "9.10", pub) or "",
                      "[signed-sums] la firma de la 9.9 no puede pasar por la de otra versión")
        self.assertIsNotNone(self.upload.sums_signature_problem(self.text.replace("a", "b"), signature, "9.9", pub),
                             "[signed-sums] unas sumas cambiadas no pueden pasar con la firma original")

    def test_iso_upload_needs_the_secret_key_before_anything(self):
        env = {k: v for k, v in __import__("os").environ.items() if k != "CHURROS_RELEASE_SECRET_KEY"}
        env["CHURROS_UPLOAD_PASSWORD"] = "no-se-usa"
        result = subprocess.run([sys.executable, str(testlib.ROOT / "scripts/upload-release.py"), "--iso-only",
                                 "--url", "http://127.0.0.1:9"], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(result.returncode, 1)
        self.assertIn("CHURROS_RELEASE_SECRET_KEY", result.stderr,
                      "[signed-sums] sin la clave privada no se sube ninguna ISO sin firma")
        self.assertNotIn("Conectando", result.stdout, "se comprueba antes de conectar con el servidor")


class SignedSumsDocs(unittest.TestCase):
    def test_docs_show_the_published_pubkey(self):
        upload = load_upload_release()
        pubkey = upload.PUBKEY.read_text(encoding="utf-8").splitlines()[-1].strip()
        self.assertIn(f"-P {pubkey}", (testlib.ROOT / "docs/release.md").read_text(encoding="utf-8"),
                      "[signed-sums] docs/release.md tiene que enseñar la clave pública que firma de verdad")


def tiny_iso(directory: Path, arch: str, version: str, edition: str, pkglist: str | None = None) -> Path:
    """ISO mínima con /churros/<arch>/airootfs.sfs (y pkglist.<arch>.txt), como las de mkarchiso."""
    root = directory / "root"
    (root / "etc").mkdir(parents=True)
    (root / "etc/os-release").write_text(f'NAME="ChurrOS"\nVERSION_ID={version}\n')
    (root / "etc/churros-edition").write_text(f"{edition}\n")
    sfs = directory / "airootfs.sfs"
    subprocess.run(["mksquashfs", str(root), str(sfs), "-quiet", "-noappend", "-no-progress"], check=True,
                   stdout=subprocess.DEVNULL)
    iso = directory / "imagen.iso"
    grafts = [f"/churros/{arch}/airootfs.sfs={sfs}"]
    if pkglist is not None:
        (directory / "pkglist.txt").write_text(pkglist)
        grafts.append(f"/churros/pkglist.{arch}.txt={directory / 'pkglist.txt'}")
    subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-R", "-o", str(iso), "-graft-points", *grafts],
                   check=True, stderr=subprocess.DEVNULL)
    return iso


class IsoIdentity(unittest.TestCase):
    """#344: antes de subir, cada ISO es lo que dice su nombre."""

    IDENTITY = {"archs": ["x86_64"], "version": "1.5.7", "edition": "niri"}

    def test_matching_iso_has_no_problems(self):
        upload = load_upload_release()
        self.assertEqual(upload.iso_problems("ChurrOS-1.5.7-niri-x86_64.iso", "1.5.7", self.IDENTITY), [])

    def test_each_mismatch_is_reported(self):
        upload = load_upload_release()
        cases = {
            "ChurrOS-1.5.7-xfce-x86_64.iso": "churros-edition dice niri",
            "ChurrOS-1.5.7-niri-aarch64.iso": "no solo para aarch64",
            "ChurrOS-1.5.6-niri-x86_64.iso": "se publica la 1.5.7",
            "ChurrOS-1.5.7-gnome-x86_64.iso": "edición desconocida",
            "churros-niri.iso": "el nombre no es",
        }
        for name, expected in cases.items():
            problems = " ".join(upload.iso_problems(name, "1.5.7", self.IDENTITY))
            self.assertIn(expected, problems, f"[iso-identity] {name}: {problems or 'sin problemas'}")
        stale = dict(self.IDENTITY, version="1.5.6")
        self.assertIn("VERSION_ID=1.5.6", " ".join(upload.iso_problems("ChurrOS-1.5.7-niri-x86_64.iso", "1.5.7", stale)),
                      "[iso-identity] una ISO vieja renombrada a la versión nueva")

    def test_reads_the_identity_from_inside_a_real_iso(self):
        testlib.require_tool(self, "xorriso")
        testlib.require_tool(self, "mksquashfs")
        testlib.require_tool(self, "unsquashfs")
        upload = load_upload_release()
        with tempfile.TemporaryDirectory() as tmp:
            iso = tiny_iso(Path(tmp), "x86_64", "1.5.7", "xfce")
            identity = upload.read_iso_identity(iso)
        self.assertEqual(identity, {"archs": ["x86_64"], "version": "1.5.7", "edition": "xfce"},
                         "[iso-identity] no lee arquitectura, versión y edición de dentro de la ISO")

    def test_sums_list_each_iso_exactly_once(self):
        upload = load_upload_release()
        a, b = "ChurrOS-1.5.7-niri-x86_64.iso", "ChurrOS-1.5.7-xfce-x86_64.iso"
        line = lambda name: "0" * 64 + "  " + name
        self.assertEqual(upload.sums_problems(f"{line(a)}\n{line(b)}\n", [a, b]), [])
        problems = " ".join(upload.sums_problems(f"{line(a)}\n{line(a)}\n{line('otra.iso')}\nbasura\n", [a, b]))
        for expected in ("aparece 2 veces", "otra.iso no está", f"falta {b}", "mal formada"):
            self.assertIn(expected, problems, f"[sums-once] {problems}")



class ReleaseNotes(unittest.TestCase):
    """--release-notes: enlaces a las ISO del servidor, comprobados antes de escribirlos (#340)."""

    NIRI, XFCE = "ChurrOS-9.9-niri-x86_64.iso", "ChurrOS-9.9-xfce-x86_64.iso"
    SUMS = f"{'a' * 64}  {NIRI}\n{'b' * 64}  {XFCE}\n"
    ISOS = [(NIRI, 2_813_313_024), (XFCE, 2_634_776_576)]

    def setUp(self):
        self.upload = load_upload_release()
        base = self.upload.DOWNLOAD_BASE
        # Servidor falso: url -> (código, cuerpo, Content-Length).
        self.inventories = {self.NIRI: "# niri\nniri 26.04-1\n", self.XFCE: "# xfce\nxfce4-session 4.20.4-1\n"}
        self.served = {base + self.NIRI: (200, "", 2_813_313_024),
                       base + self.XFCE: (200, "", 2_634_776_576),
                       base + "ChurrOS-9.9-niri-x86_64.paquetes.txt": (200, self.inventories[self.NIRI], 0),
                       base + "ChurrOS-9.9-xfce-x86_64.paquetes.txt": (200, self.inventories[self.XFCE], 0),
                       base + "SHA256SUMS-9.9": (200, self.SUMS, len(self.SUMS)),
                       base + "SHA256SUMS-9.9.minisig": (200, "firma buena", 0)}
        self.asked = []

    def probe(self, url, method="HEAD"):
        self.asked.append((method, url))
        return self.served.get(url, (404, "", 0))

    def check_signature(self, sums, signature, version):
        return None if (sums, signature, version) == (self.SUMS, "firma buena", "9.9") else "firma mala"

    def notes(self):
        return self.upload.release_notes("9.9", self.ISOS, self.SUMS, self.inventories, probe=self.probe,
                                         check_signature=self.check_signature)

    def test_notes_link_every_iso_with_edition_arch_and_hash(self):
        notes, problems = self.notes()
        self.assertEqual(problems, [])
        base = self.upload.DOWNLOAD_BASE
        self.assertIn(f"| Niri | x86_64 | [{self.NIRI}]({base}{self.NIRI}) | 2,6 GiB "
                      f"| [lista]({base}ChurrOS-9.9-niri-x86_64.paquetes.txt) | `{'a' * 64}` |", notes)
        self.assertIn(f"| XFCE | x86_64 | [{self.XFCE}]({base}{self.XFCE}) | 2,5 GiB "
                      f"| [lista]({base}ChurrOS-9.9-xfce-x86_64.paquetes.txt) | `{'b' * 64}` |", notes)
        self.assertIn(f"[SHA256SUMS-9.9]({base}SHA256SUMS-9.9)", notes)
        self.assertIn("sha256sum -c SHA256SUMS-9.9", notes)
        pubkey = self.upload.PUBKEY.read_text(encoding="utf-8").splitlines()[-1].strip()
        self.assertIn(f"minisign -Vm SHA256SUMS-9.9 -P {pubkey}", notes,
                      "[signed-sums] las notas enseñan a verificar la firma con la clave del repositorio")
        self.assertIn(f"[SHA256SUMS-9.9.minisig]({base}SHA256SUMS-9.9.minisig)", notes)
        self.assertIn("Trusted comment: ChurrOS ISO SHA256SUMS v9.9", notes)
        self.assertNotIn("actions/runs", notes, "nunca un artefacto de workflow")
        self.assertEqual({url for _, url in self.asked}, set(self.served), "hay que comprobar cada enlace")

    def test_a_missing_iso_writes_no_notes(self):
        del self.served[self.upload.DOWNLOAD_BASE + self.XFCE]
        notes, problems = self.notes()
        self.assertEqual(notes, "", "[notes-checked] se escribieron notas con un enlace roto")
        self.assertTrue(any(self.XFCE in p and "HTTP 404" in p for p in problems), problems)

    def test_a_truncated_upload_writes_no_notes(self):
        self.served[self.upload.DOWNLOAD_BASE + self.NIRI] = (200, "", 1_000_000)
        notes, problems = self.notes()
        self.assertEqual(notes, "", "[notes-checked] una ISO a medio subir pasó por buena")
        self.assertTrue(any("1000000 bytes" in p for p in problems), problems)

    def test_sums_on_the_server_must_be_the_local_ones(self):
        self.served[self.upload.DOWNLOAD_BASE + "SHA256SUMS-9.9"] = (200, self.SUMS.replace("a", "c"), 0)
        notes, problems = self.notes()
        self.assertEqual(notes, "", "[notes-checked] el SHA256SUMS del servidor no es el de estas ISO")
        self.assertTrue(any("no coincide" in p for p in problems), problems)

    def test_the_signature_must_be_published_and_valid(self):
        url = self.upload.DOWNLOAD_BASE + "SHA256SUMS-9.9.minisig"
        self.served[url] = (200, "firma de otra cosa", 0)
        notes, problems = self.notes()
        self.assertEqual(notes, "", "[signed-sums] las notas se escribieron con una firma que no vale")
        self.assertTrue(any("firma mala" in p for p in problems), problems)
        del self.served[url]
        notes, problems = self.notes()
        self.assertEqual(notes, "", "[signed-sums] las notas se escribieron sin firma publicada")
        self.assertTrue(any(".minisig: HTTP 404" in p for p in problems), problems)

    def test_the_package_inventory_must_be_published_as_is(self):
        base = self.upload.DOWNLOAD_BASE
        self.served[base + "ChurrOS-9.9-xfce-x86_64.paquetes.txt"] = (200, "# de otra ISO\n", 0)
        notes, problems = self.notes()
        self.assertEqual(notes, "", "[packages-inventory] las notas enlazan un inventario que no es el de la ISO")
        self.assertTrue(any("no es el inventario" in p for p in problems), problems)
        del self.served[base + "ChurrOS-9.9-niri-x86_64.paquetes.txt"]
        self.assertTrue(any("paquetes.txt: HTTP 404" in p for p in self.notes()[1]))

    def test_an_iso_of_another_version_is_refused(self):
        notes, problems = self.upload.release_notes(
            "9.9", [*self.ISOS, ("ChurrOS-9.8-niri-x86_64.iso", 1)], self.SUMS, self.inventories, probe=self.probe)
        self.assertEqual(notes, "")
        self.assertTrue(any("9.8" in p for p in problems), problems)

    def test_busy_server_is_retried_but_404_is_not(self):
        calls = []

        class Response:
            status, headers = 200, {"Content-Length": "7"}
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return b""

        def urlopen(request, timeout):
            calls.append(request.full_url)
            if len(calls) < 3:
                raise self.upload.urllib.error.HTTPError(request.full_url, 503, "ocupado", {}, None)
            return Response()

        upload = self.upload
        original_urlopen, original_sleep = upload.urllib.request.urlopen, upload.time.sleep
        upload.urllib.request.urlopen, upload.time.sleep = urlopen, lambda s: None
        try:
            self.assertEqual(upload.probe("https://x/a.iso"), (200, "", 7))
            self.assertEqual(len(calls), 3, "un 503 se reintenta")
            calls.clear()

            def missing(request, timeout):
                calls.append(1)
                raise upload.urllib.error.HTTPError(request.full_url, 404, "no", {}, None)
            upload.urllib.request.urlopen = missing
            self.assertEqual(upload.probe("https://x/b.iso")[0], 404)
            self.assertEqual(len(calls), 1, "un 404 no se reintenta")
        finally:
            upload.urllib.request.urlopen, upload.time.sleep = original_urlopen, original_sleep


class ResumableUpload(unittest.TestCase):
    """[tus-reanuda] Un trozo que el servidor guardó pero cuya respuesta se
    perdió no rompe la subida: se pregunta el offset y se sigue desde ahí."""

    def setUp(self):
        self.upload = load_upload_release()

    def fake_tus(self, lose_response_at):
        upload, state = self.upload, {"data": bytearray(), "lost": False, "heads": 0}

        class Response:
            def __init__(self, headers): self.headers = headers
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def urlopen(request):
            method = request.get_method()
            if method == "POST":
                return Response({"Location": "https://x/api/tus/subida"})
            if method == "HEAD":
                state["heads"] += 1
                return Response({"Upload-Offset": str(len(state["data"]))})
            offset = int(request.headers["Upload-offset"])
            if offset != len(state["data"]):
                raise upload.urllib.error.HTTPError(request.full_url, 409, "Conflict", {}, None)
            state["data"] += request.data
            if offset == lose_response_at and not state["lost"]:
                state["lost"] = True
                raise TimeoutError("se cortó la respuesta, no el envío")
            return Response({"Upload-Offset": str(len(state["data"]))})
        return urlopen, state

    def run_upload(self, content, lose_response_at):
        urlopen, state = self.fake_tus(lose_response_at)
        upload = self.upload
        original = upload.urllib.request.urlopen, upload.time.sleep
        upload.urllib.request.urlopen, upload.time.sleep = urlopen, lambda s: None
        try:
            with tempfile.TemporaryDirectory() as tmp:
                iso = Path(tmp) / "ChurrOS-1.6-niri-x86_64.iso"
                iso.write_bytes(content)
                try:
                    upload.upload_tus("https://x", "token", iso, "", chunk_size=4)
                except RuntimeError as error:
                    self.fail(f"[tus-reanuda] la subida se rinde tras perder una respuesta: {error}")
        finally:
            upload.urllib.request.urlopen, upload.time.sleep = original
        return state

    def test_a_chunk_stored_without_answer_is_not_sent_again(self):
        content = bytes(range(30))
        state = self.run_upload(content, lose_response_at=12)
        self.assertTrue(state["lost"])
        self.assertEqual(bytes(state["data"]), content,
                         "[tus-reanuda] tras perder una respuesta, el servidor tiene el fichero exacto")
        self.assertGreaterEqual(state["heads"], 1, "[tus-reanuda] pregunta al servidor por dónde va")

    def test_the_last_chunk_can_lose_its_answer(self):
        content = bytes(range(30))
        state = self.run_upload(content, lose_response_at=28)
        self.assertEqual(bytes(state["data"]), content)


class PackageInventory(unittest.TestCase):
    """#339: inventario de paquetes sacado de la ISO final, ligado a ella."""

    ISO = "ChurrOS-1.5.7-niri-x86_64.iso"
    SOURCE = "/churros/pkglist.x86_64.txt"
    PKGLIST = "niri 26.04-1\nlinux-cachyos 7.3.5-2\nbazaar 0.9.9-1\n"

    def test_inventory_is_bound_to_name_version_arch_and_hash(self):
        upload = load_upload_release()
        text, problems = upload.packages_inventory(self.ISO, "e" * 64, self.SOURCE, self.PKGLIST)
        self.assertEqual(problems, [])
        self.assertEqual(upload.packages_name(self.ISO), "ChurrOS-1.5.7-niri-x86_64.paquetes.txt")
        for expected in (f"# Paquetes de {self.ISO}", "Versión 1.5.7, edición niri, arquitectura x86_64",
                         f"SHA-256 de la ISO: {'e' * 64}", self.SOURCE, "Calamares", "3 paquetes"):
            self.assertIn(expected, text, f"[packages-inventory] falta {expected!r}")
        body = [line for line in text.splitlines() if not line.startswith("#")]
        self.assertEqual(body, ["bazaar 0.9.9-1", "linux-cachyos 7.3.5-2", "niri 26.04-1"], "ordenado y completo")

    def test_lists_that_are_not_a_clean_pkglist_are_refused(self):
        upload = load_upload_release()
        cases = {
            "/tmp/build/x 1.0-1\n": "no es «paquete versión»",          # una ruta temporal
            "niri 26.04-1 extra\n": "no es «paquete versión»",
            "niri 26.04-1\nniri 26.04-2\n": "niri aparece 2 veces",
            "\n": "está vacía",
        }
        for pkglist, expected in cases.items():
            text, problems = upload.packages_inventory(self.ISO, "e" * 64, self.SOURCE, pkglist)
            self.assertEqual(text, "", f"[packages-inventory] {pkglist!r} se publicó")
            self.assertIn(expected, " ".join(problems), problems)
        wrong_arch = upload.packages_inventory(self.ISO, "e" * 64, "/churros/pkglist.aarch64.txt", self.PKGLIST)
        self.assertIn("no la de x86_64", " ".join(wrong_arch[1]))
        self.assertIn("no tiene pkglist", " ".join(upload.packages_inventory(self.ISO, "e" * 64, None, None)[1]))

    def test_reads_the_pkglist_from_inside_a_real_iso(self):
        testlib.require_tool(self, "xorriso")
        testlib.require_tool(self, "mksquashfs")
        upload = load_upload_release()
        with tempfile.TemporaryDirectory() as tmp:
            iso = tiny_iso(Path(tmp), "x86_64", "1.5.7", "niri", pkglist=self.PKGLIST)
            self.assertEqual(upload.read_iso_pkglist(iso), (self.SOURCE, self.PKGLIST),
                             "[packages-inventory] no lee pkglist.<arch>.txt de la ISO")
            named = Path(tmp) / self.ISO
            iso.rename(named)
            out = Path(tmp) / "out"
            out.mkdir()
            written, problems = upload.iso_inventories([named], f"{'e' * 64}  {self.ISO}\n", out)
            self.assertEqual(problems, [])
            self.assertEqual([p.name for p in written], ["ChurrOS-1.5.7-niri-x86_64.paquetes.txt"])
            self.assertIn(f"SHA-256 de la ISO: {'e' * 64}", written[0].read_text())
            (Path(tmp) / "sin").mkdir()
            bare = tiny_iso(Path(tmp) / "sin", "x86_64", "1.5.7", "niri")
            self.assertEqual(upload.read_iso_pkglist(bare), (None, None), "una ISO sin pkglist no se inventa una")



class Provenance(unittest.TestCase):
    """#335: la procedencia que escribe build.sh solo se sube junto a su ISO."""

    ISO = "ChurrOS-1.5.8-niri-x86_64.iso"
    RECORD = ("# Procedencia de ChurrOS-2026.12.01-x86_64.iso (#335)\n"
              "sha256: {sha}\nversion: 1.5.8\nedicion: niri\narquitectura: x86_64\n"
              "commit: 0123abc\narbol: limpio\nherramientas:\n  archiso 87-1\n")

    def test_matching_record_is_accepted(self):
        upload = load_upload_release()
        self.assertEqual(upload.provenance_problems(self.ISO, "a" * 64, self.RECORD.format(sha="a" * 64)), [])
        self.assertEqual(upload.provenance_name(self.ISO), "ChurrOS-1.5.8-niri-x86_64.procedencia.txt")

    def test_a_record_of_another_build_is_refused(self):
        upload = load_upload_release()
        other = upload.provenance_problems(self.ISO, "a" * 64, self.RECORD.format(sha="b" * 64))
        self.assertTrue(any("sha256" in p for p in other), f"[provenance-bound] {other}")
        renamed = upload.provenance_problems("ChurrOS-1.5.8-xfce-x86_64.iso", "a" * 64,
                                             self.RECORD.format(sha="a" * 64))
        self.assertTrue(any("edicion" in p for p in renamed), f"[provenance-bound] {renamed}")

    def test_upload_picks_records_next_to_the_isos(self):
        upload = load_upload_release()
        with tempfile.TemporaryDirectory() as tmp:
            iso = Path(tmp) / self.ISO
            iso.write_bytes(b"iso")
            xfce = Path(tmp) / "ChurrOS-1.5.8-xfce-x86_64.iso"
            xfce.write_bytes(b"otra")
            sums = upload.iso_sums_text([iso, xfce])
            digest = sums.split()[0]
            (Path(tmp) / upload.provenance_name(self.ISO)).write_text(self.RECORD.format(sha=digest))
            found, problems, missing = upload.iso_provenances([iso, xfce], sums)
            self.assertEqual([p.name for p in found], ["ChurrOS-1.5.8-niri-x86_64.procedencia.txt"])
            self.assertEqual(problems, [])
            self.assertEqual(missing, [xfce.name], "sin procedencia se avisa, no se inventa")
            (Path(tmp) / upload.provenance_name(self.ISO)).write_text(self.RECORD.format(sha="0" * 64))
            found, problems, _ = upload.iso_provenances([iso, xfce], sums)
            self.assertEqual(found, [], "[provenance-bound] se subiría la procedencia de otro build")
            self.assertTrue(problems)


if __name__ == "__main__":
    unittest.main()


def ota_release(directory: Path, key: Path, pub: Path, version: str = "1.6.1", arch: str = "x86_64",
                comment: str | None = None) -> None:
    """release/<arch>/ como lo deja build-churros-release.sh, firmado con KEY."""
    import hashlib
    import json

    bundles = {"": b"general", "-niri": b"niri", "-xfce": b"xfce"}
    names = {}
    for suffix, data in bundles.items():
        name = f"churros-utils{suffix}-{version}-{arch}.tar.zst"
        (directory / name).write_bytes(data)
        names[suffix] = (name, hashlib.sha256(data).hexdigest())
    manifest = {"version": version, "arch": arch, "date": "2027-01-01",
                "file": names[""][0], "sha256": names[""][1],
                "editions": {"niri": {"file": names["-niri"][0], "sha256": names["-niri"][1]},
                             "xfce": {"file": names["-xfce"][0], "sha256": names["-xfce"][1]}}}
    (directory / "updates.json").write_text(json.dumps(manifest, indent=2))
    subprocess.run(["minisign", "-S", "-s", str(key), "-m", str(directory / "updates.json"),
                    "-x", str(directory / "updates.json.minisig"),
                    "-t", comment or f"ChurrOS utilities v{version} {arch}"], check=True, capture_output=True)


class SignedOta(unittest.TestCase):
    """[ota-firmada] una actualización sin firma válida de la clave de releases no se sube."""

    def setUp(self):
        testlib.require_tool(self, "minisign")
        self.upload = load_upload_release()
        self.tmp = Path(tempfile.mkdtemp(prefix="churros-ota-"))
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)
        self.key, self.pub = self.tmp / "e2e.key", self.tmp / "e2e.pub"
        subprocess.run(["minisign", "-G", "-W", "-f", "-p", str(self.pub), "-s", str(self.key)],
                       check=True, capture_output=True)
        self.out = self.tmp / "x86_64"
        self.out.mkdir()

    def problems(self, pubkey=None):
        return self.upload.ota_problems(self.out, "1.6.1", "x86_64", pubkey or self.pub)

    def test_signed_release_uploads_manifest_last(self):
        ota_release(self.out, self.key, self.pub)
        files, problems = self.problems()
        self.assertEqual(problems, [])
        self.assertEqual([p.name for p in files][-2:], ["updates.json.minisig", "updates.json"],
                         "el manifiesto se sube el último")
        self.assertEqual(len(files), 5)

    def test_signature_from_another_key_is_refused(self):
        ota_release(self.out, self.key, self.pub)
        other_key, other_pub = self.tmp / "otra.key", self.tmp / "otra.pub"
        subprocess.run(["minisign", "-G", "-W", "-f", "-p", str(other_pub), "-s", str(other_key)],
                       check=True, capture_output=True)
        _, problems = self.problems(other_pub)
        self.assertTrue(any("no verifica" in p for p in problems), "[ota-firmada] sube una firma de otra clave")

    def test_tampered_or_unsigned_manifest_is_refused(self):
        ota_release(self.out, self.key, self.pub)
        (self.out / "updates.json").write_text((self.out / "updates.json").read_text().replace("2027-01-01", "2027-01-02"))
        _, problems = self.problems()
        self.assertTrue(any("no verifica" in p for p in problems), "[ota-firmada] sube un manifiesto cambiado")
        (self.out / "updates.json.minisig").unlink()
        _, problems = self.problems()
        self.assertIn(f"falta {self.out / 'updates.json.minisig'}", problems, "[ota-firmada] sube sin firma")

    def test_migration_comment_is_not_an_update(self):
        ota_release(self.out, self.key, self.pub, comment="ChurrOS migration manifest")
        _, problems = self.problems()
        self.assertTrue(any("no verifica" in p for p in problems), "[ota-firmada] vale cualquier comentario")

    def test_bundle_must_match_the_manifest(self):
        ota_release(self.out, self.key, self.pub)
        (self.out / "churros-utils-niri-1.6.1-x86_64.tar.zst").write_bytes(b"otro")
        _, problems = self.problems()
        self.assertTrue(any("SHA-256" in p for p in problems), "[ota-firmada] sube un bundle que no es el firmado")

    def test_paths_in_the_manifest_are_refused(self):
        import json

        ota_release(self.out, self.key, self.pub)
        data = json.loads((self.out / "updates.json").read_text())
        data["editions"]["niri"]["file"] = "../../.ssh/id_ed25519.tar.zst"
        (self.out / "updates.json").write_text(json.dumps(data))
        subprocess.run(["minisign", "-S", "-s", str(self.key), "-m", str(self.out / "updates.json"),
                        "-x", str(self.out / "updates.json.minisig"), "-t", "ChurrOS utilities v1.6.1 x86_64"],
                       check=True, capture_output=True)
        files, problems = self.problems()
        self.assertTrue(any("nombre de bundle inválido" in p for p in problems))
        self.assertFalse(any(".ssh" in str(p) for p in files))

    def test_other_version_or_arch_is_refused(self):
        ota_release(self.out, self.key, self.pub, version="1.6.0")
        _, problems = self.upload.ota_problems(self.out, "1.6.1", "x86_64", self.pub)
        self.assertTrue(any("versión" in p for p in problems))


class NothingSignedThroughFile(unittest.TestCase):
    """[ota-firmada] --file no sube manifiestos, firmas, sumas ni bundles."""

    def test_protected_names(self):
        upload = load_upload_release()
        for name in ("updates.json", "updates.json.minisig", "migration.json", "migration.json.minisig",
                     "SHA256SUMS", "SHA256SUMS-1.6", "SHA256SUMS-1.6.minisig",
                     "churros-utils-1.6.1-x86_64.tar.zst", "churros-utils-niri-1.6.1-x86_64.tar.zst",
                     "churros-rootfs-niri-2.0-x86_64.tar.zst"):
            self.assertTrue(upload.protected_file(name), f"[ota-firmada] {name} sale por --file sin comprobar")
        for name in ("ChurrOS-1.6-niri-x86_64.iso.torrent", "churros-live-niri-2.0.iso", "notas.md"):
            self.assertFalse(upload.protected_file(name), name)

    def test_main_refuses_before_asking_for_the_password(self):
        result = subprocess.run([sys.executable, str(testlib.ROOT / "scripts/upload-release.py"),
                                 "--file", "release/x86_64/updates.json"],
                                capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no se sube con --file", result.stderr)


class OtaBuildVerifiesItsSignature(unittest.TestCase):
    def test_build_checks_against_the_shipped_key(self):
        script = (testlib.ROOT / "scripts/build-churros-release.sh").read_text()
        self.assertIn('minisign -V -p "$PUBKEY" -m "$ARCH_OUT/updates.json"', script,
                      "[ota-firmada] el build deja un manifiesto que los equipos no aceptarían")
        self.assertIn("archiso/airootfs/usr/share/churros/churros-release.pubkey", script)
        test_sh = (testlib.ROOT / "scripts/cli/test.sh").read_text()
        self.assertEqual(test_sh.count("CHURROS_RELEASE_PUBKEY"), 2, "--upgrade firma con su clave desechable")
