"""脚本管理的输入校验、跨配置保存与失败边界。"""

import json
import os
import tempfile
import unittest
from dataclasses import replace
from functools import cache
from pathlib import Path
from unittest.mock import Mock, patch

from src.config import set_config
from src.service import script_service
from src.service.app_service import AppService
from src.service.script_service import InvalidScript, ScriptEdit, validate_edit
from src.utils import utils_config, utils_weekly
from src.utils.utils_io import load_data, save_data
from src.utils.utils_sub_config import DEFAULT_RUN_TIMEOUT, get_script_name


class ScriptServiceTestBase(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = directory / "config.yml"
        self.weekly = directory / "weekly.yml"
        for module, name, path in (
            (utils_config, "require_config_yml_path", self.config),
            (utils_config, "get_config_yml_path_under_root", self.config),
            (utils_weekly, "get_weekly_yml_path_under_root", self.weekly),
        ):
            self.enterContext(patch.object(module, name, return_value=str(path)))
        self.invalidate = self.enterContext(
            patch.object(script_service, "invalidate_config")
        )
        self.switch = Mock()
        self.switch_factory = self.enterContext(
            patch.object(
                script_service, "native_task_switch_of", return_value=self.switch
            )
        )
        self.service = AppService()
        self._seed(self.edit())

    def test_quick_add_uses_defaults_and_excludes_existing_scripts(self):
        available = self.service.app_snapshot()["available_presets"]
        self.assertNotIn("BetterGI", {item["script_name"] for item in available})
        self.assertIn("ok-ap", {item["script_name"] for item in available})

        result = self.service.add_script(preset="ok-ap")
        self.assertEqual(result, {"script_name": "ok-ap", "display_name": "蓝色星原"})
        entry = utils_config.load_config()["script_list"][-1]
        self.assertEqual(entry["script_path"], "installed/ok-ap/ok-ap.exe")
        self.assertEqual(entry["script_arguments"], "-t 1 -e")
        self.assertNotIn(
            "ok-ap",
            {
                item["script_name"]
                for item in self.service.app_snapshot()["available_presets"]
            },
        )
        for preset in ("ok-ap", "unknown"):
            with self.assertRaises(InvalidScript):
                self.service.add_script(preset=preset)

    @staticmethod
    def edit(**patch_fields):
        return ScriptEdit(
            script_name="BetterGI",
            display_name="原神",
            config_patch={
                "script_path": "C:/old/BetterGI.exe",
                "script_type": "external",
                "script_arguments": "",
                "check_done": "script_closed",
                "game_process_name": "YuanShen.exe",
                "game_path": "",
                "game_arguments": "",
                "kill_script_after_done": True,
                "kill_game_after_done": True,
                "block": True,
                "no_log_timeout_seconds": 0,
                "no_log_max_retries": 3,
                **patch_fields,
            },
            weekly_timeouts=[60] * 7,
            switches={"任务": False},
        )

    def _seed(self, edit):
        save_data(
            str(self.config),
            {
                "script_list": [
                    {
                        "display_name": edit.display_name,
                        **edit.config_patch,
                        "other_field": "保留",
                    }
                ]
            },
            file_format="yaml",
        )
        save_data(
            str(self.weekly),
            {
                "weekly_start": {edit.script_name: {"周常": 3}},
                "weekly_timeouts": {edit.script_name: [60] * 7},
            },
            file_format="yaml",
        )


class TestScriptEdit(ScriptServiceTestBase):
    def test_editor_prefills_only_a_unique_shortcut_without_writing(self):
        entry = self.config.parent / "March7th Launcher.exe"
        entry.touch()
        script = {"script_id": "March7th-Launcher", "script_path": ""}
        original = self.config.read_bytes()
        with (
            patch.object(self.service, "get_script", return_value=script),
            patch.object(self.service, "weekly_inputs", return_value=[60] * 7),
            patch.object(self.service, "get_script_switches", return_value=[]),
            patch.object(self.service, "get_script_options", return_value=[]),
            patch("src.service.script_entry._shortcut_targets") as scan,
        ):
            for path, candidates, expected in (
                ("", [entry], str(entry)),
                ("old/March7th Launcher.exe", [], "old/March7th Launcher.exe"),
                ("", [entry, self.config.parent / "other" / entry.name], ""),
                (str(entry), [], str(entry)),
            ):
                with self.subTest(path=path, candidates=candidates):
                    script["script_path"] = path
                    scan.reset_mock()
                    scan.return_value = candidates
                    view = self.service.script_edit_view("March7th-Launcher")
                    self.assertEqual(view["script"]["script_path"], expected)
                    self.assertEqual(script["script_path"], path)
                    if path == str(entry):
                        scan.assert_not_called()
                    else:
                        scan.assert_called_once_with(("March7th Launcher.exe",))
        self.assertEqual(self.config.read_bytes(), original)

    def test_discovered_cmd_keeps_weekly_settings_and_native_config(self):
        edit = replace(
            self.edit(script_path="D:/old/ok-ww.exe"),
            script_name="ok-ww",
            display_name="鸣潮",
        )
        self._seed(edit)
        directory = self.config.parent
        entry = directory / "ok-ww.cmd"
        entry.touch()
        self.assertEqual(
            self.service.find_script_entry("ok-ww", str(directory)), str(entry)
        )
        self.assertEqual(
            self.service.get_script("ok-ww")["script_path"], "D:/old/ok-ww.exe"
        )
        self.service.update_script(
            replace(edit, config_patch={**edit.config_patch, "script_path": str(entry)})
        )
        saved = self.service.get_script("ok-ww")
        self.assertEqual(saved["script_path"], str(entry))
        self.assertEqual(saved["script_id"], "ok-ww")
        self.assertEqual(
            load_data(str(self.weekly), file_format="yaml")["weekly_start"],
            {"ok-ww": {"周常": 3}},
        )
        with patch.object(
            utils_config, "get_config_path", return_value=str(self.config)
        ) as native_path:
            self.assertEqual(
                self.service.config_file_path("ok-ww"), (str(self.config), None)
            )
            native_path.assert_called_once_with("ok-ww")

    def test_no_log_settings_round_trip(self):
        for seconds, retries in ((300, 1), (0, 0)):
            with self.subTest(seconds=seconds, retries=retries):
                self.service.update_script(
                    self.edit(
                        no_log_timeout_seconds=seconds, no_log_max_retries=retries
                    )
                )
                saved = self.service.get_script("BetterGI")
                self.assertEqual(saved["no_log_timeout_seconds"], seconds)
                self.assertEqual(saved["no_log_max_retries"], retries)

    def test_invalid_no_log_settings_never_write(self):
        original = (self.config.read_bytes(), self.weekly.read_bytes())
        for key in ("no_log_timeout_seconds", "no_log_max_retries"):
            for value in (-1, True, 2147483648):
                with self.subTest(key=key, value=value):
                    with self.assertRaises(InvalidScript):
                        self.service.update_script(self.edit(**{key: value}))
                    self.assertEqual(
                        (self.config.read_bytes(), self.weekly.read_bytes()), original
                    )
                    self.switch.write.assert_not_called()

    def test_options_and_switches_save_together_in_same_native_file(self):
        from src.config.native_task_switch import NativeTaskSwitch
        from src.config.task.task_options import TaskOptions

        native = self.config.parent / "native.json"
        native.write_text(
            json.dumps(
                {
                    "TaskDefinitions": {"id": "任务"},
                    "TaskEnabledList": {"id": True},
                    "country": "蒙德",
                    "other": 7,
                }
            ),
            encoding="utf-8",
        )
        options = TaskOptions(
            "BetterGI",
            [
                {
                    "display_name": "领奖",
                    "config": "native.json",
                    "fields": [
                        {
                            "id": "country",
                            "display_name": "地区",
                            "keys": ["country"],
                            "type": "choice",
                            "values": ["蒙德", "枫丹"],
                        }
                    ],
                }
            ],
        )
        switch = NativeTaskSwitch(
            "BetterGI",
            [
                {
                    "config": "native.json",
                    "tasks_key": "TaskDefinitions",
                    "enabled_key": "TaskEnabledList",
                }
            ],
        )
        with (
            patch(
                "src.config.task.task_options.get_script_root_dir",
                return_value=str(native.parent),
            ),
            patch(
                "src.utils.utils_sub_config.get_script_root_dir",
                return_value=str(native.parent),
            ),
            patch.object(script_service, "task_options_of", return_value=options),
            patch.object(script_service, "native_task_switch_of", return_value=switch),
        ):
            self.service.update_script(
                replace(self.edit(), task_options={"country": "枫丹"})
            )
        actual = json.loads(native.read_text(encoding="utf-8"))
        self.assertEqual(actual["country"], "枫丹")
        self.assertFalse(actual["TaskEnabledList"]["id"])
        self.assertEqual(actual["other"], 7)

    def test_invalid_options_never_modify_main_or_native_files(self):
        options = Mock()
        options.prepare.side_effect = ValueError("未知选择")
        original = (self.config.read_bytes(), self.weekly.read_bytes())
        with (
            patch.object(script_service, "task_options_of", return_value=options),
            self.assertRaisesRegex(InvalidScript, "未知选择"),
        ):
            self.service.update_script(
                replace(self.edit(), task_options={"country": "unknown"})
            )
        self.assertEqual((self.config.read_bytes(), self.weekly.read_bytes()), original)
        options.write_prepared.assert_not_called()
        self.switch.write.assert_not_called()

    def test_options_reject_changed_script_path_before_writes(self):
        options = Mock()
        options.prepare.return_value = []
        original = (self.config.read_bytes(), self.weekly.read_bytes())
        with (
            patch.object(script_service, "task_options_of", return_value=options),
            self.assertRaisesRegex(InvalidScript, "修改脚本路径"),
        ):
            self.service.update_script(
                replace(
                    self.edit(script_path="D:/new/BetterGI.exe"),
                    task_options={"country": "枫丹"},
                )
            )
        self.assertEqual((self.config.read_bytes(), self.weekly.read_bytes()), original)
        options.write_prepared.assert_not_called()

    def test_second_options_validation_failure_is_reported_without_writes(self):
        options = Mock()
        error = ValueError("任务配置已变化，请刷新")
        options.prepare.side_effect = [[], error]
        original = (self.config.read_bytes(), self.weekly.read_bytes())
        with (
            patch.object(script_service, "task_options_of", return_value=options),
            self.assertRaisesRegex(InvalidScript, "任务配置已变化，请刷新") as raised,
        ):
            self.service.update_script(
                replace(self.edit(), task_options={"country": "枫丹"})
            )
        self.assertEqual(options.prepare.call_count, 2)
        self.assertIs(raised.exception.__cause__, error)
        self.assertEqual((self.config.read_bytes(), self.weekly.read_bytes()), original)
        options.write_prepared.assert_not_called()
        self.switch.write.assert_not_called()
        self.invalidate.assert_not_called()

    def test_invalid_edit_never_writes(self):
        edit = self.edit()
        original = (self.config.read_bytes(), self.weekly.read_bytes())
        for changes in (
            {"script_name": ""},
            {"display_name": " "},
            {"config_patch": {**edit.config_patch, "unknown": True}},
            {"config_patch": self.edit(script_path=" ").config_patch},
            {"config_patch": self.edit(block=1).config_patch},
            {"config_patch": self.edit(script_type="shell").config_patch},
            {"config_patch": self.edit(check_done="unknown").config_patch},
            {
                "config_patch": self.edit(
                    game_path=str(self.config.parent / "missing.exe")
                ).config_patch
            },
            {"weekly_timeouts": [None] * 6},
            {"weekly_timeouts": [True] * 7},
            {"weekly_timeouts": [86401] * 7},
            {"switches": {"任务": 1}},
        ):
            with self.subTest(changes=changes), self.assertRaises(InvalidScript):
                self.service.update_script(replace(edit, **changes))
            self.assertEqual(
                (self.config.read_bytes(), self.weekly.read_bytes()), original
            )
        self.invalidate.assert_not_called()
        self.switch_factory.assert_not_called()

    def test_game_arguments_save_independently(self):
        arguments = '--profile "中文 空格" --literal "a&b"'
        self.service.update_script(
            self.edit(game_arguments=arguments, script_arguments="--script")
        )
        saved = load_data(str(self.config), file_format="yaml", cached=True)[
            "script_list"
        ][0]
        self.assertEqual(saved["game_arguments"], arguments)
        self.assertEqual(saved["script_arguments"], "--script")

    def test_normalization_keeps_input_and_files_unchanged(self):
        edit = replace(
            self.edit(
                game_process_name=" ",
                script_arguments=" --中文 ",
                game_arguments=' --profile "中文 空格" ',
            ),
            display_name=" 原神 ",
        )
        original = self.config.read_bytes()
        cleaned = self.service.validate_script_edit(edit)
        self.assertEqual(cleaned.display_name, "原神")
        self.assertEqual(cleaned.config_patch["script_arguments"], "--中文")
        self.assertEqual(
            cleaned.config_patch["game_arguments"], '--profile "中文 空格"'
        )
        self.assertFalse(cleaned.config_patch["kill_game_after_done"])
        self.assertEqual(edit.display_name, " 原神 ")
        self.assertEqual(edit.config_patch["script_arguments"], " --中文 ")
        self.assertTrue(edit.config_patch["kill_game_after_done"])
        self.assertEqual(self.config.read_bytes(), original)

    def test_save_rechecks_missing_script_and_identity_conflict(self):
        for label, entries in (
            ("missing", []),
            (
                "conflict",
                [
                    {"display_name": "原神", **self.edit().config_patch},
                    {"display_name": "重复", "script_path": "C:/new.exe"},
                ],
            ),
        ):
            with self.subTest(label=label):
                edit = validate_edit(self.edit(script_path="C:/new.exe"))
                save_data(
                    str(self.config), {"script_list": entries}, file_format="yaml"
                )
                original = (self.config.read_bytes(), self.weekly.read_bytes())
                with self.assertRaises(InvalidScript):
                    self.service.update_script(edit)
                self.assertEqual(
                    (self.config.read_bytes(), self.weekly.read_bytes()), original
                )
        self.invalidate.assert_not_called()
        self.switch_factory.assert_not_called()

    def test_save_normalizes_timeouts_and_preserves_unedited_fields(self):
        edit = replace(
            self.edit(game_process_name=""),
            weekly_timeouts=[None, 0, 5, 60, 90, 120, 86400],
        )
        self.assertEqual(self.service.update_script(edit), "BetterGI")
        entry = load_data(str(self.config), file_format="yaml", cached=True)[
            "script_list"
        ][0]
        self.assertEqual(entry["other_field"], "保留")
        self.assertFalse(entry["kill_game_after_done"])
        self.assertEqual(
            load_data(str(self.weekly), file_format="yaml", cached=True),
            {
                "weekly_start": {"BetterGI": {"周常": 3}},
                "weekly_timeouts": {
                    "BetterGI": [DEFAULT_RUN_TIMEOUT, 0, 5, 60, 90, 120, 86400]
                },
            },
        )
        self.invalidate.assert_not_called()
        self.switch_factory.assert_called_once_with("BetterGI")
        self.switch.write.assert_called_once_with({"任务": False})

    def test_rename_moves_both_weekly_sections_and_uses_new_switch_target(self):
        for original, edited, expected in (
            (self.edit(), self.edit(script_path="C:/new.exe"), "new"),
            (
                replace(
                    self.edit(script_path="script.py", script_type="python"),
                    script_name="原神",
                ),
                replace(
                    self.edit(script_path="script.py", script_type="python"),
                    script_name="原神",
                    display_name="新脚本",
                ),
                "新脚本",
            ),
        ):
            with self.subTest(expected=expected):
                self._seed(original)
                self.invalidate.reset_mock()
                self.switch_factory.reset_mock()
                self.switch.reset_mock()
                self.assertEqual(self.service.update_script(edited), expected)
                self.assertEqual(
                    get_script_name(
                        load_data(str(self.config), file_format="yaml", cached=True)[
                            "script_list"
                        ][0]
                    ),
                    expected,
                )
                self.assertEqual(
                    load_data(str(self.weekly), file_format="yaml", cached=True),
                    {
                        "weekly_start": {expected: {"周常": 3}},
                        "weekly_timeouts": {expected: [60] * 7},
                    },
                )
                self.invalidate.assert_called_once_with(expected)
                self.switch_factory.assert_called_once_with(expected)
                self.switch.write.assert_called_once_with(edited.switches)

    def test_failure_stops_remaining_steps_without_retry(self):
        steps = ["config", "rename", "weekly", "invalidate", "switches"]
        for index, failed_step in enumerate(steps):
            with self.subTest(step=failed_step):
                self._seed(self.edit())
                events = Mock()
                events.config.side_effect = utils_config.save_config
                events.rename.side_effect = utils_weekly.rename_weekly
                events.weekly.side_effect = utils_weekly.save_weekly
                getattr(events, failed_step).side_effect = OSError(failed_step)
                with (
                    patch.object(utils_config, "save_config", events.config),
                    patch.object(utils_weekly, "rename_weekly", events.rename),
                    patch.object(utils_weekly, "save_weekly", events.weekly),
                    patch.object(
                        script_service, "invalidate_config", events.invalidate
                    ),
                    patch.object(
                        script_service,
                        "native_task_switch_of",
                        return_value=Mock(write=events.switches),
                    ),
                    self.assertRaisesRegex(OSError, failed_step),
                ):
                    self.service.update_script(self.edit(script_path="C:/new.exe"))
                self.assertEqual(
                    [call[0] for call in events.mock_calls], steps[: index + 1]
                )
                expected = "BetterGI" if index == 0 else "new"
                self.assertEqual(
                    get_script_name(
                        load_data(str(self.config), file_format="yaml", cached=True)[
                            "script_list"
                        ][0]
                    ),
                    expected,
                )

    def test_genshin_edit_does_not_initialize_native_config(self):
        factory = cache(set_config.GenshinConfig)
        with (
            patch.dict(set_config._CONFIGS, {"BetterGI": factory}, clear=True),
            patch.object(
                script_service, "invalidate_config", wraps=set_config.invalidate_config
            ) as invalidate,
            patch.object(script_service, "native_task_switch_of", return_value=None),
            patch("src.utils.utils_sub_config.load_config") as native_read,
            patch("src.utils.utils_sub_config.save_config") as native_write,
        ):
            set_config._CONFIGS["BetterGI"]()
            for edit in (
                self.edit(),
                replace(self.edit(), display_name="原神日常"),
                self.edit(script_arguments="--test"),
                self.edit(game_path=str(self.config)),
                replace(self.edit(), weekly_timeouts=[90] * 7),
            ):
                with self.subTest(edit=edit):
                    self.service.update_script(edit)
                    invalidate.assert_not_called()
            self.service.update_script(self.edit(script_path="D:/new/BetterGI.exe"))
            invalidate.assert_called_once_with("BetterGI")
            self.assertEqual(factory.cache_info().currsize, 0)
            native_read.assert_not_called()
            native_write.assert_not_called()


class TestScriptList(ScriptServiceTestBase):
    def _file(self, name):
        path = self.config.parent / name
        path.touch()
        return str(path)

    def test_add_infers_type_and_keeps_default_fields(self):
        for filename, script_type in (
            ("new.py", "python"),
            ("new.EXE", "external"),
            ("new.bat", "external"),
        ):
            with self.subTest(filename=filename):
                self._seed(self.edit())
                path = self._file(filename)
                result = self.service.add_script(path)
                self.assertEqual(result, {"script_name": "new", "display_name": "new"})
                entry = utils_config.get_script("new")
                self.assertEqual(entry["script_path"], path)
                self.assertEqual(entry["script_type"], script_type)
                self.assertEqual(entry["script_arguments"], "")
                self.assertEqual(entry["check_done"], "script_closed")
                self.assertTrue(entry["block"])

    def test_repeated_script_files_get_distinct_names(self):
        for filename in ("重复.py", "重复.bat", "重复.EXE"):
            with self.subTest(filename=filename):
                self._seed(self.edit())
                path = self._file(filename)
                results = [self.service.add_script(path) for _ in range(3)]
                self.assertEqual(
                    [result["script_name"] for result in results],
                    ["重复", "重复_2", "重复_3"],
                )
                entries = utils_config.load_config()["script_list"][1:]
                self.assertEqual(
                    [entry["display_name"] for entry in entries],
                    ["重复", "重复_2", "重复_3"],
                )
                self.assertNotIn("script_id", entries[0])
                self.assertEqual(entries[1]["script_id"], "重复_2")
                self.assertEqual(entries[2]["script_id"], "重复_3")
                self.assertEqual(
                    [entry["script_path"] for entry in entries], [path] * 3
                )
                self.assertEqual(
                    [entry["script_process_name"] for entry in entries], [[], [], []]
                )

    def test_mutations_preserve_other_config_with_one_read(self):
        path = self._file("新增.py")
        for operation in ("add", "remove", "update", "reorder"):
            with self.subTest(operation=operation):
                self._seed(self.edit())
                config = load_data(str(self.config), file_format="yaml", cached=True)
                original = config["script_list"][0]
                extra = {
                    "display_name": "其他",
                    "script_path": "other.py",
                    "custom": [1],
                }
                config["script_list"].append(extra)
                config["other_config"] = {"preserved": True}
                save_data(str(self.config), config, file_format="yaml")
                with patch.object(
                    utils_config, "load_config", wraps=utils_config.load_config
                ) as read:
                    if operation == "add":
                        self.service.add_script(path)
                    elif operation == "remove":
                        self.service.remove_script("BetterGI")
                    elif operation == "update":
                        self.service.update_script(self.edit(script_path="C:/new.exe"))
                    else:
                        self.service.reorder_scripts(["其他", "BetterGI"])
                    read.assert_called_once_with()
                saved = load_data(str(self.config), file_format="yaml", cached=True)
                self.assertEqual(saved["other_config"], {"preserved": True})
                self.assertIn(extra, saved["script_list"])
                if operation == "update":
                    self.assertEqual(
                        saved["script_list"][0],
                        {**original, "script_path": "C:/new.exe"},
                    )
                elif operation != "remove":
                    self.assertIn(original, saved["script_list"])

    def test_example_preset_keeps_selected_path_and_no_game_path(self):
        path = self._file("ok-ap.exe")
        result = self.service.add_script(path)
        self.assertEqual(result, {"script_name": "ok-ap", "display_name": "蓝色星原"})
        entry = utils_config.get_script("ok-ap")
        self.assertEqual(entry["script_path"], path)
        self.assertEqual(entry["game_path"], "")
        self.assertEqual(entry["game_process_name"], "AzurPromilia.exe")
        self.assertEqual(entry["game_arguments"], "-start=azurpromilia_launcher")
        self.assertEqual(entry["script_arguments"], "-t 1 -e")

    def test_example_does_not_copy_machine_paths_or_identity(self):
        path = self._file("OK-AP.EXE")
        template = {
            "script_list": [
                {
                    "display_name": "预设",
                    "script_path": "D:/else/ok-ap.exe",
                    "game_path": "D:/else/game.exe",
                    "script_id": "foreign",
                    "game_arguments": "--start",
                }
            ]
        }
        with patch.object(script_service, "load_data", return_value=template):
            result = self.service.add_script(path)
        entry = utils_config.get_script(result["script_name"])
        self.assertEqual(entry["script_path"], path)
        self.assertEqual(entry["game_path"], "")
        self.assertNotIn("script_id", entry)
        self.assertEqual(entry["game_arguments"], "--start")

    def test_example_shortcut_arguments_override_preset(self):
        target = self._file("ok-ap.exe")
        shortcut = self._file("preset.lnk")
        with patch.object(
            script_service, "read_shortcut", return_value=(target, "--custom", "")
        ):
            result = self.service.add_script(shortcut)
        entry = utils_config.get_script(result["script_name"])
        self.assertEqual(entry["script_arguments"], "--custom")
        self.assertEqual(entry["game_process_name"], "AzurPromilia.exe")
        self.assertEqual(entry["script_path"], target)

    def test_duplicate_adapted_exe_is_an_independent_plain_script(self):
        path = self._file("BetterGI.exe")
        original = utils_config.get_script("BetterGI")
        result = self.service.add_script(path)
        self.assertEqual(
            result, {"script_name": "BetterGI_2", "display_name": "原神_2"}
        )
        self.assertEqual(utils_config.get_script("BetterGI"), original)
        view = self.service.script_view("BetterGI_2")
        self.assertFalse(view["script"]["adapted"])
        self.assertEqual(view["dailies"], [])
        self.assertEqual(view["weeklies"], [])
        self.assertEqual(self.service.get_script_options("BetterGI_2"), [])
        self.assertEqual(self.service.get_script_switches("BetterGI_2"), [])
        weekly = load_data(str(self.weekly), file_format="yaml", cached=True)
        self.assertEqual(weekly["weekly_timeouts"]["BetterGI"], [60] * 7)
        self.assertEqual(
            weekly["weekly_timeouts"]["BetterGI_2"], [DEFAULT_RUN_TIMEOUT] * 7
        )
        self.assertNotIn("BetterGI_2", weekly["weekly_start"])

    def test_suffix_collision_and_reorder_delete_preserve_identity(self):
        path = self._file("BetterGI.exe")
        self.service.add_script(self._file("BetterGI_2.py"))
        self.assertEqual(self.service.add_script(path)["script_name"], "BetterGI_3")
        self.assertEqual(self.service.add_script(path)["script_name"], "BetterGI_4")
        self.service.reorder_scripts(
            ["BetterGI_4", "BetterGI", "BetterGI_3", "BetterGI_2"]
        )
        self.service.remove_script("BetterGI")
        self.service.remove_script("BetterGI_3")
        entries = utils_config.load_config()["script_list"]
        self.assertEqual(
            [get_script_name(entry) for entry in entries], ["BetterGI_4", "BetterGI_2"]
        )
        self.assertEqual(entries[0]["script_path"], path)
        self.assertFalse(self.service.script_view("BetterGI_4")["script"]["adapted"])
        weekly = load_data(str(self.weekly), file_format="yaml", cached=True)
        self.assertEqual(set(weekly["weekly_timeouts"]), {"BetterGI_4", "BetterGI_2"})

    def test_duplicate_edit_keeps_id_and_separate_timeout(self):
        path = self._file("BetterGI.exe")
        self.service.add_script(path)
        edit = replace(
            self.edit(script_path=path, script_arguments="--second"),
            script_name="BetterGI_2",
            display_name="第二轮",
            weekly_timeouts=[90] * 7,
            switches={},
        )
        self.assertEqual(self.service.validate_script_edit(edit), edit)
        self.assertEqual(self.service.update_script(edit), "BetterGI_2")
        new_path = self._file("other.exe")
        self.assertEqual(
            self.service.update_script(
                replace(
                    edit, config_patch={**edit.config_patch, "script_path": new_path}
                )
            ),
            "BetterGI_2",
        )
        saved = utils_config.get_script("BetterGI_2")
        self.assertEqual(saved["script_id"], "BetterGI_2")
        self.assertEqual(saved["display_name"], "第二轮")
        self.assertEqual(saved["script_path"], new_path)
        self.assertEqual(saved["script_arguments"], "--second")
        weekly = load_data(str(self.weekly), file_format="yaml", cached=True)
        self.assertEqual(weekly["weekly_timeouts"]["BetterGI"], [60] * 7)
        self.assertEqual(weekly["weekly_timeouts"]["BetterGI_2"], [90] * 7)
        self.assertNotIn("other", weekly["weekly_timeouts"])

    def test_invalid_file_and_shortcut_do_not_write(self):
        before = (self.config.read_bytes(), self.weekly.read_bytes())
        for path in (
            "",
            str(self.config.parent / "missing.py"),
            self._file("notes.txt"),
        ):
            with self.subTest(path=path), self.assertRaises(InvalidScript):
                self.service.add_script(path)
        with (
            patch.object(
                script_service, "read_shortcut", side_effect=OSError("broken link")
            ),
            self.assertRaisesRegex(InvalidScript, "broken link"),
        ):
            self.service.add_script(self._file("broken.lnk"))
        self.assertEqual((self.config.read_bytes(), self.weekly.read_bytes()), before)
        self.invalidate.assert_not_called()

    def test_add_and_remove_coordinate_config_and_weekly(self):
        path = self._file("新增.py")
        self.assertEqual(
            self.service.add_script(path),
            {"script_name": "新增", "display_name": "新增"},
        )
        self.assertEqual(utils_config.get_script("新增")["script_path"], path)
        weekly = load_data(str(self.weekly), file_format="yaml", cached=True)
        self.assertEqual(weekly["weekly_timeouts"]["新增"], [DEFAULT_RUN_TIMEOUT] * 7)
        self.assertEqual(weekly["weekly_start"], {"BetterGI": {"周常": 3}})
        self.invalidate.assert_called_once_with("新增")
        self.invalidate.reset_mock()

        self.service.remove_script("新增")
        self.assertIsNone(utils_config.get_script("新增"))
        self.assertEqual(
            load_data(str(self.weekly), file_format="yaml", cached=True),
            {
                "weekly_timeouts": {"BetterGI": [60] * 7},
                "weekly_start": {"BetterGI": {"周常": 3}},
            },
        )
        self.assertTrue(Path(path).is_file())
        self.invalidate.assert_not_called()

    def test_add_shortcut_preserves_target_and_arguments(self):
        target = self._file("new.exe")
        shortcut = self._file("shortcut.lnk")
        arguments = '--profile "中文 100% #1" --daily'
        with patch.object(
            script_service, "read_shortcut", return_value=(target, arguments, "")
        ) as read:
            result = self.service.add_script(shortcut)
        read.assert_called_once_with(shortcut)
        self.assertEqual(result, {"script_name": "new", "display_name": "new"})
        entry = utils_config.get_script("new")
        self.assertEqual(entry["script_path"], target)
        self.assertEqual(entry["script_arguments"], arguments)
        self.invalidate.assert_called_once_with("new")

    def test_shortcuts_to_same_exe_keep_their_own_arguments(self):
        target = self._file("March7th Launcher.exe")
        with patch.object(
            script_service,
            "read_shortcut",
            side_effect=[(target, "--first", ""), (target, "--second", "")],
        ):
            first = self.service.add_script(self._file("first.lnk"))
            second = self.service.add_script(self._file("second.lnk"))
        self.assertEqual(first["script_name"], "March7th-Launcher")
        self.assertEqual(second["script_name"], "March7th-Launcher_2")
        for result, arguments in ((first, "--first"), (second, "--second")):
            entry = utils_config.get_script(result["script_name"])
            self.assertEqual(entry["script_path"], target)
            self.assertEqual(entry["script_arguments"], arguments)

    def test_shortcut_with_different_working_directory_does_not_write(self):
        before = (self.config.read_bytes(), self.weekly.read_bytes())
        target = self._file("new.exe")
        with (
            patch.object(
                script_service,
                "read_shortcut",
                return_value=(target, "--daily", str(self.config.parent / "other")),
            ),
            self.assertRaisesRegex(InvalidScript, "不同的工作目录"),
        ):
            self.service.add_script(self._file("shortcut.lnk"))
        self.assertEqual((self.config.read_bytes(), self.weekly.read_bytes()), before)
        self.invalidate.assert_not_called()

    def test_shortcut_accepts_equivalent_working_directory_and_environment(self):
        target = self._file("new.exe")
        # 仅设置单个测试变量，避免重建整份进程环境。
        os.environ["SHORTCUT_TEST_ROOT"] = str(self.config.parent)
        try:
            with patch.object(
                script_service,
                "read_shortcut",
                return_value=(
                    "${SHORTCUT_TEST_ROOT}/new.exe",
                    "--daily",
                    "${SHORTCUT_TEST_ROOT}/.",
                ),
            ):
                self.service.add_script(self._file("shortcut.lnk"))
        finally:
            os.environ.pop("SHORTCUT_TEST_ROOT", None)
        entry = utils_config.get_script("new")
        self.assertEqual(entry["script_path"], target)
        self.assertEqual(entry["script_arguments"], "--daily")

    def test_reorder_preserves_entries_and_unknown_fields(self):
        first = {"script_path": "a.py", "display_name": "一", "custom": [1, 2]}
        second = {"script_path": "b.exe", "display_name": "二"}
        save_data(
            str(self.config),
            {"script_list": [first, second], "other": True},
            file_format="yaml",
        )
        weekly_before = self.weekly.read_bytes()
        self.service.reorder_scripts(["b", "一"])
        self.assertEqual(
            load_data(str(self.config), file_format="yaml", cached=True),
            {"script_list": [second, first], "other": True},
        )
        self.assertEqual(self.weekly.read_bytes(), weekly_before)
        self.invalidate.assert_not_called()

    def test_stale_duplicate_and_invalid_orders_do_not_write(self):
        before = self.config.read_bytes()
        for order in ([], ["BetterGI", "BetterGI"], ["unknown"], "BetterGI", [False]):
            with self.subTest(order=order), self.assertRaises(InvalidScript):
                self.service.reorder_scripts(order)
        self.assertEqual(self.config.read_bytes(), before)

    def test_unknown_or_last_script_cannot_be_removed(self):
        before = (self.config.read_bytes(), self.weekly.read_bytes())
        for name in ("unknown", "BetterGI"):
            with self.subTest(name=name), self.assertRaises(InvalidScript):
                self.service.remove_script(name)
        self.assertEqual((self.config.read_bytes(), self.weekly.read_bytes()), before)

    def test_add_failure_stops_remaining_steps_without_retry(self):
        path = self._file("新增.py")
        steps = ["config", "weekly", "invalidate"]
        for index, failed_step in enumerate(steps):
            with self.subTest(step=failed_step):
                self._seed(self.edit())
                events = Mock()
                events.config.side_effect = utils_config.save_config
                events.weekly.side_effect = utils_weekly.ensure_weekly_entry
                getattr(events, failed_step).side_effect = OSError(failed_step)
                with (
                    patch.object(utils_config, "save_config", events.config),
                    patch.object(utils_weekly, "ensure_weekly_entry", events.weekly),
                    patch.object(
                        script_service, "invalidate_config", events.invalidate
                    ),
                    self.assertRaisesRegex(OSError, failed_step),
                ):
                    self.service.add_script(path)
                self.assertEqual(
                    [call[0] for call in events.mock_calls], steps[: index + 1]
                )
                self.assertEqual(utils_config.get_script("新增") is not None, index > 0)
                self.assertEqual(
                    "新增"
                    in load_data(str(self.weekly), file_format="yaml", cached=True)[
                        "weekly_timeouts"
                    ],
                    index > 1,
                )

    def test_remove_failure_stops_remaining_steps_without_retry(self):
        path = self._file("新增.py")
        steps = ["config", "weekly"]
        for index, failed_step in enumerate(steps):
            with self.subTest(step=failed_step):
                self._seed(self.edit())
                self.service.add_script(path)
                self.invalidate.reset_mock()
                events = Mock()
                events.config.side_effect = utils_config.save_config
                events.weekly.side_effect = utils_weekly.delete_weekly
                getattr(events, failed_step).side_effect = OSError(failed_step)
                with (
                    patch.object(utils_config, "save_config", events.config),
                    patch.object(utils_weekly, "delete_weekly", events.weekly),
                    self.assertRaisesRegex(OSError, failed_step),
                ):
                    self.service.remove_script("新增")
                self.assertEqual(
                    [call[0] for call in events.mock_calls], steps[: index + 1]
                )
                self.assertEqual(
                    utils_config.get_script("新增") is not None, index == 0
                )
                self.assertIn(
                    "新增",
                    load_data(str(self.weekly), file_format="yaml", cached=True)[
                        "weekly_timeouts"
                    ],
                )
                self.invalidate.assert_not_called()
