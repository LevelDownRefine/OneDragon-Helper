import hashlib
import io
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from src.service import script_install as installer


class ScriptInstallTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.object(installer, "get_root_dir", return_value=str(self.root))
        )
        self.release = self.enterContext(patch.object(installer, "release_package"))
        session = self.enterContext(patch.object(installer.requests, "Session"))
        self.get = session.return_value.__enter__.return_value.get

    def package(self, name, contents):
        asset = {
            "id": 123,
            "name": name,
            "size": len(contents),
            "digest": "sha256:" + hashlib.sha256(contents).hexdigest(),
            "browser_download_url": "https://github.com/example/release",
        }
        self.release.return_value = {
            "kind": "asset",
            "tag": "v1.2.3",
            "asset": asset,
            "page": "https://github.com/example/releases",
        }
        response = self.get.return_value.__enter__.return_value
        response.status_code = 200
        response.iter_content.return_value = [contents]
        return asset

    def archive(self, *members):
        contents = io.BytesIO()
        with zipfile.ZipFile(contents, "w") as package:
            for member in members:
                package.writestr(member, b"entry")
        return self.package("full.zip", contents.getvalue())

    def test_verified_archive_published_once_and_reused(self):
        self.archive("portable/MAA.exe", "portable/MAA.Updater.exe")
        progress = Mock()
        result = installer.install_script("MAA", progress)
        entry = self.root / "installed/MAA/123/MAA.exe"
        self.assertEqual(result, {"kind": "path", "tag": "v1.2.3", "value": str(entry)})
        self.assertEqual(entry.read_bytes(), b"entry")
        self.assertEqual(installer.install_script("MAA", progress), result)
        self.get.assert_called_once()
        progress.assert_called_once()

    def test_long_archive_paths_and_sibling_resources(self):
        deep = "/".join(["resource" * 6] * 5 + ["library.dll"])
        self.archive("portable/MAA.exe", "portable/" + deep, "license.txt")
        result = installer.install_script("MAA", Mock())
        version = self.root / "installed/MAA/123"
        self.addCleanup(shutil.rmtree, installer._archive_root(version))
        self.assertEqual(result["value"], str(version / "portable/MAA.exe"))
        resource = installer._archive_root(version) / "portable" / deep
        self.assertGreater(len(str(version / "portable" / deep)), 260)
        self.assertEqual(resource.read_bytes(), b"entry")
        self.assertTrue((version / "license.txt").is_file())
        self.assertEqual(installer.install_script("MAA", Mock()), result)

    def test_invalid_archive_after_long_file_cleans_staging(self):
        deep = "/".join(["resource" * 6] * 5 + ["library.dll"])
        self.archive(deep, "../escape")
        with self.assertRaisesRegex(ValueError, "无效路径"):
            installer.install_script("MAA", Mock())
        root = self.root / "installed/MAA"
        self.assertEqual([p.name for p in root.iterdir()], [".install.lock"])

    def test_rejected_packages_leave_no_published_directory(self):
        for name, failure in (
            ("app.exe", "找不到"),
            ("../MAA.exe", "无效路径"),
            ("MAA.exe", "校验失败"),
        ):
            with self.subTest(name=name):
                asset = self.archive(name)
                if name == "MAA.exe":
                    asset["digest"] = "sha256:" + "0" * 64
                with self.assertRaisesRegex(ValueError, failure):
                    installer.install_script("MAA", Mock())
                self.assertFalse((self.root / "installed/MAA/123").exists())

    def test_declared_installer_checks_entry_after_exit(self):
        self.package("setup.exe", b"fixture")

        def install(package, destination):
            self.assertEqual(package.read_bytes(), b"fixture")
            destination.mkdir()
            (destination / "ok-ef.exe").touch()

        with patch.object(installer, "_install_nsis", side_effect=install) as run:
            result = installer.install_script("ok-ef", Mock())
        run.assert_called_once()
        self.assertEqual(Path(result["value"]).name, "ok-ef.exe")

    def test_unknown_installer_and_missing_digest_do_not_execute(self):
        asset = self.package("setup.exe", b"fixture")
        self.assertEqual(
            installer.install_script("OneDragon-Launcher", Mock())["kind"],
            "release_page",
        )
        asset["digest"] = None
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            installer.install_script("ok-ef", Mock())
        self.get.assert_not_called()

    def test_retry_after_interrupted_install_preserves_previous_files(self):
        self.archive("MAA.exe")
        partial = self.root / "installed/MAA/123"
        partial.mkdir(parents=True)
        config = partial / "settings.json"
        config.write_text("user settings", encoding="utf-8")
        target = installer.install_script("MAA", Mock())
        self.assertNotEqual(Path(target["value"]).parent, partial)
        self.assertEqual(config.read_text(encoding="utf-8"), "user settings")
        self.assertEqual(installer.install_script("MAA", Mock()), target)
        self.get.assert_called_once()

    def test_download_resumes_at_verified_range_boundary(self):
        asset = self.package("test.zip", b"abcd")
        first = MagicMock()
        first.status_code = 206
        first.headers = {"Content-Range": "bytes 0-3/4"}
        first.iter_content.return_value = [b"ab"]
        second = MagicMock()
        second.status_code = 206
        second.headers = {"Content-Range": "bytes 2-3/4"}
        second.iter_content.return_value = [b"cd"]
        self.get.return_value.__enter__.side_effect = [first, second]
        path = self.root / "result"
        installer._download(asset, path, Mock())
        self.assertEqual(path.read_bytes(), b"abcd")
        self.assertEqual(self.get.call_args.kwargs["headers"]["Range"], "bytes=2-3")
