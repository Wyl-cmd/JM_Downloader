from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import jm_service  # noqa: E402

try:
    import jmcomic  # noqa: E402
    from jmcomic.jm_exception import (  # noqa: E402
        MissingAlbumPhotoException,
        RequestRetryAllFailException,
    )
except Exception:  # pragma: no cover
    jmcomic = None


def sample_config(**overrides) -> dict:
    config = {
        "client": {
            "impl": "api",
            "retry_times": 5,
            "timeout": 30,
            "proxies": None,
            "auto_fallback_html": True,
            "domains": {"api": [], "html": []},
        }
    }
    config["client"].update(overrides)
    return config


@unittest.skipIf(jmcomic is None, "jmcomic 未安装")
class OptionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="jm_option_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_build_option_applies_config(self):
        cfg = sample_config(impl="html", retry_times=7, timeout=12, proxies="127.0.0.1:7890")
        option = jm_service.build_option(cfg, self.tmp)
        self.assertEqual(option.client.impl, "html")
        self.assertEqual(option.client.retry_times, 7)
        self.assertEqual(float(option.client.postman.meta_data.timeout), 12.0)
        self.assertEqual(option.client.postman.meta_data.proxies, "127.0.0.1:7890")
        self.assertTrue(os.path.abspath(str(option.dir_rule.base_dir)).startswith(self.tmp))

    def test_build_option_impl_override(self):
        option = jm_service.build_option(sample_config(), self.tmp, impl="html")
        self.assertEqual(option.client.impl, "html")

    def test_configure_module_domains(self):
        old_api = jmcomic.JmModuleConfig.DOMAIN_API_UPDATED_LIST
        old_html = jmcomic.JmModuleConfig.DOMAIN_HTML_LIST
        try:
            cfg = sample_config()
            cfg["client"]["domains"] = {"api": ["a.example"], "html": ["b.example"]}
            jm_service.configure_module(cfg)
            self.assertEqual(jmcomic.JmModuleConfig.DOMAIN_API_UPDATED_LIST, ["a.example"])
            self.assertEqual(jmcomic.JmModuleConfig.DOMAIN_HTML_LIST, ["b.example"])
        finally:
            jmcomic.JmModuleConfig.DOMAIN_API_UPDATED_LIST = old_api
            jmcomic.JmModuleConfig.DOMAIN_HTML_LIST = old_html


class ErrorClassificationTests(unittest.TestCase):
    def test_missing_album(self):
        message, name = jm_service.classify_error(MissingAlbumPhotoException("not found", {}))
        self.assertEqual(name, "MissingAlbumPhotoException")
        self.assertIn("不存在", message)

    def test_network(self):
        message, name = jm_service.classify_error(RequestRetryAllFailException("boom", {}))
        self.assertEqual(name, "RequestRetryAllFailException")
        self.assertIn("代理", message)

    def test_os_error(self):
        message, name = jm_service.classify_error(PermissionError("denied"))
        self.assertEqual(name, "PermissionError")
        self.assertIn("写入失败", message)

    def test_partial_counts(self):
        downloader = SimpleNamespace(
            download_failed_photo={"p1": 1},
            download_failed_image={"i1": 1, "i2": 1},
        )
        exc = SimpleNamespace(downloader=downloader)
        self.assertEqual(jm_service._partial_counts(exc), (1, 2))

    def test_partial_counts_without_downloader(self):
        self.assertEqual(jm_service._partial_counts(SimpleNamespace()), (0, 0))


if __name__ == "__main__":
    unittest.main()
