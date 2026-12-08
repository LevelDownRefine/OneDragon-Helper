"""BGI 一条龙旧格式与用户编辑后的任务表兼容性。"""

import copy
import unittest
from unittest.mock import patch

from src.config.set_config import get_daily_readback
from src.config.task.daily import BgiDaily, Daily
from src.config.task.task_declarations import get_daily_configs


class TestBgiReadback(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch(
                "src.utils.utils_sub_config._load_config_yml",
                return_value={"script_list": []},
            )
        )
        self.daily = BgiDaily("BetterGI", get_daily_configs("BetterGI")[0], "原神")

    def test_legacy_task_names_are_read_and_written_without_migration(self):
        for fields in ({}, {"TaskDefinitions": {}}, {"TaskDefinitions": None}):
            config = fields | {"TaskEnabledList": {"自动秘境": False, "领取邮件": True}}
            expected = copy.deepcopy(config)
            expected["TaskEnabledList"]["自动秘境"] = True
            with (
                self.subTest(definitions=fields),
                patch.object(self.daily, "_load_daily_config", return_value=config),
                patch.object(self.daily, "_save_daily_config") as save,
            ):
                self.assertIs(self.daily.read_enabled(), False)
                self.assertTrue(self.daily.set_enabled(True))
                save.assert_called_once_with(expected)
                self.assertEqual(config, expected)

    def test_unavailable_switch_is_logged_and_never_guessed_or_written(self):
        cases = (
            {},
            {"TaskEnabledList": None},
            {"TaskEnabledList": []},
            {"TaskEnabledList": {"自动秘境": "true"}},
            {"TaskEnabledList": {"自动秘境": 1}},
            {"TaskDefinitions": [], "TaskEnabledList": {"自动秘境": True}},
            {
                "TaskDefinitions": {"mail": "领取邮件"},
                "TaskEnabledList": {"mail": True},
            },
            {"TaskDefinitions": {"domain": "自动秘境"}, "TaskEnabledList": {}},
            {
                "TaskDefinitions": {"first": "自动秘境", "copy": "自动秘境"},
                "TaskEnabledList": {"first": True, "copy": False},
            },
        )
        for config in cases:
            original = copy.deepcopy(config)
            with (
                self.subTest(config=config),
                patch.object(self.daily, "_load_daily_config", return_value=config),
                patch.object(self.daily, "_save_daily_config") as save,
                self.assertLogs("src.config.task.daily", level="WARNING"),
            ):
                self.assertIsNone(self.daily.read_enabled())
                self.assertFalse(self.daily.set_enabled(False))
                save.assert_not_called()
                self.assertEqual(config, original)

    def test_missing_native_task_does_not_hide_other_daily_rows(self):
        config = {
            "DomainName": "铭记之谷",
            "TaskDefinitions": {
                "mail": "领取邮件",
                "pot": "领取尘歌壶奖励",
                "stygian": "自动幽境危战",
                "domain": "自动秘境",
                "reward": "领取每日奖励",
                "miliastra": "千星",
                "weekly": "周常",
                "fodder": "狗粮",
            },
            "TaskEnabledList": {
                "mail": True,
                "pot": True,
                "stygian": False,
                "domain": True,
                "reward": True,
                "miliastra": True,
                "weekly": False,
                "fodder": True,
            },
        }
        with (
            patch.object(Daily, "_load_daily_config", return_value=config),
            # 幽境危战的开关在另一份文件（一条龙配置即本用例的 config 之外的 routine），
            # 此处显式判为无真相，避免读进真实安装目录。
            patch.object(Daily, "_load_routine_config", return_value=None),
            self.assertLogs("src.config.task.daily", level="WARNING"),
        ):
            records = get_daily_readback("BetterGI")
        self.assertEqual([r["enabled"] for r in records], [True, None, None, None])
        self.assertEqual(records[0]["task"], "铭记之谷")
        self.assertEqual(records[2]["name"], "首领讨伐")
        self.assertEqual(records[3]["name"], "幽境危战")
