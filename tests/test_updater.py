from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import updater  # noqa: E402


def make_wheel(path: str, version: str, extra_files: dict[str, bytes] | None = None) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("jmcomic/__init__.py", f"__version__ = '{version}'\n")
        for name, data in (extra_files or {}).items():
            archive.writestr(name, data)
    return path


def sha256_file(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class VersionTests(unittest.TestCase):
    def test_parse_and_compare(self):
        self.assertGreater(updater.parse_version("2.7.14"), updater.parse_version("2.7.13"))
        self.assertGreater(updater.parse_version("2.8"), updater.parse_version("2.7.99"))
        self.assertEqual(updater.parse_version("2.7.13"), updater.parse_version("2.7.13.0"))

    def test_reject_prerelease(self):
        with self.assertRaises(ValueError):
            updater.parse_version("2.8.0rc1")

    def test_python_requires(self):
        self.assertTrue(updater._python_satisfies(">=3.9"))
        self.assertTrue(updater._python_satisfies(">=3.8,<3.16"))
        self.assertFalse(updater._python_satisfies("<3.10"))
        self.assertFalse(updater._python_satisfies(">=3.99"))


class IndexParsingTests(unittest.TestCase):
    def test_parse_only_pure_stable_wheels(self):
        html = """
        <a href="../../packages/aa/jmcomic-2.7.14-py3-none-any.whl#sha256=aaaa" data-requires-python="&gt;=3.9">x</a>
        <a href="../../packages/bb/jmcomic-2.7.14.tar.gz#sha256=bbbb">x</a>
        <a href="../../packages/cc/jmcomic-2.8.0rc1-py3-none-any.whl#sha256=cccc">x</a>
        <a href="../../packages/dd/jmcomic-9.0.0-py3-none-any.whl#sha256=dddd" data-requires-python="&gt;=3.99">x</a>
        <a href="../../packages/ee/jmcomic-2.7.12-cp310-cp310-win_amd64.whl#sha256=eeee">x</a>
        """
        entries = updater.parse_index_html(html, "https://mirror.example/simple/jmcomic/")
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry.version, "2.7.14")
        self.assertEqual(entry.sha256, "aaaa")
        self.assertTrue(entry.url.startswith("https://mirror.example/packages/aa/"))

    def test_pick_latest(self):
        entries = [
            updater.IndexEntry("2.7.9", "f", "u", "a", None),
            updater.IndexEntry("2.7.13", "f", "u", "a", None),
            updater.IndexEntry("2.7.11", "f", "u", "a", None),
        ]
        self.assertEqual(updater.pick_latest(entries).version, "2.7.13")


class ExtractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="jm_updater_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_reject_path_traversal(self):
        wheel = make_wheel(os.path.join(self.tmp, "bad.whl"), "2.7.14", {"../evil.txt": b"x"})
        with self.assertRaises(updater.UpdateError):
            updater.safe_extract_zip(wheel, os.path.join(self.tmp, "out"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "evil.txt")))

    def test_reject_absolute_path(self):
        wheel = make_wheel(os.path.join(self.tmp, "bad2.whl"), "2.7.14", {"/abs.txt": b"x"})
        with self.assertRaises(updater.UpdateError):
            updater.safe_extract_zip(wheel, os.path.join(self.tmp, "out2"))

    def test_install_activate_rollback(self):
        libs = os.path.join(self.tmp, "libs")
        wheel_old = make_wheel(os.path.join(self.tmp, "old.whl"), "2.7.12")
        wheel_new = make_wheel(os.path.join(self.tmp, "new.whl"), "2.7.14")

        old_dir = updater.install_wheel(libs, wheel_old, "2.7.12")
        updater.activate(libs, os.path.basename(old_dir))
        self.assertEqual(updater.load_state(libs)["current"], "jmcomic-2.7.12")

        new_dir = updater.install_wheel(libs, wheel_new, "2.7.14")
        state = updater.activate(libs, os.path.basename(new_dir))
        self.assertEqual(state["current"], "jmcomic-2.7.14")
        self.assertEqual(state["previous"], "jmcomic-2.7.12")

        rolled = updater.rollback(libs)
        self.assertEqual(rolled, "jmcomic-2.7.12")
        self.assertEqual(updater.load_state(libs)["current"], "jmcomic-2.7.12")

    def test_version_mismatch_rejected(self):
        libs = os.path.join(self.tmp, "libs")
        wheel = make_wheel(os.path.join(self.tmp, "mismatch.whl"), "2.7.15")
        with self.assertRaises(updater.UpdateError):
            updater.install_wheel(libs, wheel, "2.7.14")

    def test_activate_rejects_bad_name(self):
        with self.assertRaises(updater.UpdateError):
            updater.activate(os.path.join(self.tmp, "libs"), "../evil")

    def test_candidate_and_cleanup(self):
        libs = os.path.join(self.tmp, "libs")
        for version in ("2.7.10", "2.7.11", "2.7.12", "2.7.13"):
            wheel = make_wheel(os.path.join(self.tmp, f"{version}.whl"), version)
            updater.install_wheel(libs, wheel, version)
        updater.activate(libs, "jmcomic-2.7.13")
        updater.activate(libs, "jmcomic-2.7.12")
        candidates = updater.candidate_dirs(libs)
        self.assertEqual(candidates[0], "jmcomic-2.7.12")
        updater.cleanup(libs, keep=2)
        remaining = updater.installed_version_dirs(libs)
        self.assertLessEqual(len(remaining), 2)


class _Handler(BaseHTTPRequestHandler):
    routes: dict[str, bytes] = {}

    def do_GET(self):  # noqa: N802
        body = self.routes.get(self.path)
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class HttpUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="jm_http_test_")
        self.libs = os.path.join(self.tmp, "libs")
        self.wheel_path = make_wheel(os.path.join(self.tmp, "jmcomic-2.7.14-py3-none-any.whl"), "2.7.14")
        with open(self.wheel_path, "rb") as f:
            self.wheel_bytes = f.read()
        digest = hashlib.sha256(self.wheel_bytes).hexdigest()

        index_html = (
            "<html><body>"
            f'<a href="/files/jmcomic-2.7.14-py3-none-any.whl#sha256={digest}" '
            'data-requires-python="&gt;=3.9">jmcomic-2.7.14</a>'
            "</body></html>"
        ).encode()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        _Handler.routes = {
            "/simple/jmcomic/": index_html,
            "/files/jmcomic-2.7.14-py3-none-any.whl": self.wheel_bytes,
        }
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def config(self):
        return {"update": {"index_urls": [f"{self.base}/simple/jmcomic/"]}}

    def test_check_and_update(self):
        info = updater.check_for_update(self.config(), "2.7.12")
        self.assertIsNotNone(info)
        self.assertEqual(info.version, "2.7.14")

        version_dir = updater.update_to(self.config(), self.libs, info)
        self.assertTrue(os.path.isfile(os.path.join(version_dir, "jmcomic", "__init__.py")))
        self.assertEqual(updater.load_state(self.libs)["current"], "jmcomic-2.7.14")
        self.assertEqual(updater.read_dir_version(version_dir), "2.7.14")

    def test_already_latest(self):
        self.assertIsNone(updater.check_for_update(self.config(), "2.7.14"))
        self.assertEqual(updater.check_for_update(self.config(), "2.7.13").version, "2.7.14")

    def test_multiple_indexes_pick_highest(self):
        old_wheel = make_wheel(os.path.join(self.tmp, "jmcomic-2.7.12-py3-none-any.whl"), "2.7.12")
        with open(old_wheel, "rb") as f:
            old_bytes = f.read()
        _Handler.routes["/files/jmcomic-2.7.12-py3-none-any.whl"] = old_bytes
        _Handler.routes["/simple/old/jmcomic/"] = (
            '<a href="/files/jmcomic-2.7.12-py3-none-any.whl#sha256='
            + hashlib.sha256(old_bytes).hexdigest() + '">x</a>'
        ).encode()
        config = {"update": {"index_urls": [
            f"{self.base}/simple/old/jmcomic/",
            f"{self.base}/simple/jmcomic/",
        ]}}
        info = updater.check_for_update(config, "2.7.11")
        self.assertEqual(info.version, "2.7.14")

    def test_hash_mismatch_leaves_no_state(self):
        _Handler.routes["/simple/jmcomic/"] = (
            '<a href="/files/jmcomic-2.7.14-py3-none-any.whl#sha256=' + "0" * 64 + '">x</a>'
        ).encode()
        info = updater.check_for_update(self.config(), "2.7.12")
        with self.assertRaises(updater.UpdateError):
            updater.update_to(self.config(), self.libs, info)
        self.assertIsNone(updater.load_state(self.libs)["current"])

    def test_missing_sha256_rejected(self):
        _Handler.routes["/simple/jmcomic/"] = (
            '<a href="/files/jmcomic-2.7.14-py3-none-any.whl">x</a>'
        ).encode()
        info = updater.check_for_update(self.config(), "2.7.12")
        with self.assertRaises(updater.UpdateError):
            updater.update_to(self.config(), self.libs, info)


if __name__ == "__main__":
    unittest.main()
