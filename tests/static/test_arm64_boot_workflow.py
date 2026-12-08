"""Contract for the native ARM64 UEFI QEMU boot check; it does not claim GUI support."""
from __future__ import annotations
from pathlib import Path
import unittest

from tests import testlib

ROOT = testlib.ROOT
WORKFLOW = ROOT / ".github/workflows/iso-arm64.yml"
SMOKE = ROOT / "tests/vm/boot_smoke.py"


class Arm64QemuBootWorkflow(unittest.TestCase):
    def setUp(self):
        testlib.require_module(self, "yaml")
        import yaml
        self.text = WORKFLOW.read_text(encoding="utf-8")
        self.data = yaml.safe_load(self.text)

    def test_native_arm_job_audits_before_uefi_system_boot(self):
        job = self.data["jobs"]["iso"]
        self.assertEqual(job["runs-on"], "ubuntu-24.04-arm", "[arm64-qemu-native-runner]")
        triggers = self.data.get("on", self.data.get(True))
        self.assertIn(".github/workflows/iso-arm64.yml", triggers["pull_request"]["paths"],
                      "[arm64-qemu-workflow-self-trigger]")
        self.assertIn("qemu-system-arm", self.text, "[arm64-qemu-tools]")
        self.assertIn("qemu-efi-aarch64", self.text, "[arm64-qemu-uefi-firmware]")
        steps = [step.get("name", "") for step in job["steps"]]
        self.assertIn("Boot aarch64 ISO in QEMU UEFI (system only)", steps,
                      "[arm64-qemu-boot-step]")
        audit_index = steps.index("Audit ISO content")
        boot_index = steps.index("Boot aarch64 ISO in QEMU UEFI (system only)")
        self.assertLess(audit_index, boot_index, "[arm64-qemu-after-audit]")
        boot_step = job["steps"][boot_index]
        command = boot_step.get("run", "")
        self.assertIn("boot_smoke.py out/*.iso --edition niri", command,
                      "[arm64-qemu-boot-step]")
        self.assertIn("--firmware uefi", command, "[arm64-qemu-uefi]")
        self.assertIn("--headless-system-only", command, "[arm64-qemu-system-only]")
        self.assertIn("--artifacts out/reports/boot-uefi-system", command,
                      "[arm64-qemu-report-path]")
        self.assertLess(boot_index, steps.index("Upload reports"),
                        "[arm64-qemu-report-upload]")

    def test_smoke_mode_labels_scope_and_does_not_assert_gui(self):
        source = SMOKE.read_text(encoding="utf-8")
        self.assertIn('parser.add_argument("--headless-system-only"', source,
                      "[arm64-qemu-system-only]")
        self.assertIn('system-only: firmware, kernel, systemd, live services and guest agent; desktop/GUI not checked',
                      source, "[arm64-qemu-explicit-scope]")
        self.assertIn("if item and item.desktop and not args.headless_system_only:\n            uid = check_session(agent, report, item.desktop, timeout)", source,
                      "[arm64-qemu-no-gui-assertion]")
        self.assertIn('alcance: arranque del sistema, sin validación de escritorio', source,
                      "[arm64-qemu-explicit-scope]")


if __name__ == "__main__":
    unittest.main()
