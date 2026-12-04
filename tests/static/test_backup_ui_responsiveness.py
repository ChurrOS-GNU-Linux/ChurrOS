"""Backup UI keeps GTK responsive and produces correctly named archives."""
from __future__ import annotations

from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
BACKUP = ROOT / "rust/preferences/src/pages/backup.rs"


class BackupUiResponsiveness(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.code = BACKUP.read_text(encoding="utf-8")

    def test_disk_work_runs_off_the_gtk_thread_and_reports_completion(self) -> None:
        code = self.code
        self.assertIn("F: FnOnce() -> Result<String, String> + Send + 'static", code)
        self.assertIn("std::thread::spawn(move ||", code)
        self.assertIn("glib::timeout_add_local", code)
        self.assertIn("button.set_sensitive(false)", code)
        self.assertIn("button.set_sensitive(true)", code)
        self.assertIn("Exportando backup…", code)
        self.assertIn("Importando backup…", code)
        self.assertIn("Restableciendo ajustes…", code)
        self.assertIn("Err(TryRecvError::Disconnected)", code)
        success_callback = code.index("on_success();")
        success_arm = code.index("Ok(Ok(message)) =>")
        self.assertLess(success_arm, success_callback)

    def test_export_suffix_matches_zstd_archive_and_import_filter_is_honest(self) -> None:
        code = self.code
        self.assertIn('dialog.set_initial_name(Some("churros-backup.tar.zst"))', code)
        self.assertIn('name.to_ascii_lowercase().ends_with(".tar.zst")', code)
        self.assertIn('format!("{stem}.tar.zst")', code)
        self.assertIn('filter.add_pattern("*.tar.zst")', code)
        self.assertIn('filter.add_pattern("*.tar")', code)
        self.assertNotIn('filter.add_pattern("*.tar.gz")', code)
        self.assertIn(".tar.zst o .tar", code)

    def test_all_three_actions_use_the_background_helper(self) -> None:
        code = self.code
        self.assertGreaterEqual(code.count("run_backup_task("), 3)
        self.assertIn("BackupService::export_to(&path_for_task.to_string_lossy())", code)
        self.assertIn("BackupService::import_from(&path)", code)
        self.assertIn("BackupService::reset_to_defaults_files()", code)
        self.assertIn("BackupService::apply_reset_runtime", code)
        self.assertLess(
            code.index("Ok(Ok(message)) =>"),
            code.index("on_success();"),
        )


if __name__ == "__main__":
    unittest.main()
