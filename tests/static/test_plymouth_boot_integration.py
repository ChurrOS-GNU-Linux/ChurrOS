"""The approved ChurrOS animation must run in the actual live/installed boot."""
from __future__ import annotations

import math
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
THEME = ROOT / "archiso/airootfs/usr/share/plymouth/themes/churros"


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


class PlymouthBootIntegration(unittest.TestCase):
    def test_script_theme_and_selected_theme_assets_are_shipped(self) -> None:
        theme = read("archiso/airootfs/usr/share/plymouth/themes/churros/churros.plymouth")
        self.assertIn("ModuleName=script", theme, "[plymouth-theme-script]")
        self.assertIn("ScriptFile=/usr/share/plymouth/themes/churros/churros.script", theme,
                      "[plymouth-script-path]")
        self.assertIn("ImageDir=/usr/share/plymouth/themes/churros", theme,
                      "[plymouth-image-path]")
        selected = read("archiso/airootfs/etc/plymouth/plymouthd.conf")
        self.assertIn("Theme=churros", selected, "[plymouth-default-theme]")
        script = read("archiso/airootfs/usr/share/plymouth/themes/churros/churros.script")
        for image in ("boot.png", "orbit-dot.png", "signature.png"):
            self.assertIn(f'Image("{image}")', script, f"[plymouth-assets] falta {image}")
            path = THEME / image
            self.assertTrue(path.is_file(), f"[plymouth-assets] falta {path.relative_to(ROOT)}")
            self.assertEqual(path.read_bytes()[:8], b"\x89PNG\r\n\x1a\n",
                             f"[plymouth-assets] {image} no es PNG")

    def test_logo_dot_and_signature_use_the_approved_motion_and_treatment(self) -> None:
        script = read("archiso/airootfs/usr/share/plymouth/themes/churros/churros.script")
        self.assertIn("Plymouth.SetRefreshRate(50);", script, "[plymouth-orbit-refresh]")
        self.assertIn("Plymouth.SetRefreshFunction(refresh_callback);", script,
                      "[plymouth-orbit-refresh]")
        step = 0.083775804
        self.assertAlmostEqual(step * 75, 2 * math.pi, places=5,
                               msg="[plymouth-orbit-speed] una vuelta debe durar 1.5 s")
        self.assertIn("screen_height / 2 - 25", script, "[plymouth-animation-offset]")
        self.assertIn("screen_width - signature_width - 28", script,
                      "[plymouth-signature-corner]")
        self.assertIn('Image("signature.png")', script, "[plymouth-signature]")

    def test_encrypted_boot_prompts_remain_visible(self) -> None:
        script = read("archiso/airootfs/usr/share/plymouth/themes/churros/churros.script")
        self.assertIn("Plymouth.SetDisplayPasswordFunction(display_password_callback);", script,
                      "[plymouth-password-prompt]")
        self.assertIn("Plymouth.SetDisplayQuestionFunction(display_question_callback);", script,
                      "[plymouth-question-prompt]")
        self.assertIn("Plymouth.SetDisplayPromptFunction(display_prompt_callback);", script,
                      "[plymouth-prompt]")
        self.assertIn('displayed_entry = displayed_entry + "*";', script,
                      "[plymouth-password-mask]")

    def test_initramfs_and_every_live_boot_path_enable_plymouth(self) -> None:
        for path in (
            "archiso/airootfs/etc/mkinitcpio.conf.d/archiso.conf",
            "archiso/mkinitcpio/aarch64/archiso.conf",
        ):
            match = re.search(r"^HOOKS=\(([^)]*)\)", read(path), re.M)
            self.assertIsNotNone(match, f"[plymouth-initramfs] falta HOOKS en {path}")
            self.assertIn("plymouth", match.group(1).split(),
                          f"[plymouth-initramfs] el initramfs no carga Plymouth en {path}")

        grub = read("archiso/grub/grub.cfg")
        live_entries = re.findall(r'menuentry "ChurrOS Live[^\n]*\{(.*?)\n\}', grub, re.S)
        self.assertGreaterEqual(len(live_entries), 2, "[plymouth-live-grub] no se detectan las entradas live")
        for entry in live_entries:
            linux = next((line.split() for line in entry.splitlines()
                          if line.strip().startswith("linux ")), [])
            self.assertIn("splash", linux, "[plymouth-live-grub] falta el parámetro splash")

        for path in (
            "archiso/efiboot/loader/entries/01-archiso-linux.conf",
            "archiso/efiboot/loader/entries/02-archiso-speech-linux.conf",
            "archiso/syslinux/archiso_sys-linux.cfg",
            "archiso/syslinux/archiso_pxe-linux.cfg",
        ):
            boot_lines = [line.split() for line in read(path).splitlines()
                          if line.startswith(("options ", "APPEND "))]
            self.assertTrue(boot_lines, f"[plymouth-live-boot] no hay opciones de kernel en {path}")
            for line in boot_lines:
                self.assertIn("splash", line, f"[plymouth-live-boot] falta splash en {path}")

    def test_plymouth_is_in_both_architecture_package_sets(self) -> None:
        for path in ("archiso/packages.x86_64", "archiso/packages.aarch64"):
            self.assertIn("plymouth", read(path).split(),
                          f"[plymouth-package] falta Plymouth en {path}")

    def test_installed_initramfs_gets_hook_and_live_masks_are_removed_on_install(self) -> None:
        for path in (
            "installer/calamares/modules/shellprocess-fixboot.conf",
            "installer/calamares/modules/aarch64/shellprocess-fixboot.conf",
        ):
            self.assertIn("HOOKS=(base udev plymouth ", read(path),
                          f"[plymouth-installed-hook] Calamares no incluye Plymouth en {path}")
        for path in (
            "installer/calamares/modules/bootloader.conf",
            "installer/calamares/modules/grubcfg.conf",
            "installer/calamares/modules/aarch64/grubcfg.conf",
        ):
            self.assertIn("splash", read(path),
                          f"[plymouth-installed-cmdline] falta splash en {path}")
        services = read("archiso/airootfs/root/scripts/services.sh")
        self.assertIn("systemctl mask plymouth-start.service", services,
                      "[plymouth-live-lifecycle] el live debe conservar su cierre manual del splash")
        for path in (
            "installer/calamares/modules/shellprocess-fixboot.conf",
            "installer/calamares/modules/aarch64/shellprocess-fixboot.conf",
        ):
            self.assertIn("rm -f /etc/systemd/system/plymouth-start.service", read(path),
                          f"[plymouth-installed-unmask] el sistema instalado hereda masks live en {path}")
        for path in (
            "installer/calamares/modules/shellprocess-fixboot.conf",
            "installer/calamares/modules/aarch64/shellprocess-fixboot.conf",
        ):
            self.assertIn("rm -f /etc/systemd/system/greetd.service.d/plymouth.conf", read(path),
                          f"[plymouth-installed-greetd-dropin] el sistema instalado no debe heredar el conflicto del Live en {path}")


if __name__ == "__main__":
    unittest.main()
