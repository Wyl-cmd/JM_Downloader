from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import config as config_mod  # noqa: E402


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="jm_config_test_")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_creates_default_file(self):
        cfg, path = config_mod.load_config(self.root)
        self.assertTrue(os.path.isfile(path))
        self.assertEqual(cfg["client"]["impl"], "api")
        self.assertEqual(cfg["client"]["retry_times"], 5)
        self.assertTrue(cfg["update"]["index_urls"])

    def test_corrupt_file_is_backed_up(self):
        path = os.path.join(self.root, "config.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("{not json")
        cfg, loaded_path = config_mod.load_config(self.root)
        self.assertEqual(loaded_path, path)
        self.assertEqual(cfg["client"]["impl"], "api")
        backups = [n for n in os.listdir(self.root) if ".bad-" in n]
        self.assertTrue(backups)
        with open(path, "r", encoding="utf-8") as f:
            self.assertIsInstance(json.load(f), dict)

    def test_normalize_invalid_values(self):
        raw = {
            "client": {
                "impl": "HTML",
                "retry_times": -3,
                "timeout": "abc",
                "domains": {"api": "a.example, b.example"},
            },
            "update": {"index_urls": ["ftp://bad", "https://good.example/simple/"]},
        }
        path = os.path.join(self.root, "config.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(raw, f)
        cfg, _ = config_mod.load_config(self.root)
        self.assertEqual(cfg["client"]["impl"], "html")
        self.assertEqual(cfg["client"]["retry_times"], 0)
        self.assertEqual(cfg["client"]["timeout"], 30.0)
        self.assertEqual(cfg["client"]["domains"]["api"], ["a.example", "b.example"])
        self.assertEqual(cfg["update"]["index_urls"], ["https://good.example/simple/"])

    def test_unknown_keys_preserved(self):
        raw = {"custom": {"keep": 1}}
        path = os.path.join(self.root, "config.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(raw, f)
        cfg, _ = config_mod.load_config(self.root)
        self.assertEqual(cfg["custom"], {"keep": 1})


if __name__ == "__main__":
    unittest.main()
