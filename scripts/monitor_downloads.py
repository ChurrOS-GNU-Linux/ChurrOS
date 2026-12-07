#!/usr/bin/env python3
"""Read-only monthly check of the published ChurrOS ISO index and checksums."""
from __future__ import annotations

import hashlib
from html.parser import HTMLParser
import http.client
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urljoin, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

BASE_URL = "https://download.churroslinux.org/"
PUBLIC_KEY = Path("archiso/airootfs/usr/share/churros/churros-release.pubkey")
USER_AGENT = "ChurrOS-download-monitor/1.0 (+https://github.com/ChurrOS-GNU-Linux/ChurrOS)"
MAX_METADATA = 1024 * 1024
RETRIES = 3
RETRYABLE_HTTP = {408, 425, 429, 500, 502, 503, 504}
DIGEST_RE = re.compile(r"^([0-9a-fA-F]{64})[ \t]+\*?([^\s]+)$")
VERSIONED_SUMS_RE = re.compile(r"^SHA256SUMS-(\d+(?:\.\d+)+)$")
ISO_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*\.iso$")


class MonitorError(RuntimeError):
    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category


class Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.names: set[str] = set()
        self.targets: dict[str, set[str]] = {}

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "a":
            return
        href = dict(attrs).get("href")
        if not href:
            return
        resolved = urljoin(BASE_URL, href)
        name = unquote(Path(urlparse(resolved).path).name)
        if name:
            self.names.add(name)
            self.targets.setdefault(name, set()).add(resolved)

    def links_to(self, filename: str) -> bool:
        expected = urljoin(BASE_URL, quote(filename))
        return self.targets.get(filename) == {expected}


def is_official_https_url(url: str) -> bool:
    try:
        target = urlparse(url)
        return (target.scheme == "https"
                and target.hostname == urlparse(BASE_URL).hostname
                and target.port in (None, 443))
    except ValueError:
        return False


class OfficialRedirectHandler(HTTPRedirectHandler):
    """Reject an off-host or non-HTTPS redirect before urllib sends it."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target_url = urljoin(req.full_url, newurl)
        if not is_official_https_url(target_url):
            raise MonitorError("integrity", f"redirección HTTP bloqueada antes de solicitarla: {target_url}")
        return super().redirect_request(req, fp, code, msg, headers, target_url)


def open_official(request: Request, timeout: int):
    opener = build_opener(OfficialRedirectHandler())
    return opener.open(request, timeout=timeout)


def check_content_length(received: int, declared: str | None, url: str) -> None:
    if declared is None:
        return
    try:
        expected = int(declared)
    except ValueError as exc:
        raise ConnectionError(f"Content-Length inválido para {url}") from exc
    if expected < 0 or received != expected:
        raise ConnectionError(f"transferencia incompleta: {received} de {expected} bytes en {url}")


def latest_manifest_name(names: set[str]) -> tuple[str, str]:
    """Choose the newest versioned manifest, then require its matching signature."""
    candidates = []
    for name in names:
        match = VERSIONED_SUMS_RE.fullmatch(name)
        if match:
            version = tuple(int(part) for part in match.group(1).split("."))
            candidates.append((version, name))
    if not candidates:
        raise MonitorError("availability", "el índice no publica un manifiesto SHA256SUMS versionado")
    _, manifest = max(candidates)
    signature = manifest + ".minisig"
    if signature not in names:
        raise MonitorError("manifest", f"falta la firma publicada del manifiesto más reciente: {signature}")
    return manifest, signature


def parse_manifest(text: str) -> dict[str, str]:
    """Parse sha256sum format, rejecting duplicate or unsafe filenames."""
    entries: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        match = DIGEST_RE.fullmatch(line.strip())
        if not match:
            raise MonitorError("manifest", f"línea {number} del manifiesto tiene formato inválido")
        digest, name = match.groups()
        if not ISO_NAME_RE.fullmatch(name) or name in {".", ".."}:
            raise MonitorError("manifest", f"nombre de archivo no permitido en el manifiesto: {name!r}")
        if name in entries:
            raise MonitorError("manifest", f"nombre duplicado en el manifiesto: {name}")
        entries[name] = digest.lower()
    if not entries:
        raise MonitorError("manifest", "el manifiesto firmado no declara ninguna ISO")
    return entries


def sha256_chunks(chunks) -> tuple[str, int]:
    hasher = hashlib.sha256()
    size = 0
    for chunk in chunks:
        if chunk:
            hasher.update(chunk)
            size += len(chunk)
    return hasher.hexdigest(), size


def fetch_bytes(url: str, max_bytes: int = MAX_METADATA) -> bytes:
    last_error = "sin detalle"
    for attempt in range(1, RETRIES + 1):
        try:
            req = Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
            with open_official(req, timeout=60) as response:
                if not is_official_https_url(response.geturl()):
                    raise MonitorError("manifest", f"redirección fuera del host oficial: {response.geturl()}")
                body = response.read(max_bytes + 1)
                if len(body) > max_bytes:
                    raise MonitorError("manifest", f"metadatos demasiado grandes: {url}")
                check_content_length(len(body), response.headers.get("Content-Length"), url)
                return body
        except MonitorError:
            raise
        except HTTPError as exc:
            last_error = f"HTTP {exc.code} en {url}"
            if exc.code not in RETRYABLE_HTTP:
                raise MonitorError("availability", last_error) from exc
        except (URLError, TimeoutError, socket.timeout, http.client.HTTPException, OSError) as exc:
            last_error = f"{type(exc).__name__} en {url}: {exc}"
        if attempt < RETRIES:
            time.sleep(2 ** (attempt - 1))
    raise MonitorError("availability", f"falló tras {RETRIES} intentos: {last_error}")


def verify_signature(manifest: bytes, signature: bytes, public_key: Path) -> None:
    if not public_key.is_file():
        raise MonitorError("manifest", f"no se encontró la clave pública del repositorio: {public_key}")
    with tempfile.TemporaryDirectory(prefix="churros-download-monitor-") as tmp:
        root = Path(tmp)
        manifest_path, signature_path = root / "SHA256SUMS", root / "SHA256SUMS.minisig"
        manifest_path.write_bytes(manifest)
        signature_path.write_bytes(signature)
        try:
            result = subprocess.run(
                ["minisign", "-Vm", str(manifest_path), "-x", str(signature_path), "-p", str(public_key)],
                capture_output=True, text=True, timeout=30, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise MonitorError("monitor", f"no se pudo ejecutar minisign: {exc}") from exc
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()[:500]
            raise MonitorError("manifest", f"firma minisign no válida: {detail}")


def download_sha256(url: str) -> tuple[str, int]:
    """Stream a public ISO into SHA-256 without storing it or changing the origin."""
    last_error = "sin detalle"
    for attempt in range(1, RETRIES + 1):
        try:
            req = Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
            with open_official(req, timeout=90) as response:
                if not is_official_https_url(response.geturl()):
                    raise MonitorError("integrity", f"redirección fuera del host oficial: {response.geturl()}")
                digest, size = sha256_chunks(iter(lambda: response.read(1024 * 1024), b""))
                check_content_length(size, response.headers.get("Content-Length"), url)
                return digest, size
        except MonitorError:
            raise
        except HTTPError as exc:
            last_error = f"HTTP {exc.code} en {url}"
            if exc.code not in RETRYABLE_HTTP:
                raise MonitorError("availability", last_error) from exc
        except (URLError, TimeoutError, socket.timeout, http.client.HTTPException, OSError) as exc:
            last_error = f"{type(exc).__name__} durante la descarga de {url}: {exc}"
        if attempt < RETRIES:
            time.sleep(2 ** (attempt - 1))
    raise MonitorError("availability", f"descarga no completada tras {RETRIES} intentos: {last_error}")


def verify_file_digest(url: str, expected: str, downloader=download_sha256) -> tuple[str, int]:
    """Retry one complete read; classify a repeated mismatch as integrity, network errors as availability."""
    actual, size = downloader(url)
    if actual == expected:
        return actual, size
    retry_hash, retry_size = downloader(url)
    if retry_hash != expected:
        raise MonitorError(
            "integrity",
            f"checksum mismatch in two complete reads: manifest {expected}; reads {actual} ({size} bytes) and {retry_hash} ({retry_size} bytes)",
        )
    return retry_hash, retry_size


def write_summary(lines: list[str]) -> None:
    text = "\n".join(lines) + "\n"
    print(text, end="")
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as stream:
            stream.write(text)


def main() -> int:
    socket.setdefaulttimeout(90)
    errors: list[str] = []
    summary = ["## Monitor mensual de descargas de ChurrOS", "", f"Origen: {BASE_URL}", ""]
    try:
        index = fetch_bytes(BASE_URL).decode("utf-8", "replace")
        links = Links(); links.feed(index)
        manifest_name, signature_name = latest_manifest_name(links.names)
        summary.append(f"- Índice público accesible; último manifiesto versionado: `{manifest_name}`.")
        manifest_url, signature_url = urljoin(BASE_URL, quote(manifest_name)), urljoin(BASE_URL, quote(signature_name))
        manifest = fetch_bytes(manifest_url)
        signature = fetch_bytes(signature_url)
        verify_signature(manifest, signature, PUBLIC_KEY)
        summary.append("- Firma minisign válida con la clave pública incluida en el repositorio.")
        entries = parse_manifest(manifest.decode("ascii"))
        missing = sorted(filename for filename in entries if not links.links_to(filename))
        if missing:
            raise MonitorError("availability", "el índice no enlaza cada ISO en su URL oficial esperada: " + ", ".join(missing))
        for filename, expected in sorted(entries.items()):
            # Use the exact target found in the published index, after requiring it
            # to match the canonical official URL for this filename.
            url = next(iter(links.targets[filename]))
            try:
                actual, size = verify_file_digest(url, expected)
            except MonitorError as exc:
                label = "Integridad" if exc.category == "integrity" else "Disponibilidad/transferencia"
                errors.append(f"- **{label} ({exc.category}):** `{filename}` — {exc}")
                continue
            summary.append(f"- **OK** `{filename}` — {size:,} bytes; SHA-256 coincide con el manifiesto firmado.")
        if errors:
            summary.extend(["", "### Incidencias", *errors])
            summary.extend(["", "Una caída/transmisión incompleta se etiqueta como disponibilidad; una discrepancia persistente con el manifiesto firmado, como integridad."])
            write_summary(summary)
            return 1
    except MonitorError as exc:
        errors.append(f"- **{exc.category}:** {exc}")
    except (UnicodeDecodeError, ValueError) as exc:
        errors.append(f"- **manifest:** respuesta o manifiesto inválido: {exc}")
    if errors:
        summary.extend(["", "### Incidencias", *errors])
        write_summary(summary)
        return 1
    summary.extend(["", "Sin cambios en el contenido publicado; las sumas se calcularon en streaming y no se subió ningún archivo."])
    write_summary(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
