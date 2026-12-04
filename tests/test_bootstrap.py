from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import updater  # noqa: E402


def make_fake_pkg(base: str, dir_name: str, version: str, body: str = "") -> str:
    pkg_dir = os.path.join(base, "libs", dir_name, "jmcomic")
    os.makedirs(pkg_dir, exist_ok=True)
    with open(os.path.join(pkg_dir, "__init__.py"), "w", encoding="utf-8") as f:
        if version:
            f.write(f"__version__ = '{version}'\n")
        f.write(body)
    return pkg_dir


def make_fake_seed(root: str, version: str) -> str:
    vendor = os.path.join(root, "vendor")
    os.makedirs(vendor, exist_ok=True)
    path = os.path.join(vendor, f"jmcomic-{version}-py3-none-any.whl")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("jmcomic/__init__.py", f"__version__ = '{version}'\n")
    return path


class BootstrapSubprocessTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="jm_bootstrap_test_")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _run(self, no_seed: bool = False) -> dict:
        seed_arg = ", seed_dirs=[]" if no_seed else ""
        code = (
            "import json, sys\n"
            "from app.bootstrap import prepare_runtime\n"
            "r = prepare_runtime(sys.argv[1]" + seed_arg + ")\n"
            "print(json.dumps({'version': r.jmcomic_version, 'lib_dir': r.lib_dir,"
            " 'error': r.error, 'libs_dir': r.libs_dir}, ensure_ascii=False))\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", code, self.root],
            cwd=ROOT, capture_output=True, text=True, timeout=90,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = [line for line in result.stdout.splitlines() if line.strip().startswith("{")]
        self.assertTrue(lines, f"没有 JSON 输出: {result.stdout!r} / {result.stderr!r}")
        return json.loads(lines[-1])

    def test_seed_install_and_import(self):
        make_fake_seed(self.root, "9.9.9")
        data = self._run()
        self.assertEqual(data["version"], "9.9.9")
        self.assertIsNone(data["error"])
        self.assertTrue(os.path.isdir(os.path.join(self.root, "libs", "jmcomic-9.9.9", "jmcomic")))
        state = updater.load_state(os.path.join(self.root, "libs"))
        self.assertEqual(state["current"], "jmcomic-9.9.9")

    def test_broken_current_falls_back_and_persists(self):
        libs = os.path.join(self.root, "libs")
        make_fake_pkg(self.root, "jmcomic-9.9.9", "9.9.9", "raise RuntimeError('boom')\n")
        make_fake_pkg(self.root, "jmcomic-8.8.8", "8.8.8")
        updater.save_state(libs, {
            "current": "jmcomic-9.9.9",
            "previous": "jmcomic-8.8.8",
            "history": ["jmcomic-9.9.9", "jmcomic-8.8.8"],
        })

        data = self._run()
        self.assertEqual(data["version"], "8.8.8")
        self.assertIn("已自动切换", data["error"] or "")
        self.assertEqual(updater.load_state(libs)["current"], "jmcomic-8.8.8")

    def test_no_lib_and_no_seed_reports_error(self):
        data = self._run(no_seed=True)
        self.assertIsNone(data["version"])
        self.assertIn("没有可用的 jmcomic 库", data["error"] or "")


if __name__ == "__main__":
    unittest.main()
