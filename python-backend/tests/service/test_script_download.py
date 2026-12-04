import unittest
from unittest.mock import Mock, patch

from src.service.script_download import download_target


class DownloadTests(unittest.TestCase):
    @patch("src.service.script_download.requests.get")
    def test_missing_latest_uses_first_published_stable_release(self, get):
        base = "https://api.github.com/repos/MaaAssistantArknights/MaaAssistantArknights/releases"
        filename = "MAA-v1-win-x64.zip"
        url = f"https://github.com/MaaAssistantArknights/MaaAssistantArknights/releases/download/v1/{filename}"
        stable = {
            "draft": False,
            "prerelease": False,
            "tag_name": "v1",
            "assets": [{"name": filename, "browser_download_url": url}],
        }
        listed = Mock()
        missing = Mock(status_code=404)
        excluded = [dict(stable, draft=True), dict(stable, prerelease=True)]
        get.side_effect = [missing, listed, missing, listed]
        listed.json.side_effect = [[*excluded, stable], excluded]
        self.assertEqual(download_target("MAA"), {"kind": "url", "value": url})
        self.assertEqual(
            [c.args[0] for c in get.call_args_list], [f"{base}/latest", base]
        )
        self.assertEqual(download_target("MAA")["kind"], "release_page")

    @patch("src.service.script_download.requests.get")
    def test_zzz_prefers_full_environment_for_the_configured_launcher(self, get):
        prefix = "ZenlessZoneZero-OneDragon"
        package = f"{prefix}-v2.6.1-Full-Environment.zip"
        get.return_value.json.return_value = {
            "tag_name": "v2.6.1",
            "assets": [
                {"name": f"{prefix}-Launcher.zip"},
                {"name": f"{prefix}-v2.6.1-WithRuntime-Full.zip"},
                {"name": f"{prefix}-v2.6.1-Installer.exe"},
                {
                    "name": package,
                    "browser_download_url": f"https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon/releases/download/v2.6.1/{package}",
                },
            ],
        }
        self.assertEqual(
            download_target("OneDragon-Launcher"),
            {
                "kind": "url",
                "value": "https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon"
                f"/releases/download/v2.6.1/{package}",
            },
        )

    @patch("src.service.script_download.requests.get")
    def test_each_download_uses_the_current_latest_release(self, get):
        repo = "longer-sausage/ok-ap"
        latest = f"https://api.github.com/repos/{repo}/releases/latest"
        for tag in ("v1.0.0", "v1.1.0"):
            with self.subTest(tag=tag):
                filename = f"ok-ap-win32-China-setup-{tag}.exe"
                get.return_value.json.return_value = {
                    "tag_name": tag,
                    "assets": [
                        {
                            "name": filename,
                            "browser_download_url": f"https://github.com/{repo}/releases/download/{tag}/{filename}",
                        }
                    ],
                }
                self.assertEqual(
                    download_target("ok-ap"),
                    {
                        "kind": "url",
                        "value": f"https://github.com/{repo}/releases/download/{tag}/{filename}",
                    },
                )
        self.assertEqual(
            [req.args for req in get.call_args_list], [(latest,), (latest,)]
        )

    @patch("src.service.script_download.requests.get")
    def test_prefer_china_setup_over_global_and_portable(self, get):
        names = [
            "ok-ap-win32-Global-setup-v1.exe",
            "ok-ap-win32-China-portable-v1.7z",
            "ok-ap-win32-China-setup-v1.exe",
        ]
        get.return_value.json.return_value = {
            "tag_name": "v1",
            "assets": [
                {
                    "name": name,
                    "browser_download_url": f"https://github.com/canonical-owner/ok-ap/releases/download/v1/{name}",
                }
                for name in names
            ],
        }
        target = download_target("ok-ap")
        self.assertEqual(
            target,
            {
                "kind": "url",
                "value": "https://github.com/canonical-owner/ok-ap/releases/download/v1/ok-ap-win32-China-setup-v1.exe",
            },
        )
        get.return_value.json.return_value = {"tag_name": "v2", "assets": []}
        with self.assertLogs("src.service.script_download", level="WARNING"):
            self.assertEqual(
                download_target("ok-ap"),
                {
                    "kind": "release_page",
                    "value": "https://github.com/longer-sausage/ok-ap/releases/tag/v2",
                    "reason": "longer-sausage/ok-ap v2 没有匹配的 Windows 安装包",
                },
            )

    @patch("src.service.script_download.requests.get")
    def test_custom_script_does_not_make_request(self, get):
        self.assertEqual(download_target("custom")["kind"], "unavailable")
        get.assert_not_called()
