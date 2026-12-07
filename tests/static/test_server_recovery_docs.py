"""Documentation safety contract for Server SSH recovery instructions."""
from pathlib import Path
import unittest

from tests import testlib


class ServerRecoveryDocs(unittest.TestCase):
    def test_recovery_steps_are_read_only_first_and_never_disable_access_controls(self):
        doc = testlib.read_text(testlib.ROOT / "docs/server.md")
        self.assertIn("## Recuperar el acceso al servidor", doc, "[server-recovery-section]")
        for command in ("ip -br address", "nmcli device status", "systemctl status sshd",
                        "journalctl -b -u sshd", "ufw status verbose",
                        "ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub"):
            self.assertIn(command, doc, f"[server-recovery-command] falta {command}")
        ssh_recovery = doc.split("### 2. Revisa el listener, el servicio y los registros", 1)[1].split("### 3.", 1)[0]
        self.assertIn("sudo sshd -t && sudo systemctl restart sshd", ssh_recovery,
                      "[server-recovery-sshd-config-before-restart]")
        self.assertIn("todavía requieren validación en una instalación Server real", doc,
                      "[server-recovery-honest-validation]")
        self.assertIn("No abras todos los puertos ni desactives UFW por SSH", doc,
                      "[server-recovery-no-disable-firewall]")
        self.assertNotIn("PermitRootLogin yes", doc, "[server-recovery-no-root-login]")
        self.assertIn("no se puede reparar una pérdida total de acceso por SSH desde la propia conexión perdida",
                      doc, "[server-recovery-console-needed]")


if __name__ == "__main__":
    unittest.main()
