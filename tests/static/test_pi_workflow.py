"""Contract for the manual Raspberry Pi Lite build (build/audit is not boot support)."""
from __future__ import annotations
from pathlib import Path
import unittest

from tests import testlib

ROOT = testlib.ROOT
WORKFLOW = ROOT / ".github/workflows/pi-lite.yml"


class PiLiteWorkflow(unittest.TestCase):
    def setUp(self):
        testlib.require_module(self, "yaml")
        import yaml
        self.text = WORKFLOW.read_text(encoding="utf-8")
        self.data = yaml.safe_load(self.text)

    def test_manual_native_arm_build_and_pi_audit(self):
        triggers = self.data.get("on", self.data.get(True))
        self.assertEqual(set(triggers), {"workflow_dispatch"},
                         "[pi-workflow-manual-only]")
        job = self.data["jobs"]["build-audit"]
        self.assertEqual(job["runs-on"], "ubuntu-24.04-arm",
                         "[pi-workflow-native-arm]")
        commands = "\n".join(step.get("run", "") for step in job["steps"])
        self.assertIn("CHURROS_CONTAINER_ENGINE: docker", self.text,
                      "[pi-workflow-container]")
        self.assertIn("./churros build --container --arch arm64 --edition pi", commands,
                      "[pi-workflow-pi-edition]")
        self.assertIn("tests/iso/check_iso.py out/*.iso --edition pi", commands,
                      "[pi-workflow-pi-audit]")

    def test_upload_is_temporary_and_never_publishes_a_release(self):
        job = self.data["jobs"]["build-audit"]
        uploads = [step for step in job["steps"] if step.get("uses", "").startswith("actions/upload-artifact@")]
        self.assertEqual(len(uploads), 2, "[pi-workflow-temporary-artifacts]")
        for step in uploads:
            self.assertEqual(step["with"].get("retention-days"), 3,
                             "[pi-workflow-short-retention]")
        names = [step.get("name") for step in uploads]
        self.assertIn("Upload temporary ISO artifact", names,
                      "[pi-workflow-temporary-artifacts]")
        self.assertNotIn("softprops/action-gh-release", self.text,
                         "[pi-workflow-no-public-release]")
        self.assertNotIn("boot_smoke.py", self.text,
                         "[pi-workflow-build-is-not-boot-test]")
        self.assertIn("does not make Raspberry Pi support stable", self.text,
                      "[pi-workflow-no-hardware-claim]")
        docs = (ROOT / "docs/build-system.md").read_text(encoding="utf-8")
        self.assertIn("El workflow manual de Pi Lite", docs,
                      "[pi-workflow-documented]")
        self.assertIn("no que arranque en Raspberry Pi", docs,
                      "[pi-workflow-no-hardware-claim]")


if __name__ == "__main__":
    unittest.main()
