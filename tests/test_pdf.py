from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from PIL import Image  # noqa: E402

from app import pdf_service  # noqa: E402


class PdfTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="jm_pdf_test_")
        self.album = os.path.join(self.tmp, "测试本子")
        chapter = os.path.join(self.album, "1")
        os.makedirs(chapter)
        Image.new("RGB", (60, 80), (255, 0, 0)).save(os.path.join(self.album, "00001.jpg"))
        Image.new("RGBA", (60, 80), (0, 255, 0, 128)).save(os.path.join(chapter, "00002.png"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_all2pdf_creates_pdf(self):
        message = pdf_service.all2pdf(self.album, self.tmp, "测试本子")
        pdf_path = os.path.join(self.tmp, "测试本子.pdf")
        self.assertTrue(os.path.isfile(pdf_path), message)
        self.assertGreater(os.path.getsize(pdf_path), 0)
        with open(pdf_path, "rb") as f:
            self.assertTrue(f.read(5).startswith(b"%PDF"))

    def test_no_images(self):
        empty = os.path.join(self.tmp, "empty")
        os.makedirs(empty)
        message = pdf_service.all2pdf(empty, self.tmp, "empty")
        self.assertIn("未找到", message)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "empty.pdf")))

    def test_convert_downloaded_dirs_skips_existing(self):
        results = pdf_service.convert_downloaded_dirs(self.tmp)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0][0], "测试本子")
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "测试本子.pdf")))

        again = pdf_service.convert_downloaded_dirs(self.tmp)
        self.assertEqual(again, [])


if __name__ == "__main__":
    unittest.main()
