"""Unit tests for the read-only release download monitor; no network or ISO download."""
from __future__ import annotations

import hashlib
import http.client
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

from tests import testlib

ROOT = testlib.ROOT
SCRIPT = ROOT / "scripts/monitor_downloads.py"
spec = importlib.util.spec_from_file_location("churros_download_monitor", SCRIPT)
assert spec and spec.loader
monitor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(monitor)


class DownloadMonitorTest(unittest.TestCase):
    def test_latest_version_requires_matching_signature(self):
        names = {
            "SHA256SUMS", "SHA256SUMS.minisig",
            "SHA256SUMS-1.5.7", "SHA256SUMS-1.5.7.minisig",
            "SHA256SUMS-1.6", "SHA256SUMS-1.6.minisig",
        }
        self.assertEqual(
            monitor.latest_manifest_name(names),
            ("SHA256SUMS-1.6", "SHA256SUMS-1.6.minisig"),
            "[download-monitor-latest-signed-manifest]",
        )
        with self.assertRaises(monitor.MonitorError, msg="[download-monitor-no-silent-version-downgrade]") as caught:
            monitor.latest_manifest_name(names | {"SHA256SUMS-1.7"})
        self.assertEqual(caught.exception.category, "manifest",
                         "[download-monitor-no-silent-version-downgrade]")

    def test_index_parser_retains_and_validates_the_exact_published_url(self):
        parser = monitor.Links()
        parser.feed('<a href="../">parent</a><a href="ChurrOS-1.6-niri-x86_64.iso">ISO</a>')
        self.assertIn("ChurrOS-1.6-niri-x86_64.iso", parser.names)
        self.assertNotIn("parent", parser.names)
        self.assertTrue(parser.links_to("ChurrOS-1.6-niri-x86_64.iso"),
                        "[download-monitor-index-exact-target]")
        nested = monitor.Links()
        nested.feed('<a href="missing/ChurrOS-1.6-niri-x86_64.iso">ISO</a>')
        self.assertFalse(nested.links_to("ChurrOS-1.6-niri-x86_64.iso"),
                         "[download-monitor-index-exact-target]")

    def test_redirect_handler_blocks_external_and_plain_http_before_following(self):
        handler = monitor.OfficialRedirectHandler()
        request = monitor.Request("https://download.churroslinux.org/SHA256SUMS-1.6")
        for target in ("https://evil.example/file", "http://download.churroslinux.org/file",
                       "https://download.churroslinux.org:444/file"):
            with self.subTest(target=target):
                with self.assertRaises(monitor.MonitorError,
                                       msg="[download-monitor-redirect-before-request]"):
                    handler.redirect_request(request, None, 302, "Found", {}, target)
        allowed = handler.redirect_request(request, None, 302, "Found", {},
                                           "https://download.churroslinux.org/new/SHA256SUMS-1.6")
        self.assertEqual(allowed.full_url, "https://download.churroslinux.org/new/SHA256SUMS-1.6")

    def test_content_length_detects_clean_truncation(self):
        with self.assertRaises(ConnectionError, msg="[download-monitor-content-length]"):
            monitor.check_content_length(10, "100", "https://download.churroslinux.org/file.iso")
        monitor.check_content_length(10, None, "https://download.churroslinux.org/chunked.iso")
        monitor.check_content_length(10, "10", "https://download.churroslinux.org/file.iso")

    def test_manifest_parser_accepts_iso_entries_and_rejects_unsafe_paths(self):
        parsed = monitor.parse_manifest(
            "a" * 64 + "  ChurrOS-1.6-niri-x86_64.iso\n"
            + "b" * 64 + " *ChurrOS-1.6-xfce-x86_64.iso\n"
        )
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed["ChurrOS-1.6-niri-x86_64.iso"], "a" * 64)
        with self.assertRaises(monitor.MonitorError) as caught:
            monitor.parse_manifest("a" * 64 + "  ../outside.iso\n")
        self.assertEqual(caught.exception.category, "manifest", "[download-monitor-safe-path]")

    def test_manifest_rejects_duplicates_and_malformed_digests(self):
        line = "a" * 64 + "  ChurrOS-1.6-niri-x86_64.iso\n"
        with self.assertRaises(monitor.MonitorError):
            monitor.parse_manifest(line + line)
        with self.assertRaises(monitor.MonitorError):
            monitor.parse_manifest("not-a-digest  ChurrOS-1.6-niri-x86_64.iso\n")

    def test_one_mismatched_read_is_retried_and_a_second_stable_mismatch_is_integrity(self):
        expected = "a" * 64
        results = iter([("b" * 64, 10), (expected, 10)])
        self.assertEqual(monitor.verify_file_digest("https://invalid.example/iso", expected, lambda _url: next(results)),
                         (expected, 10), "[download-monitor-retry-transient-mismatch]")
        results = iter([("b" * 64, 10), ("c" * 64, 10)])
        with self.assertRaises(monitor.MonitorError, msg="[download-monitor-reproducible-mismatch]") as caught:
            monitor.verify_file_digest("https://invalid.example/iso", expected, lambda _url: next(results))
        self.assertEqual(caught.exception.category, "integrity", "[download-monitor-reproducible-mismatch]")

    def test_incomplete_http_transfer_retries_instead_of_reporting_bad_iso_hash(self):
        class Response:
            def __init__(self, chunks, headers=None):
                self.chunks = iter(chunks)
                self.headers = headers or {}
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                return False
            def geturl(self):
                return "https://download.churroslinux.org/example.iso"
            def read(self, _size=-1):
                item = next(self.chunks, b"")
                if isinstance(item, Exception):
                    raise item
                return item

        responses = iter([
            Response([http.client.IncompleteRead(b"truncated", 10)]),
            Response([b"complete", b""], {"Content-Length": "8"}),
        ])
        with patch.object(monitor, "open_official", side_effect=lambda *_a, **_k: next(responses)):
            actual, size = monitor.download_sha256("https://download.churroslinux.org/example.iso")
        self.assertEqual((actual, size), (hashlib.sha256(b"complete").hexdigest(), 8),
                         "[download-monitor-incomplete-transfer-retry]")

    def test_network_error_keeps_availability_classification(self):
        def unavailable(_url):
            raise monitor.MonitorError("availability", "HTTP 503")
        with self.assertRaises(monitor.MonitorError) as caught:
            monitor.verify_file_digest("https://invalid.example/iso", "a" * 64, unavailable)
        self.assertEqual(caught.exception.category, "availability", "[download-monitor-mirror-outage]")

    def test_sha256_is_streamed_across_chunks(self):
        digest, size = monitor.sha256_chunks([b"Churr", b"OS", b"", b" release"])
        self.assertEqual(digest, "6f28d3cc8900eea395c55896ae6cc905175f29a04559896722d4347fbfdb90fb",
                         "[download-monitor-hash]")
        self.assertEqual(size, 15, "[download-monitor-byte-count]")

    def test_download_monitor_verifies_signature_before_streaming_iso(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("verify_signature(manifest, signature, PUBLIC_KEY)", source,
                      "[download-monitor-signature]")
        main = source[source.index("def main()") :]
        self.assertLess(main.index("verify_signature(manifest, signature, PUBLIC_KEY)"),
                        main.index("verify_file_digest(url, expected)"),
                        "[download-monitor-signature-before-download]")
        self.assertIn("def download_sha256(url: str)", source,
                      "[download-monitor-streaming-download]")
        self.assertIn("links.links_to(filename)", source,
                      "[download-monitor-index-crosscheck]")
        self.assertIn("def check_content_length(", source,
                      "[download-monitor-content-length]")
        self.assertIn("check_content_length(len(body), response.headers.get(\"Content-Length\"), url)", source,
                      "[download-monitor-content-length]")
        self.assertIn("check_content_length(size, response.headers.get(\"Content-Length\"), url)", source,
                      "[download-monitor-content-length]")
        self.assertIn("class OfficialRedirectHandler(HTTPRedirectHandler)", source,
                      "[download-monitor-redirect-before-request]")
        self.assertIn("and target.port in (None, 443)", source,
                      "[download-monitor-redirect-before-request]")
        self.assertIn("raise MonitorError(\"integrity\", f\"redirección HTTP bloqueada antes de solicitarla", source,
                      "[download-monitor-redirect-before-request]")

    def test_documentation_never_falls_back_to_an_older_manifest(self):
        doc = (ROOT / "docs/download-monitor.md").read_text(encoding="utf-8")
        self.assertIn("versionado de mayor versión", doc,
                      "[download-monitor-doc-newest-manifest]")
        self.assertIn("falla en vez de usar una anterior", doc,
                      "[download-monitor-doc-newest-manifest]")

    def test_download_monitor_is_read_only_and_does_not_upload_iso_files(self):
        workflow = (ROOT / ".github/workflows/download-monitor.yml").read_text(encoding="utf-8")
        self.assertIn("contents: read", workflow, "[download-monitor-read-only]")
        self.assertNotIn("contents: write", workflow, "[download-monitor-read-only]")
        self.assertNotIn("upload-artifact", workflow, "[download-monitor-no-iso-upload]")
        self.assertIn("35 6 1 * *", workflow, "[download-monitor-monthly]")


if __name__ == "__main__":
    unittest.main()
