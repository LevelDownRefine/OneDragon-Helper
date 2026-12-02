import unittest
from unittest.mock import patch

from src.service.script_download import download_target


class DownloadTests(unittest.TestCase):
    @patch("src.service.script_download.requests.get")
    def test_prefer_china_setup_over_global_and_portable(self, get):
        names = [
            "ok-ap-win32-Global-setup-v1.exe",
            "ok-ap-win32-China-portable-v1.7z",
            "ok-ap-win32-China-setup-v1.exe",
        ]
        get.return_value.json.return_value = {
            "tag_name": "v1",
            "assets": [{"name": name} for name in names],
        }
        target = download_target("ok-ap")
        self.assertEqual(
            target,
            {
                "kind": "url",
                "value": "https://github.com/longer-sausage/ok-ap/releases/download/v1/ok-ap-win32-China-setup-v1.exe",
            },
        )
        get.return_value.json.return_value = {"tag_name": "v2", "assets": []}
        self.assertEqual(download_target("ok-ap")["kind"], "unavailable")

    @patch("src.service.script_download.requests.get")
    def test_custom_script_does_not_make_request(self, get):
        self.assertEqual(download_target("custom")["kind"], "unavailable")
        get.assert_not_called()
