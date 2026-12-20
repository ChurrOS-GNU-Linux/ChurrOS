"""Cierre de pacman -Sp con una dependencia rota en el repo (tests/container).

En diciembre de 2026 Arch Linux 32 subió rav1e a 0.7.1 (da
librav1e.so=0.7-32) sin recompilar ffmpeg 5.1.2, que pide librav1e.so=0-32.
pacman -Sp fallaba sin imprimir nada, el cierre de packages.i686 salía vacío y
tests/container/test_arch_repos.py informaba 48 problemas: 32 eran falsos
(«bash no se instala», «la lista no instala linux»). Aquí se reproduce sin
red ni pacman: la raíz se informa sola y el resto de la lista se sigue
modelando.

Uso: python3 -m unittest tests.static.test_arch_repos_closure -v
"""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.container import test_arch_repos as repos  # noqa: E402

# Lo que pacman -Sp de packages.i686 imprimió en el CI (run 50660894583).
UNSATISFIED = [
    ("libavcodec.so=59-32", "chromaprint"), ("libavformat.so=59-32", "chromaprint"),
    ("librav1e.so=0-32", "ffmpeg"), ("ffmpeg", "firefox"), ("ffmpeg", "gst-libav"),
    ("chromaprint", "gst-plugins-bad"), ("ffmpeg", "mpv"), ("libavcodec.so=59-32", "mpv"),
]
ROOT_ID = "repo-dep:packages.i686:ffmpeg:librav1e.so"


def desc(name: str, version: str, *provides: str) -> dict[str, list[str]]:
    return {"NAME": [name], "VERSION": [version], "PROVIDES": list(provides)}


METADATA = {
    ("extra", "ffmpeg"): desc("ffmpeg", "2:5.1.2-1.0", "libavcodec.so=59-32", "libavformat.so=59-32"),
    ("extra", "rav1e"): desc("rav1e", "0.7.1-1.0", "librav1e.so=0.7-32"),
    ("extra", "chromaprint"): desc("chromaprint", "1.5.1-6.0"),
    ("core", "bash"): desc("bash", "5.3.20-1.0"),
}


class FakeRepos:
    """pacman -Sp: falla con los errores reales salvo que se dé librav1e.so=0-32 por instalado."""

    def __init__(self):
        self.calls = []

    def pacman(self, *args: str, **_):
        self.calls.append(args)
        if any(pair == ("--assume-installed", "librav1e.so=0-32") for pair in zip(args, args[1:])):
            out = "".join(f"PKG {n} {r}\n" for n, r in
                          [("bash", "core"), ("linux", "core"), ("ffmpeg", "extra"), ("firefox", "extra")])
            return subprocess.CompletedProcess(args, 0, out, "")
        err = "".join(f"warning: cannot resolve \"{d}\", a dependency of \"{p}\"\n" for d, p in UNSATISFIED)
        err += "".join(f":: unable to satisfy dependency '{d}' required by {p}\n" for d, p in UNSATISFIED)
        return subprocess.CompletedProcess(args, 1, "", err)


class ClosureRootCause(unittest.TestCase):
    """[closure-root-cause] Una dependencia rota no vacía el cierre de toda la lista."""

    def test_only_the_missing_provider_is_a_root(self):
        roots = repos.unsatisfiable_roots([dep for dep, _ in UNSATISFIED], METADATA)
        self.assertEqual(roots, ["librav1e.so=0-32"],
                         "[closure-root-cause] libavcodec.so=59-32 lo da ffmpeg; solo librav1e.so=0-32 no lo da nadie")

    def test_version_without_pkgrel_matches(self):
        metadata = {**METADATA, ("extra", "compat"): desc("compat", "2.0-1.0", "libcompat.so=1.5")}
        self.assertEqual(repos.unsatisfiable_roots(["bash=5.3.20", "bash>=9", "libcompat.so=1.5-1",
                                                    "compat=0:2.0"], metadata), [],
                         "[closure-root-cause] como libalpm: el pkgrel cuenta solo si lo llevan las dos "
                         "versiones, epoch ausente es 0, y otros operadores no son raíces")
        self.assertEqual(repos.unsatisfiable_roots(["bash=5.3.20-2.0", "compat=1:2.0"], metadata),
                         ["bash=5.3.20-2.0", "compat=1:2.0"],
                         "[closure-root-cause] un pkgrel o un epoch distinto no satisface '='")

    def test_versions_compare_like_rpmvercmp(self):
        equal = [("1.05", "1.5"), ("2:1.0-01", "2:1.0-1"), ("1.0.", "1.0.."), ("1.0a", "1.00a"), ("00:1", "1")]
        different = [("1.0", "1.0a"), ("1..0", "1.0"), ("1.0", "1.0."), ("1.0.1", "1.0"), ("1a", "1b"),
                     ("1.a", "1.1"), ("2:1.0", "1.0")]
        for offered, wanted in equal:
            self.assertTrue(repos.same_version(offered, wanted),
                            f"[closure-rpmvercmp] libalpm da {offered} == {wanted}")
        for offered, wanted in different:
            self.assertFalse(repos.same_version(offered, wanted),
                             f"[closure-rpmvercmp] libalpm da {offered} != {wanted}")

    def test_closure_keeps_the_rest_of_the_list(self):
        fake = FakeRepos()
        item = SimpleNamespace(arch="i686", package_list="archiso/packages.i686")
        with mock.patch.object(repos, "repos", return_value=fake), \
                mock.patch.object(repos, "request", return_value=["base", "linux", "firefox"]), \
                mock.patch.object(repos, "assumed", return_value=[]), \
                mock.patch.object(repos, "sync_metadata", return_value=METADATA), \
                mock.patch.object(repos, "fatal_conflicts", return_value=[]):
            result = repos.closure.__wrapped__(item)
        self.assertTrue({"bash", "linux"} <= set(result.packages),
                        "[closure-root-cause] con una dependencia rota, el cierre no puede quedar vacío: "
                        f"{sorted(result.packages)}")
        self.assertEqual([key for key, _ in result.problems], [ROOT_ID],
                         "[closure-root-cause] solo se informa la dependencia que nadie da")


if __name__ == "__main__":
    unittest.main()
