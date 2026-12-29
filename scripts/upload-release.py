#!/usr/bin/env python3
"""
scripts/upload-release.py — Sube ficheros de release (ISOs y bundles OTA)
al servidor FileBrowser de ChurrOS (https://download.churroslinux.org/upload)
usando el protocolo TUS para soportar ficheros de cualquier tamaño a través de Cloudflare.
"""

import argparse
import base64
import getpass
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_URL = "https://download.churroslinux.org/upload"
DEFAULT_USER = "Hoyuse"
UPLOAD_RETRIES = 5  # fallos seguidos del mismo trozo antes de rendirse
DEFAULT_CHUNK_SIZE = 10 * 1024 * 1024  # 10 MB chunks (matches Cloudflare-safe limits)
# Versión de la distro (VERSION): nombres de los bundles OTA y User-Agent.
VERSION = (Path(__file__).resolve().parent.parent / "VERSION").read_text(encoding="utf-8").strip()
USER_AGENT = f"ChurrOS-ReleaseUploader/{VERSION}"
# Las sumas de las ISO se firman con la misma clave minisign que updates.json
# (#315). La clave pública está en el repositorio de GitHub y en cada ISO desde
# la 1.5: un canal distinto del servidor de descargas.
PUBKEY = Path(__file__).resolve().parent.parent / "archiso/airootfs/usr/share/churros/churros-release.pubkey"
SUMS_COMMENT = "ChurrOS ISO SHA256SUMS v{version}"


def login(base_url: str, username: str, password: str) -> str:
    login_url = f"{base_url.rstrip('/')}/api/login"
    payload = json.dumps({"username": username, "password": password}).encode("utf-8")
    req = urllib.request.Request(
        login_url,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
    )
    with urllib.request.urlopen(req) as resp:
        return resp.read().decode("utf-8").strip('"')


def tus_offset(patch_url: str, token: str) -> int | None:
    """Bytes que el servidor ya tiene de una subida TUS (HEAD), o None."""
    req = urllib.request.Request(
        patch_url,
        method="HEAD",
        headers={"X-Auth": token, "Tus-Resumable": "1.0.0", "User-Agent": USER_AGENT},
    )
    try:
        with urllib.request.urlopen(req) as resp:
            value = resp.headers.get("Upload-Offset")
            return int(value) if value is not None else None
    except (urllib.error.URLError, OSError, ValueError):
        return None


def upload_tus(base_url: str, token: str, local_path: Path, remote_dest_path: str, chunk_size: int = DEFAULT_CHUNK_SIZE):
    file_size = local_path.stat().st_size
    file_name = local_path.name
    dest_path = f"{remote_dest_path.rstrip('/')}/{file_name}".lstrip("/")

    tus_endpoint = f"{base_url.rstrip('/')}/api/tus/{dest_path}?override=true"
    
    print(f"\n[upload] Subiendo: {file_name} ({file_size / (1024*1024):.2f} MB)")
    print(f"         Destino: /{dest_path}")

    # 1. Crear sesión TUS
    req = urllib.request.Request(
        tus_endpoint,
        method="POST",
        headers={
            "X-Auth": token,
            "Tus-Resumable": "1.0.0",
            "Upload-Length": str(file_size),
            "User-Agent": USER_AGENT,
        },
    )

    try:
        with urllib.request.urlopen(req) as resp:
            location = resp.headers.get("Location")
            if not location:
                raise RuntimeError("El servidor no devolvió cabecera Location en TUS POST")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Error al iniciar subida TUS ({e.code}): {body}")

    patch_url = location if location.startswith("http") else urllib.parse.urljoin(base_url, location)

    # 2. Subir chunks secuenciales con PATCH. Si un PATCH falla, el servidor
    # puede haber guardado el trozo igual (se cortó la respuesta, no el
    # envío): reintentar con el offset local daría 409 Conflict. TUS dice
    # dónde va con HEAD; se sigue desde ahí releyendo el fichero.
    offset = 0
    failures = 0
    start_time = time.time()
    with open(local_path, "rb") as f:
        while offset < file_size:
            f.seek(offset)
            chunk = f.read(chunk_size)
            if not chunk:
                break
            try:
                patch_req = urllib.request.Request(
                    patch_url,
                    data=chunk,
                    method="PATCH",
                    headers={
                        "X-Auth": token,
                        "Tus-Resumable": "1.0.0",
                        "Upload-Offset": str(offset),
                        "Content-Type": "application/offset+octet-stream",
                        "Content-Length": str(len(chunk)),
                        "User-Agent": USER_AGENT,
                    },
                )
                with urllib.request.urlopen(patch_req) as patch_resp:
                    new_offset_hdr = patch_resp.headers.get("Upload-Offset")
                    offset = int(new_offset_hdr) if new_offset_hdr else offset + len(chunk)
                failures = 0
            except Exception as err:
                failures += 1
                if failures >= UPLOAD_RETRIES:
                    raise RuntimeError(f"Error subiendo chunk en offset {offset}: {err}")
                time.sleep(2 * failures)
                server_offset = tus_offset(patch_url, token)
                if server_offset is not None:
                    if not 0 <= server_offset <= file_size:
                        raise RuntimeError(f"El servidor dice que va por el byte {server_offset} "
                                           f"de un fichero de {file_size}")
                    offset = server_offset
                continue

            percent = (offset / file_size) * 100
            elapsed = time.time() - start_time
            speed_mb = (offset / (1024 * 1024)) / elapsed if elapsed > 0 else 0
            sys.stdout.write(
                f"\r  Progreso: {percent:6.2f}% | {offset / (1024*1024):.1f}/{file_size / (1024*1024):.1f} MB | {speed_mb:.2f} MB/s"
            )
            sys.stdout.flush()

    total_time = time.time() - start_time
    print(f"\n  ✓ Completado en {total_time:.1f} s ({file_name})")


def iso_sums_files(directory: Path, version: str, text: str) -> list[Path]:
    """Escribe en `directory` las sumas de las ISO de `version`.

    `SHA256SUMS` es el de la versión actual (docs/release.md) y se reemplaza
    en cada publicación; `SHA256SUMS-<versión>` no lo pisa ninguna otra, así
    que las ISO de versiones anteriores, que siguen enlazadas en el historial
    de la web, se pueden seguir verificando. Antes solo se subía SHA256SUMS y
    las sumas de la 1.5 desaparecieron al publicar la 1.5.5. Devuelve las dos
    rutas en el orden de subida: la versionada primero.
    """
    versioned = directory / f"SHA256SUMS-{version}"
    current = directory / "SHA256SUMS"
    for path in (versioned, current):
        path.write_text(text, encoding="utf-8")
    return [versioned, current]


def sign_sums(path: Path, version: str, secret_key: Path, pubkey: Path = PUBKEY, run=subprocess.run) -> Path:
    """Firma `path` (SHA256SUMS-<versión>) con minisign y verifica la firma con
    la clave pública del repositorio antes de dar nada por bueno (#315).

    El comentario de confianza lleva la versión: una firma vieja no pasa por
    la de otra versión. Devuelve la ruta del .minisig; lanza RuntimeError si la
    firma no se puede crear o no la acepta `pubkey` (otra clave privada).
    """
    signature = path.with_name(path.name + ".minisig")
    comment = SUMS_COMMENT.format(version=version)
    signed = run(["minisign", "-S", "-s", str(secret_key), "-m", str(path), "-x", str(signature),
                  "-t", comment])
    if signed.returncode != 0 or not signature.is_file():
        raise RuntimeError(f"minisign no firmó {path.name}")
    problem = sums_signature_problem(path.read_text(encoding="utf-8"), signature.read_text(encoding="utf-8"),
                                     version, pubkey, run=run)
    if problem:
        signature.unlink(missing_ok=True)
        raise RuntimeError(problem)
    return signature


def sums_signature_problem(sums: str, signature: str, version: str, pubkey: Path = PUBKEY,
                           run=subprocess.run) -> str | None:
    """None si `signature` firma `sums` con `pubkey` y su comentario de
    confianza es el de `version`; si no, el motivo."""
    import tempfile
    comment = SUMS_COMMENT.format(version=version)
    with tempfile.TemporaryDirectory() as tmp:
        sums_path, sig_path = Path(tmp) / "SHA256SUMS", Path(tmp) / "SHA256SUMS.minisig"
        sums_path.write_text(sums, encoding="utf-8")
        sig_path.write_text(signature, encoding="utf-8")
        verified = run(["minisign", "-V", "-p", str(pubkey), "-m", str(sums_path), "-x", str(sig_path)],
                       capture_output=True, text=True)
    if verified.returncode != 0:
        return f"la firma de SHA256SUMS-{version} no es válida con {pubkey.name}: {(verified.stderr or '').strip()}"
    if f"Trusted comment: {comment}" not in verified.stdout:
        return f"la firma de SHA256SUMS-{version} no lleva el comentario «{comment}»"
    return None


def signed_sums_files(directory: Path, version: str, text: str, sign) -> list[Path]:
    """Las sumas de `iso_sums_files` y su firma, en el orden de subida.

    `sign(ruta) -> ruta.minisig`. SHA256SUMS y SHA256SUMS-<versión> tienen el
    mismo contenido, así que la misma firma vale para los dos.
    """
    versioned, current = iso_sums_files(directory, version, text)
    signature = sign(versioned)
    current_signature = directory / "SHA256SUMS.minisig"
    current_signature.write_bytes(signature.read_bytes())
    return [versioned, signature, current, current_signature]


def iso_sums_text(files: list[Path]) -> str:
    """Contenido de SHA256SUMS para `files`: «<sha256>  <nombre>» por línea."""
    import hashlib
    lines = []
    for p in files:
        digest = hashlib.sha256()
        with p.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                digest.update(chunk)
        lines.append(f"{digest.hexdigest()}  {p.name}\n")
    return "".join(lines)


# ChurrOS-<versión>-<edición>-<arch>.iso (docs/release.md).
ISO_NAME = re.compile(r"ChurrOS-(?P<version>\d+(?:\.\d+)+)-(?P<edition>[a-z]+)-(?P<arch>x86_64|aarch64|i686)\.iso")
EDITIONS = ("niri", "xfce", "server", "pi")


def read_iso_identity(iso: Path) -> dict:
    """Lo que dice la propia ISO, sin montarla ni extraerla (#344).

    airootfs.sfs está contiguo dentro de la imagen ISO 9660: xorriso da su
    primer bloque y unsquashfs lee ficheros sueltos con ese desplazamiento.
    Devuelve {"archs": [arquitecturas con airootfs.sfs], "version": VERSION_ID
    de os-release, "edition": /etc/churros-edition} (None si falta).
    """
    report = subprocess.run(["xorriso", "-indev", str(iso), "-find", "/", "-name", "airootfs.sfs",
                             "-exec", "report_lba", "--"], capture_output=True, text=True).stdout
    sfs = {path.split("/")[-2]: int(lba) for lba, path in
           re.findall(r"File data lba:\s*\d+\s*,\s*(\d+)\s*,\s*\d+\s*,\s*\d+\s*,\s*'(/[^']+/airootfs\.sfs)'", report)}
    identity = {"archs": sorted(sfs), "version": None, "edition": None}
    if len(sfs) != 1:
        return identity

    def cat(path: str) -> str | None:
        result = subprocess.run(["unsquashfs", "-o", str(next(iter(sfs.values())) * 2048), "-cat", str(iso), path],
                                capture_output=True, text=True)
        return result.stdout if result.returncode == 0 else None

    os_release = dict(re.findall(r'^(\w+)="?([^"\n]*)"?$', cat("/etc/os-release") or "", re.M))
    identity["version"] = os_release.get("VERSION_ID")
    identity["edition"] = (cat("/etc/churros-edition") or "").strip() or None
    return identity


def iso_problems(name: str, version: str, identity: dict) -> list[str]:
    """Qué no cuadra entre el nombre de la ISO, la versión que se publica y su contenido."""
    match = ISO_NAME.fullmatch(name)
    if not match:
        return [f"{name}: el nombre no es ChurrOS-<versión>-<edición>-<arch>.iso"]
    problems = []
    if match["version"] != version:
        problems.append(f"{name}: el nombre dice {match['version']}, pero se publica la {version}")
    if match["edition"] not in EDITIONS:
        problems.append(f"{name}: edición desconocida '{match['edition']}' (válidas: {', '.join(EDITIONS)})")
    if identity["archs"] != [match["arch"]]:
        problems.append(f"{name}: dentro hay airootfs para {identity['archs'] or 'ninguna arquitectura'}, "
                        f"no solo para {match['arch']}")
    if identity["version"] != match["version"]:
        problems.append(f"{name}: su os-release dice VERSION_ID={identity['version']}")
    if identity["edition"] != match["edition"]:
        problems.append(f"{name}: su /etc/churros-edition dice {identity['edition']}")
    return problems


def read_iso_pkglist(iso: Path) -> tuple[str | None, str | None]:
    """(ruta dentro de la ISO, contenido) de pkglist.<arch>.txt (#339).

    mkarchiso lo escribe en /<install_dir>/ desde la base de pacman del
    airootfs ya construido: es el contenido real de la imagen, no las listas
    fuente de archiso/packages.*. Se extrae sin montar la ISO.
    """
    found = subprocess.run(["xorriso", "-indev", str(iso), "-find", "/", "-name", "pkglist.*.txt"],
                           capture_output=True, text=True).stdout
    paths = re.findall(r"^'(/[^/']+/pkglist\.[a-z0-9_]+\.txt)'$", found, re.M)
    if len(paths) != 1:
        return None, None
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "pkglist.txt"
        subprocess.run(["xorriso", "-osirrox", "on", "-indev", str(iso), "-extract", paths[0], str(out)],
                       capture_output=True, text=True)
        return paths[0], (out.read_text(encoding="utf-8") if out.is_file() else None)


# «nombre versión» como lo escribe `pacman -Q`: sin rutas ni espacios de más.
PKGLIST_LINE = re.compile(r"[a-z0-9@._+-]+ [0-9A-Za-z.:_+~-]+")


def packages_name(iso_name: str) -> str:
    """ChurrOS-1.5.7-niri-x86_64.iso -> ChurrOS-1.5.7-niri-x86_64.paquetes.txt"""
    return iso_name.removesuffix(".iso") + ".paquetes.txt"


def packages_inventory(iso_name: str, sha256: str, source: str | None, pkglist: str | None) -> tuple[str, list[str]]:
    """Inventario de paquetes de una ISO, ligado a su nombre, versión, arquitectura y hash (#339).

    Devuelve (texto, problemas); con problemas el texto va vacío y no se publica.
    """
    match = ISO_NAME.fullmatch(iso_name)
    if not match:
        return "", [f"{iso_name}: el nombre no es ChurrOS-<versión>-<edición>-<arch>.iso"]
    if not pkglist or not source:
        return "", [f"{iso_name}: no tiene pkglist.<arch>.txt (¿no la construyó mkarchiso?)"]
    problems = []
    if not source.endswith(f"/pkglist.{match['arch']}.txt"):
        problems.append(f"{iso_name}: su lista es {source}, no la de {match['arch']}")
    lines = [line for line in pkglist.splitlines() if line.strip()]
    bad = [line for line in lines if not PKGLIST_LINE.fullmatch(line)]
    problems += [f"{iso_name}: línea que no es «paquete versión»: {line!r}" for line in bad[:5]]
    names = [line.split()[0] for line in lines]
    problems += [f"{iso_name}: {name} aparece {names.count(name)} veces"
                 for name in sorted(set(names)) if names.count(name) > 1]
    if not lines:
        problems.append(f"{iso_name}: la lista de paquetes está vacía")
    if problems:
        return "", problems
    header = (f"# Paquetes de {iso_name}\n"
              f"# Versión {match['version']}, edición {match['edition']}, arquitectura {match['arch']}\n"
              f"# SHA-256 de la ISO: {sha256}\n"
              f"# Sacado de la propia ISO ({source}, la base de pacman del sistema Live).\n"
              f"# Calamares (se instala sin pacman) y los programas de ChurrOS no son paquetes y no aparecen.\n"
              f"# {len(lines)} paquetes, «nombre versión»:\n")
    return header + "\n".join(sorted(lines)) + "\n", []


def provenance_problems(iso_name: str, sha256: str, text: str) -> list[str]:
    """¿La procedencia que escribió build.sh (#335) es la de esta ISO?

    La liga el sha256: un fichero de otro build, o de otra edición renombrado,
    no se publica junto a esta ISO.
    """
    match = ISO_NAME.fullmatch(iso_name)
    fields = dict(line.split(": ", 1) for line in text.splitlines()
                  if ": " in line and not line.startswith(("#", " ")))
    expected = {"sha256": sha256}
    if match:
        expected.update(version=match["version"], edicion=match["edition"], arquitectura=match["arch"])
    return [f"{provenance_name(iso_name)}: {key} es {fields.get(key)!r}, no {value!r}"
            for key, value in expected.items() if fields.get(key) != value]


def provenance_name(iso_name: str) -> str:
    """ChurrOS-1.5.7-niri-x86_64.iso -> ChurrOS-1.5.7-niri-x86_64.procedencia.txt"""
    return iso_name.removesuffix(".iso") + ".procedencia.txt"


def iso_provenances(files: list[Path], sums: str) -> tuple[list[Path], list[str], list[str]]:
    """(procedencias que se suben, problemas, ISO sin procedencia)."""
    digests = {name: digest for digest, name in (line.split("  ", 1) for line in sums.splitlines() if "  " in line)}
    found, problems, missing = [], [], []
    for iso in files:
        record = iso.with_name(provenance_name(iso.name))
        if not record.is_file():
            missing.append(iso.name)
            continue
        wrong = provenance_problems(iso.name, digests.get(iso.name, ""), record.read_text(encoding="utf-8"))
        problems += wrong
        if not wrong:
            found.append(record)
    return found, problems, missing


def iso_inventories(files: list[Path], sums: str, directory: Path) -> tuple[list[Path], list[str]]:
    """Escribe en `directory` el inventario de cada ISO; (rutas, problemas)."""
    digests = {name: digest for digest, name in (line.split("  ", 1) for line in sums.splitlines() if "  " in line)}
    written, problems = [], []
    for iso in files:
        text, found = packages_inventory(iso.name, digests.get(iso.name, ""), *read_iso_pkglist(iso))
        problems += found
        if text:
            path = directory / packages_name(iso.name)
            path.write_text(text, encoding="utf-8")
            written.append(path)
    return written, problems


def sums_problems(text: str, names: list[str]) -> list[str]:
    """SHA256SUMS: cada ISO que se sube exactamente una vez y nada más."""
    problems, seen = [], []
    for line in text.splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (\S+)", line)
        if not match:
            problems.append(f"SHA256SUMS: línea mal formada: {line!r}")
            continue
        seen.append(match[2])
    for name in sorted(set(seen)):
        if seen.count(name) > 1:
            problems.append(f"SHA256SUMS: {name} aparece {seen.count(name)} veces")
        if name not in names:
            problems.append(f"SHA256SUMS: {name} no está entre las ISO que se suben")
    problems += [f"SHA256SUMS: falta {name}" for name in names if name not in seen]
    return problems


DOWNLOAD_BASE = "https://download.churroslinux.org/"
EDITION_TITLES = {"niri": "Niri", "xfce": "XFCE", "server": "Server", "pi": "Raspberry Pi Lite"}


def probe(url: str, method: str = "HEAD", attempts: int = 4) -> tuple[int, str, int]:
    """(código HTTP, cuerpo si es GET, Content-Length) de una URL del servidor.

    Un 5xx se reintenta con espera: el servidor da 503 cuando está ocupado y eso
    no significa que falte el fichero. Un 404 se devuelve tal cual.
    """
    status, body, length = 0, "", 0
    for attempt in range(attempts):
        request = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                status = response.status
                length = int(response.headers.get("Content-Length") or 0)
                body = response.read().decode("utf-8", "replace") if method == "GET" else ""
        except urllib.error.HTTPError as error:
            status, body, length = error.code, "", 0
        except (urllib.error.URLError, TimeoutError) as error:
            status, body, length = 0, str(error), 0
        if 0 < status < 500:
            break
        time.sleep(5 * (attempt + 1))
    return status, body, length


def human_size(size: int) -> str:
    return f"{size / 1024 ** 3:.1f} GiB".replace(".", ",")


def release_notes(version: str, isos: list[tuple[str, int]], sums: str, inventories: dict[str, str],
                  probe=probe, check_signature=sums_signature_problem) -> tuple[str, list[str]]:
    """Sección «Descargas» de las notas de la GitHub Release (#340).

    Las ISO no caben en GitHub (2 GiB): la release las enlaza en el servidor
    oficial, la única ubicación fuente, nunca en artefactos de un workflow.
    Antes de escribir nada comprueba que cada enlace existe con el tamaño de la
    ISO local, que su inventario de paquetes (`inventories`, nombre de ISO ->
    texto) está publicado igual que el local (#339) y que el
    SHA256SUMS-<versión> del servidor es el local y su .minisig lo firma la
    clave pública del repositorio (#315). Devuelve
    (markdown, problemas); con algún problema el markdown va vacío.
    """
    names = [name for name, _ in isos]
    problems = sums_problems(sums, names)
    digests = {name: digest for digest, name in (line.split("  ", 1) for line in sums.splitlines() if "  " in line)}
    rows = []
    for name, size in isos:
        match = ISO_NAME.fullmatch(name)
        if not match or match["version"] != version:
            problems.append(f"{name}: no es una ISO de la versión {version} (ChurrOS-{version}-<edición>-<arch>.iso)")
            continue
        url = DOWNLOAD_BASE + urllib.parse.quote(name)
        status, _, length = probe(url, "HEAD")
        if status != 200:
            problems.append(f"{url}: HTTP {status or 'sin respuesta'}")
        elif length != size:
            problems.append(f"{url}: el servidor tiene {length} bytes y la ISO local {size}")
        packages_url = DOWNLOAD_BASE + urllib.parse.quote(packages_name(name))
        status, served_packages, _ = probe(packages_url, "GET")
        if status != 200:
            problems.append(f"{packages_url}: HTTP {status or 'sin respuesta'}")
        elif served_packages != inventories.get(name):
            problems.append(f"{packages_url}: no es el inventario de la ISO local")
        rows.append(f"| {EDITION_TITLES.get(match['edition'], match['edition'])} | {match['arch']} "
                    f"| [{name}]({url}) | {human_size(size)} | [lista]({packages_url}) | `{digests.get(name, '?')}` |")
    sums_name = f"SHA256SUMS-{version}"
    sums_url = DOWNLOAD_BASE + sums_name
    status, served, _ = probe(sums_url, "GET")
    if status != 200:
        problems.append(f"{sums_url}: HTTP {status or 'sin respuesta'}")
    elif served != sums:
        problems.append(f"{sums_url}: no coincide con las sumas de las ISO locales")
    status, served_signature, _ = probe(sums_url + ".minisig", "GET")
    if status != 200:
        problems.append(f"{sums_url}.minisig: HTTP {status or 'sin respuesta'}")
    else:
        problem = check_signature(sums, served_signature, version)
        if problem:
            problems.append(f"{sums_url}.minisig: {problem}")
    pubkey = PUBKEY.read_text(encoding="utf-8").splitlines()[-1].strip()
    if problems:
        return "", problems
    notes = f"""## Descargas

Las ISO pesan más de 2 GiB, el límite de GitHub Releases: se descargan del servidor oficial y esta release solo las enlaza.

| Edición | Arquitectura | ISO | Tamaño | Paquetes | SHA-256 |
|---|---|---|---|---|---|
{chr(10).join(rows)}

Sumas de esta versión: [{sums_name}]({sums_url}) y su firma [{sums_name}.minisig]({sums_url}.minisig). Para comprobar la descarga, con la ISO y esos dos ficheros en la misma carpeta:

```bash
minisign -Vm {sums_name} -P {pubkey}
sha256sum -c {sums_name} --ignore-missing
```

La primera orden tiene que decir `Signature and comment signature verified` y `Trusted comment: {SUMS_COMMENT.format(version=version)}`. La clave pública es la de [`churros-release.pubkey`](https://github.com/ChurrOS-GNU-Linux/ChurrOS/blob/main/archiso/airootfs/usr/share/churros/churros-release.pubkey) del repositorio, la misma que firma las actualizaciones: así la firma no depende solo del servidor de descargas.

La lista de paquetes de cada ISO sale de la propia imagen. Para ver qué cambió respecto a otra versión: `diff <(grep -v '^#' vieja.paquetes.txt) <(grep -v '^#' nueva.paquetes.txt)`.
"""
    return notes, []


MIGRATION_COMMENT = "ChurrOS migration manifest"
OTA_COMMENT = "ChurrOS utilities v{version} {arch}"

# Lo que solo sale por su camino comprobado (--ota-only, --migration-only o
# las ISO): con --file se subiría sin mirar la firma ni las sumas.
PROTECTED_NAMES = re.compile(
    r"^(updates\.json|migration\.json|SHA256SUMS.*|.*\.minisig|churros-utils.*\.tar\.zst|churros-rootfs-.*\.tar\.zst)$")


# Lo mismo que acepta churros-update-utils: un nombre, nunca una ruta.
BUNDLE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.tar\.zst")


def protected_file(name: str) -> bool:
    return bool(PROTECTED_NAMES.match(name))


def sha256_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(8 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ota_problems(directory: Path, version: str, arch: str, pubkey: Path = PUBKEY,
                 run=subprocess.run) -> tuple[list[Path], list[str]]:
    """Bundles OTA a subir (manifiesto el último) o qué falla.

    Lo deja scripts/build-churros-release.sh. Antes de conectar: firma de la
    clave de releases con su comentario de confianza, versión y arquitectura
    del manifiesto, y cada bundle presente con el SHA-256 del manifiesto.
    Sin esto se publicaba una actualización que ningún equipo aceptaría (o,
    con --file, un manifiesto sin firmar).
    """
    manifest = directory / "updates.json"
    signature = directory / "updates.json.minisig"
    problems = [f"falta {p}" for p in (manifest, signature) if not p.is_file()]
    if problems:
        return [], problems
    result = run(["minisign", "-V", "-p", str(pubkey), "-m", str(manifest), "-x", str(signature)],
                 capture_output=True, text=True)
    comment = OTA_COMMENT.format(version=version, arch=arch)
    if result.returncode != 0 or f"Trusted comment: {comment}" not in result.stdout:
        problems.append(f"{signature.name} no verifica con {pubkey} como «{comment}»")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if data.get("version") != version:
        problems.append(f"{manifest} es de la versión {data.get('version')}, no de la {version}")
    if data.get("arch") != arch:
        problems.append(f"{manifest} es de {data.get('arch')}, no de {arch}")
    entries = [("general", {"file": data.get("file"), "sha256": data.get("sha256")}),
               *sorted((data.get("editions") or {}).items())]
    files = []
    for name, entry in entries:
        if not BUNDLE_NAME.fullmatch(str(entry.get("file") or "")):
            problems.append(f"{name}: nombre de bundle inválido en el manifiesto: {entry.get('file')!r}")
            continue
        path = directory / entry["file"]
        if not path.is_file():
            problems.append(f"{name}: falta {path}")
        elif sha256_file(path) != entry.get("sha256"):
            problems.append(f"{name}: {path.name} no tiene el SHA-256 del manifiesto")
        elif path not in files:
            files.append(path)
    return [*files, signature, manifest], problems



def migration_problems(directory: Path, pubkey: Path = PUBKEY, run=subprocess.run) -> tuple[list[Path], list[str]]:
    """Ficheros de la migración a subir (el manifiesto el último) o qué falla.

    Lo deja debian/migration/build-migration-release.sh. Se comprueba antes de
    conectar: firma de la clave de releases con el comentario de migración,
    y cada fichero del manifiesto presente con su tamaño y su SHA-256.
    """
    manifest = directory / "migration.json"
    signature = directory / "migration.json.minisig"
    problems = [f"falta {p}" for p in (manifest, signature) if not p.is_file()]
    if problems:
        return [], problems
    result = run(["minisign", "-V", "-p", str(pubkey), "-m", str(manifest), "-x", str(signature)],
                 capture_output=True, text=True)
    if result.returncode != 0 or f"Trusted comment: {MIGRATION_COMMENT}" not in result.stdout:
        problems.append(f"{signature.name} no verifica con {pubkey} como manifiesto de migración")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    files = []
    for edition, entry in sorted(data.get("editions", {}).items()):
        if not BUNDLE_NAME.fullmatch(str(entry.get("file", ""))):
            problems.append(f"{edition}: nombre de fichero inválido en el manifiesto: {entry.get('file')!r}")
            continue
        path = directory / str(entry.get("file", ""))
        if not path.is_file():
            problems.append(f"{edition}: falta {path}")
            continue
        if path.stat().st_size != entry.get("size"):
            problems.append(f"{edition}: {path.name} no tiene el tamaño del manifiesto")
            continue
        if sha256_file(path) != entry.get("sha256"):
            problems.append(f"{edition}: {path.name} no tiene el SHA-256 del manifiesto")
            continue
        files.append(path)
    if not files and not problems:
        problems.append("el manifiesto no tiene ediciones")
    return [*files, signature, manifest], problems


def upload_migration(base_url: str, token: str, files: list[Path], arch: str) -> None:
    dest = f"churros/{arch}"
    print(f"\n==> Subiendo la migración a /{dest}/ (el manifiesto el último)...")
    for p in files:
        upload_tus(base_url, token, p, dest)


def main():
    parser = argparse.ArgumentParser(description="Sube ficheros de release a download.churroslinux.org")
    parser.add_argument("--url", default=DEFAULT_URL, help=f"URL base de FileBrowser (def: {DEFAULT_URL})")
    parser.add_argument("--user", default=DEFAULT_USER, help=f"Usuario (def: {DEFAULT_USER})")
    # Nunca una contraseña por defecto en el código: el repositorio es público.
    parser.add_argument("--password", default=os.getenv("CHURROS_UPLOAD_PASSWORD"),
                        help="Contraseña (o CHURROS_UPLOAD_PASSWORD; si falta, se pregunta)")
    parser.add_argument("--arch", default="x86_64", help="Arquitectura de los bundles OTA (def: x86_64)")
    parser.add_argument("--ota-only", action="store_true", help="Solo subir bundles OTA (/churros/)")
    parser.add_argument("--iso-only", action="store_true", help="Solo subir ISOs y sumas a la raíz (/)")
    parser.add_argument("--migration-only", action="store_true",
                        help="Solo subir la migración a ChurrOS 2.0 (release/migration/<arch>/ -> /churros/<arch>/; "
                             "docs/migracion-arch-debian.md)")
    parser.add_argument("--file", help="Subir un fichero específico")
    parser.add_argument("--dest", default="", help="Directorio remoto de destino para --file (def: raíz)")
    parser.add_argument("--packages-only", action="store_true",
                        help="Solo generar y subir el inventario de paquetes de las ISO de esta versión (#339)")
    parser.add_argument("--release-notes", action="store_true",
                        help="No sube nada: comprueba en el servidor las ISO de esta versión y escribe en la "
                             "salida la sección «Descargas» de las notas de la GitHub Release")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent

    if args.release_notes:
        files = sorted((repo_root / "release" / "iso").glob(f"ChurrOS-{VERSION}-*.iso"))
        if not files:
            print(f"Error: no hay ISO de la {VERSION} en release/iso/", file=sys.stderr)
            sys.exit(1)
        print(f"==> Calculando el SHA-256 de {len(files)} ISO y comprobando el servidor...", file=sys.stderr)
        import tempfile
        sums = iso_sums_text(files)
        with tempfile.TemporaryDirectory() as tmp:
            written, problems = iso_inventories(files, sums, Path(tmp))
            inventories = {path.name: path.read_text(encoding="utf-8") for path in written}
        inventories = {iso.name: inventories.get(packages_name(iso.name), "") for iso in files}
        if not problems:
            notes, problems = release_notes(VERSION, [(p.name, p.stat().st_size) for p in files], sums, inventories)
        if problems:
            print("Error: no se escriben las notas:\n  " + "\n  ".join(problems), file=sys.stderr)
            sys.exit(1)
        print(notes, end="")
        return

    # Las sumas de las ISO se firman antes de subir nada (#315): sin la clave
    # privada no se publica ninguna ISO sin firma.
    secret_key = os.getenv("CHURROS_RELEASE_SECRET_KEY")
    if not args.ota_only and not args.packages_only and not args.file and not args.migration_only:
        if not secret_key or not Path(secret_key).is_file():
            print("Error: para subir las ISO, CHURROS_RELEASE_SECRET_KEY tiene que apuntar a la clave minisign "
                  "privada (la misma que firma updates.json; docs/release.md)", file=sys.stderr)
            sys.exit(1)

    # Nada firmado sale por --file: ni manifiestos, ni firmas, ni sumas, ni
    # bundles. Cada uno tiene su camino, que comprueba la firma.
    if args.file and protected_file(Path(args.file).name):
        print(f"Error: {Path(args.file).name} no se sube con --file (no se comprobaría su firma): "
              "usa --ota-only, --migration-only o la subida de las ISO", file=sys.stderr)
        sys.exit(1)

    # Los bundles OTA se comprueban enteros antes de pedir la contraseña.
    upload_ota = not (args.iso_only or args.packages_only or args.migration_only or args.file)
    ota_files = []
    if upload_ota:
        ota_files, problems = ota_problems(repo_root / "release" / args.arch, VERSION, args.arch)
        if problems:
            print("Error: no se sube la actualización:\n  " + "\n  ".join(problems), file=sys.stderr)
            sys.exit(1)

    # La migración se comprueba entera antes de pedir la contraseña.
    migration_files = []
    if args.migration_only:
        migration_files, problems = migration_problems(repo_root / "release" / "migration" / args.arch)
        if problems:
            print("Error: no se sube la migración:\n  " + "\n  ".join(problems), file=sys.stderr)
            sys.exit(1)

    if not args.password:
        args.password = getpass.getpass(f"Contraseña de {args.user} en {args.url}: ")

    print(f"==> Conectando a {args.url} como '{args.user}'...")
    token = login(args.url, args.user, args.password)
    print("✓ Autenticación exitosa.")

    if args.migration_only:
        upload_migration(args.url, token, migration_files, args.arch)
        return

    if args.file:
        path = Path(args.file)
        if not path.is_file():
            print(f"Error: {path} no existe", file=sys.stderr)
            sys.exit(1)
        upload_tus(args.url, token, path, args.dest)
        return

    # Bundles OTA (scripts/build-churros-release.sh -> release/<arch>/).
    # churros-update-utils 1.5+ los lee de /churros/<arch>/ y exige
    # updates.json.minisig. La 1.4 (sin clave pública) lee /churros/ y solo
    # comprueba el sha256: se publica también ahí para que pueda actualizar.
    if upload_ota:
        destinations = [f"churros/{args.arch}"] + (["churros"] if args.arch == "x86_64" else [])
        for dest in destinations:
            print(f"\n==> Subiendo bundles OTA a /{dest}/...")
            # El manifiesto al final: nadie lo ve antes de que estén los bundles.
            for p in ota_files:
                upload_tus(args.url, token, p, dest)

    # Subida de ISOs a la raíz (/)
    if not args.ota_only:
        iso_dir = repo_root / "release" / "iso"
        if not iso_dir.is_dir():
            print(f"\n! Aviso: {iso_dir} no existe todavía.")
        else:
            # Solo las ISO de esta versión (ChurrOS-<versión>-<edición>-<arch>.iso).
            files = sorted(iso_dir.glob(f"ChurrOS-{VERSION}-*.iso"))
            if not files:
                print(f"\n! Aviso: no hay ISOs en {iso_dir} todavía.")
            else:
                # SHA256SUMS cubre solo las ISO de esta versión (docs/release.md):
                # se genera aquí para no subir el de una versión anterior.
                import tempfile
                lines = iso_sums_text(files).splitlines(keepends=True)
                # Antes de subir nada: cada ISO es lo que dice su nombre (#344).
                problems = []
                for p in files:
                    problems += iso_problems(p.name, VERSION, read_iso_identity(p))
                problems += sums_problems("".join(lines), [p.name for p in files])
                with tempfile.TemporaryDirectory() as tmp:
                    inventories, found = iso_inventories(files, "".join(lines), Path(tmp))
                    problems += found
                    provenances, found, without = iso_provenances(files, "".join(lines))
                    problems += found
                    for name in without:
                        print(f"! Aviso: {name} no tiene {provenance_name(name)} (lo escribe build.sh desde #335)")
                    if problems:
                        print("\nError: no se sube ninguna ISO:\n  " + "\n  ".join(problems), file=sys.stderr)
                        sys.exit(1)
                    print(f"✓ {len(files)} ISO comprobadas: nombre, versión, edición y arquitectura cuadran con su contenido")
                    signed = []
                    if not args.packages_only:
                        print("\n==> Firmando las sumas con minisign (pide la contraseña de la clave)...")
                        try:
                            signed = signed_sums_files(
                                Path(tmp), VERSION, "".join(lines),
                                lambda path: sign_sums(path, VERSION, Path(secret_key)))
                        except RuntimeError as error:
                            print(f"\nError: no se sube ninguna ISO: {error}", file=sys.stderr)
                            sys.exit(1)
                        print(f"✓ SHA256SUMS-{VERSION} firmado y verificado con {PUBKEY.name}")
                    if not args.packages_only:
                        print("\n==> Subiendo ISOs a /...")
                        for p in files:
                            upload_tus(args.url, token, p, "")
                    print("\n==> Subiendo los inventarios de paquetes y las procedencias a /...")
                    for record in (*inventories, *provenances):
                        upload_tus(args.url, token, record, "")
                    if not args.packages_only:
                        print("\n==> Subiendo sumas de verificación a /...")
                        print("".join(lines), end="")
                        for sums in signed:
                            upload_tus(args.url, token, sums, "")

    print("\n✓ Proceso de subida finalizado con éxito.")


if __name__ == "__main__":
    main()
