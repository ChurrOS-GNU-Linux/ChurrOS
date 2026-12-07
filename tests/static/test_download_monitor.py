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
        with self.assertRaises(monitor.MonitorError) as caught:
            monitor.latest_manifest_name(names | {"SHA256SUMS-1.7"})
        self.assertEqual(caught.exception.category, "manifest",
                         "[download-monitor-no-silent-version-downgrade]")

    def test_index_parser_extracts_only_link_names(self):
        parser = monitor.Links()
        parser.feed('<a href="../">parent</a><a href="ChurrOS-1.6-niri-x86_64.iso">ISO</a>')
        self.assertIn("ChurrOS-1.6-niri-x86_64.iso", parser.names)
        self.assertNotIn("parent", parser.names)
        self.assertEqual(len(parser.names), 2)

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
        with self.assertRaises(monitor.MonitorError) as caught:
            monitor.verify_file_digest("https://invalid.example/iso", expected, lambda _url: next(results))
        self.assertEqual(caught.exception.category, "integrity", "[download-monitor-reproducible-mismatch]")

    def test_incomplete_http_transfer_retries_instead_of_reporting_bad_iso_hash(self):
        class Response:
            def __init__(self, chunks):
                self.chunks = iter(chunks)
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
            Response([b"complete", b""]),
        ])
        with patch.object(monitor, "urlopen", side_effect=lambda *_a, **_k: next(responses)):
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
        self.assertIn("set(entries) - links.names", source,
                      "[download-monitor-index-crosscheck]")

    def test_download_monitor_is_read_only_and_does_not_upload_iso_files(self):
        workflow = (ROOT / ".github/workflows/download-monitor.yml").read_text(encoding="utf-8")
        self.assertIn("contents: read", workflow, "[download-monitor-read-only]")
        self.assertNotIn("contents: write", workflow, "[download-monitor-read-only]")
        self.assertNotIn("upload-artifact", workflow, "[download-monitor-no-iso-upload]")
        self.assertIn("35 6 1 * *", workflow, "[download-monitor-monthly]")


if __name__ == "__main__":
    unittest.main()
