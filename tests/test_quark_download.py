import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "src" / "quark_download.py"
spec = importlib.util.spec_from_file_location("quark_download", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class QuarkDownloadTests(unittest.TestCase):
    def test_extract_share_id(self):
        self.assertEqual(module.extract_share_id("https://pan.quark.cn/s/abc123#/list/share"), "abc123")
        self.assertEqual(module.extract_share_id("https://vt.quark.cn/s/xyz789?entry=share"), "xyz789")

    def test_extract_share_id_rejects_missing_id(self):
        with self.assertRaises(ValueError):
            module.extract_share_id("https://example.com/not-a-share")

    def test_validate_direct_url_accepts_only_dl_c_quark_host(self):
        good = "https://dl-c-example.drive.quark.cn/file?auth_key=redacted"
        self.assertEqual(module.validate_direct_url(good), good)
        for bad in [
            "http://dl-c-example.drive.quark.cn/file",
            "https://example.com/file",
            "https://dl-c-example.drive.uc.cn/file",
        ]:
            with self.assertRaises(ValueError):
                module.validate_direct_url(bad)

    def test_safe_filename_strips_paths_and_controls(self):
        self.assertEqual(module.safe_filename("../../video.mp4"), "video.mp4")
        self.assertEqual(module.safe_filename("folder\\clip.mov"), "clip.mov")
        self.assertEqual(module.safe_filename("bad\x00name.txt"), "bad_name.txt")
        self.assertEqual(module.safe_filename(""), "download")

    def test_dry_run_makes_no_network_request(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--url", "https://pan.quark.cn/s/demo123", "--dry-run"],
            check=True,
            capture_output=True,
            text=True,
        )
        payload = json.loads(result.stdout)
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["share_id"], "demo123")
        self.assertEqual(payload["network_requests"], 0)


if __name__ == "__main__":
    unittest.main()
