"""Calamares 3.4.2 frente a kpmcore 26.12.

kpmcore 26.12 (commit e6bbd51) cambió FileSystem::typeForName() y
nameForType() a nombres para mostrar ("Btrfs", "FAT32", "Linux swap") y dejó
los identificadores en minúscula en typeForUntranslatedName() y
untranslatedNameForType(). Calamares 3.4.2, el que compila
scripts/build-calamares.sh, sigue buscando "btrfs" con typeForName(): recibe
Unknown y, sin error en la interfaz, instala ext4 («defaultFileSystemType is
bad ... using ext4 instead»). Los módulos Python reciben además "FAT32" en la
clave "fs" de cada partición.

Mientras partition.conf pida btrfs, los parches de installer/patches tienen
que llevar la adaptación de upstream (d6d0b2b0f y el PR #2560). La prueba de
QEMU (tests/vm/install_e2e.py) lo vio al cabo de un día; esta lo ve sin ISO.

Uso: python3 -m unittest tests.static.test_calamares_kpmcore -v
"""
from __future__ import annotations

from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
PATCHES = ROOT / "installer" / "patches"
PARTITION_CONF = ROOT / "installer" / "calamares" / "modules" / "partition.conf"


def added_lines(source: str) -> dict[str, list[str]]:
    """Líneas añadidas por los parches unificados, por fichero de Calamares."""
    added: dict[str, list[str]] = {}
    current = None
    for line in source.splitlines():
        if line.startswith("+++ "):
            current = line[4:].split("\t")[0].split("/", 1)[-1]
            added.setdefault(current, [])
        elif current and line.startswith("+"):
            added[current].append(line[1:].strip())
    return added


class KpmcoreFilesystemNames(unittest.TestCase):
    def setUp(self) -> None:
        source = "\n".join(p.read_text(encoding="utf-8") for p in sorted(PATCHES.glob("calamares-*.patch")))
        self.added = added_lines(source)

    def test_default_filesystem_is_btrfs(self) -> None:
        conf = PARTITION_CONF.read_text(encoding="utf-8")
        self.assertRegex(conf, r'(?m)^defaultFileSystemType:\s*"?btrfs"?\s*$',
                         "[kpmcore-26.12] esta prueba asume btrfs por defecto; revísala si cambia")

    def test_default_filesystem_lookup_uses_untranslated_names(self) -> None:
        lines = self.added.get("src/modules/partition/core/PartUtils.cpp", [])
        self.assertIn("#if WITH_KPMcore > 0x261100", lines,
                      "[kpmcore-26.12-lookup] canonicalFilesystemName necesita la rama para kpmcore >= 26.12")
        self.assertTrue(any(re.search(r"FileSystem::typeForUntranslatedName\(\s*fsName\s*\)", l) for l in lines),
                        "[kpmcore-26.12-lookup] con kpmcore 26.12, typeForName(\"btrfs\") es Unknown "
                        "y Calamares instala ext4: hay que usar typeForUntranslatedName")

    def test_partition_fs_key_stays_untranslated(self) -> None:
        lines = self.added.get("src/libcalamares/partition/FileSystem.cpp", [])
        self.assertTrue(any(re.search(r"FileSystem::untranslatedNameForType\(\s*t\s*\)", l) for l in lines),
                        "[kpmcore-26.12-fs-key] untranslatedFS tiene que dar \"btrfs\"/\"fat32\" a los módulos "
                        "Python, no \"Btrfs\"/\"FAT32\"")


if __name__ == "__main__":
    unittest.main()
