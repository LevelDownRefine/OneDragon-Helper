import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.service.script_entry import find_entry
from src.service.script_service import InvalidScript


class ScriptEntryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.configured = r"C:\old\March7th Launcher.exe"

    def test_portable_folder_finds_only_exact_launcher(self):
        folder = self.root / "解压目录"
        folder.mkdir()
        entry = folder / "March7th Launcher.exe"
        entry.touch()
        (self.root / "March7th Installer.exe").touch()
        self.assertEqual(find_entry(self.configured, str(self.root)), str(entry))
        (self.root / entry.name).touch()
        with self.assertRaisesRegex(InvalidScript, "找到多个"):
            find_entry(self.configured, str(self.root))
        self.assertEqual(find_entry(self.configured, str(folder)), str(entry))

    def test_missing_or_nested_unrelated_executable(self):
        nested = self.root / "other" / "backup"
        nested.mkdir(parents=True)
        (nested / "March7th Launcher.exe").touch()
        with self.assertRaisesRegex(InvalidScript, "找不到"):
            find_entry(self.configured, str(self.root))
        with self.assertRaisesRegex(InvalidScript, "有效的安装目录"):
            find_entry(self.configured, str(self.root / "missing"))

    def test_declared_cmd_launcher_and_shell_shortcut(self):
        entry = self.root / "ok-ww.cmd"
        entry.touch()
        self.assertEqual(
            find_entry("old/ok-ww.exe", str(self.root), entry.name), str(entry)
        )
        (self.root / "鸣潮.lnk").touch()
        with (
            patch(
                "src.service.script_entry._shortcut_roots",
                return_value=[(self.root, False)],
            ),
            patch(
                "src.service.script_entry.read_shortcut",
                return_value=("cmd.exe", '/c "ok-ww.cmd"', str(self.root)),
            ),
        ):
            self.assertEqual(find_entry("old/ok-ww.exe", "", entry.name), str(entry))

    def test_shortcuts_deduplicated_and_broken_links_skipped(self):
        entry = self.root / "March7th Launcher.exe"
        entry.touch()
        menu = self.root / "menu"
        menu.mkdir()
        for name in ("A", "B", "C", "D"):
            (menu / f"{name}.lnk").touch()

        def read(path):
            name = Path(path).stem
            if name == "C":
                raise OSError("invalid")
            return str(entry if name != "D" else menu / entry.name), "", ""

        with (
            patch(
                "src.service.script_entry._shortcut_roots",
                return_value=[(self.root, True)],
            ),
            patch("src.service.script_entry.read_shortcut", side_effect=read),
        ):
            self.assertEqual(find_entry(self.configured, ""), str(entry))

    @unittest.skipUnless(sys.platform == "win32", "需要 Windows Shell")
    def test_real_windows_shortcut(self):
        import pythoncom
        from win32com.shell import shell

        entry = self.root / "March7th Launcher.exe"
        entry.touch()
        shortcut = pythoncom.CoCreateInstance(
            shell.CLSID_ShellLink,
            None,
            pythoncom.CLSCTX_INPROC_SERVER,
            shell.IID_IShellLink,
        )
        shortcut.SetPath(str(entry))
        shortcut.QueryInterface(pythoncom.IID_IPersistFile).Save(
            str(self.root / "崩铁.lnk"), 0
        )
        with patch(
            "src.service.script_entry._shortcut_roots",
            return_value=[(self.root, False)],
        ):
            self.assertTrue(entry.samefile(find_entry(self.configured, "")))
