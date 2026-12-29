"""任务附带选项的声明范围、资源物化与隔离文件往返。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.config.task import task_options as mod


class TestTaskOptions(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.object(mod, "get_script_root_dir", return_value=str(self.root))
        )
        self.enterContext(
            patch(
                "src.utils.utils_sub_config.get_script_root_dir",
                return_value=str(self.root),
            )
        )
        self.groups = [
            {
                "display_name": "任务",
                "config": "native.json",
                "fields": [
                    {
                        "id": "enabled",
                        "display_name": "子项",
                        "keys": ["nested", "enabled"],
                        "type": "bool",
                    },
                    {
                        "id": "mode",
                        "display_name": "模式",
                        "keys": ["mode"],
                        "type": "choice",
                        "values": ["a", "b"],
                    },
                    {
                        "id": "targets",
                        "display_name": "目标",
                        "keys": ["targets"],
                        "type": "multi",
                        "values": ["a", "b"],
                        "min_items": 1,
                    },
                ],
            }
        ]
        self.options = mod.TaskOptions("demo", self.groups)
        self.path = self.root / "native.json"
        self.seed = {
            "nested": {"enabled": True, "other": 8},
            "mode": "a",
            "targets": ["b", "a"],
            "keep": 12,
        }
        self.path.write_text(json.dumps(self.seed), encoding="utf-8")

    def test_genshin_completion_action_is_explicit_and_preserves_native_tasks(self):
        path = self.root / "User/OneDragon/默认配置.json"
        path.parent.mkdir(parents=True)
        config = {
            "CompletionAction": "无",
            "TaskDefinitions": {"mail": "领取邮件"},
            "TaskEnabledList": {"mail": False},
            "PartyName": "自己的队伍",
        }
        path.write_text(json.dumps(config), encoding="utf-8")
        original = path.read_bytes()
        options = mod.task_options_of("BetterGI")
        rows = options.read()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["id"], "completion_action")
        self.assertEqual(row["value"], "无")
        self.assertEqual(row["tasks"], [])
        self.assertEqual(
            [choice["physical_name"] for choice in row["choices"]],
            ["无", "关闭游戏", "关闭软件", "关闭游戏和软件", "关机"],
        )
        self.assertEqual(path.read_bytes(), original)
        config["PartyName"] = "外部修改的队伍"
        path.write_text(json.dumps(config), encoding="utf-8")
        options.write_prepared(options.prepare({"completion_action": "关闭游戏"}))
        config["CompletionAction"] = "关闭游戏"
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), config)

    def test_genshin_missing_completion_action_is_not_initialized(self):
        options = mod.task_options_of("BetterGI")
        self.assertEqual(options.read(), [])
        path = self.root / "User/OneDragon/默认配置.json"
        self.assertFalse(path.exists())
        path.parent.mkdir(parents=True)
        path.write_text("{}", encoding="utf-8")
        self.assertEqual(options.read(), [])
        with self.assertRaises(ValueError):
            options.prepare({"completion_action": "关闭游戏"})
        self.assertEqual(path.read_text(encoding="utf-8"), "{}")

    def test_round_trip_preserves_unsubmitted_fields_and_external_edits(self):
        self.assertEqual(self.options.read()[2]["value"], ["b", "a"])
        self.seed["keep"] = 99
        self.path.write_text(json.dumps(self.seed), encoding="utf-8")
        self.options.write_prepared(
            self.options.prepare({"enabled": False, "mode": "b", "targets": ["a"]})
        )
        self.assertEqual(
            json.loads(self.path.read_text()),
            {
                "nested": {"enabled": False, "other": 8},
                "mode": "b",
                "targets": ["a"],
                "keep": 99,
            },
        )

    def test_rejects_invalid_inputs_before_any_write(self):
        original = self.path.read_bytes()
        for values in [
            {"enabled": 1},
            {"mode": 2},
            {"mode": "unknown"},
            {"unknown": True},
            {"targets": []},
            {"targets": ["a", "a"]},
            {"targets": ["x"]},
        ]:
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.options.prepare(values)
            self.assertEqual(self.path.read_bytes(), original)

    def test_missing_files_and_fields_are_not_filled_or_created(self):
        self.path.unlink()
        self.assertEqual(self.options.read(), [])
        with self.assertRaises(ValueError):
            self.options.prepare({"mode": "b"})
        self.assertFalse(self.path.exists())
        self.path.write_text('{"nested": {}, "mode": "b"}', encoding="utf-8")
        self.assertEqual([row["id"] for row in self.options.read()], ["mode"])
        self.assertEqual(self.options.read()[0]["value"], "b")
        with self.assertRaises(ValueError):
            self.options.prepare({"enabled": True})
        self.assertEqual(json.loads(self.path.read_text()), {"nested": {}, "mode": "b"})

    def test_same_file_groups_merge_nested_options(self):
        self.groups.append(
            {
                "display_name": "另一任务",
                "config": "native.json",
                "fields": [
                    {
                        "id": "extra",
                        "display_name": "额外",
                        "keys": ["other", "flag"],
                        "type": "bool",
                    }
                ],
            }
        )
        self.seed["other"] = {"flag": False}
        self.path.write_text(json.dumps(self.seed), encoding="utf-8")
        pending = self.options.prepare({"enabled": False, "extra": True})
        self.assertEqual(len(pending), 1)
        self.options.write_prepared(pending)
        actual = json.loads(self.path.read_text())
        self.assertFalse(actual["nested"]["enabled"])
        self.assertTrue(actual["other"]["flag"])

    def test_current_unknown_value_can_be_preserved(self):
        self.seed["mode"] = "new upstream value"
        self.path.write_text(json.dumps(self.seed), encoding="utf-8")
        self.assertEqual(
            self.options.read()[1]["choices"][-1]["physical_name"], "new upstream value"
        )
        self.options.prepare({"mode": "new upstream value"})

    def test_local_sources_expand_without_executing_script(self):
        field = self.groups[0]["fields"][1]
        del field["values"]
        for source, files, expected in [
            (
                {"path": "characters.json", "field": "zh"},
                {"characters.json": '{"one":{"zh":"甲"},"two":{"zh":"乙"}}'},
                ["甲", "乙"],
            ),
            (
                {"path": "routes", "prefix": "冒险家协会_"},
                {
                    "routes/冒险家协会_枫丹.json": "{}",
                    "routes/冒险家协会_蒙德.json": "{}",
                    "routes/其他.json": "{}",
                },
                ["枫丹", "蒙德"],
            ),
            (
                {
                    "path": "agents.py",
                    "enum": "AgentEnum",
                    "argument": 1,
                    "prepend": ["随机"],
                },
                {
                    "agents.py": 'raise RuntimeError("must not execute")\nclass AgentEnum:\n    ONE = Agent("one", "甲")\n    TWO = Agent("two", "乙")\n'
                },
                ["随机", "甲", "乙"],
            ),
            (
                {"path": "areas.json", "key": ["areas"]},
                {"areas.json": '{"areas":{"甲":{},"乙":{}}}'},
                ["甲", "乙"],
            ),
        ]:
            with self.subTest(source=source):
                field["source"] = source
                for name, content in files.items():
                    path = self.root / name
                    path.parent.mkdir(exist_ok=True)
                    path.write_text(content, encoding="utf-8")
                self.assertEqual(
                    [
                        choice["physical_name"]
                        for choice in self.options._choices(field)
                    ],
                    expected,
                )

    def test_okap_home_options_preserve_seed_quantities(self):
        config_dir = self.root / "data/apps/ok-ap/working/configs"
        config_dir.mkdir(parents=True)
        home = config_dir / "HomeDailyTask.json"
        home.write_text(
            json.dumps({"自动买种子": False, "调整耕作小屋": False, "金麦种子": 45}),
            encoding="utf-8",
        )
        options = mod.task_options_of("ok-ap")
        options.write_prepared(
            options.prepare({"ap_buy_seeds": True, "ap_adjust_farm": True})
        )
        self.assertEqual(
            json.loads(home.read_text(encoding="utf-8")),
            {"自动买种子": True, "调整耕作小屋": True, "金麦种子": 45},
        )

    def test_endfield_double_claim_writes_daily_battle(self):
        config_dir = self.root / "data/apps/ok-ef/working/configs"
        config_dir.mkdir(parents=True)
        config = config_dir / "DailyBattleTask.json"
        config.write_text(
            json.dumps({"优先双倍领取": False, "体力本": "枢纽区"}), encoding="utf-8"
        )
        options = mod.task_options_of("ok-ef")
        options.write_prepared(options.prepare({"ef_double_claim": True}))
        self.assertEqual(
            json.loads(config.read_text(encoding="utf-8")),
            {"优先双倍领取": True, "体力本": "枢纽区"},
        )

    def test_endfield_options_write_the_daily_task_files(self):
        config_dir = self.root / "data/apps/ok-ef/working/configs"
        config_dir.mkdir(parents=True)
        cases = (
            (
                "RegionalBuildTask",
                "据点兑换仅购买优先商品",
                "regional_priority_only",
                False,
                True,
            ),
            (
                "DailyDeliveryTask",
                "到达方式",
                "delivery_arrival_mode",
                "仅滑索",
                "网格导航",
            ),
        )
        for name, key, _, initial, _ in cases:
            (config_dir / f"{name}.json").write_text(
                json.dumps({key: initial}), encoding="utf-8"
            )
        source = config_dir.parent / "assets/data/delivery_area.json"
        source.parent.mkdir(parents=True)
        source.write_text('{"delivery_area_config": {}}', encoding="utf-8")
        options = mod.task_options_of("ok-ef")
        rows = {row["id"]: row for row in options.read()}
        self.assertEqual(rows["delivery_arrival_mode"]["tasks"], ["自动送货"])
        self.assertNotIn("yingtuo_claim_reward", rows)
        options.write_prepared(
            options.prepare({ident: selected for _, _, ident, _, selected in cases})
        )
        self.assertEqual(
            {
                path.stem: json.loads(path.read_text(encoding="utf-8"))
                for path in config_dir.iterdir()
            },
            {name: {key: selected} for name, key, _, _, selected in cases},
        )

    def test_accepted_scope_is_declared(self):
        declarations = mod.load_declarations()
        self.assertEqual(
            set(declarations),
            {"ok-ap", "ok-ef", "ok-ww", "BetterGI", "OneDragon-Launcher", "ok-nte"},
        )
        self.assertEqual(
            [group["display_name"] for group in declarations["BetterGI"]],
            ["完成后操作", "领取每日奖励"],
        )
        self.assertNotIn(
            "随便观",
            [group["display_name"] for group in declarations["OneDragon-Launcher"]],
        )
        self.assertNotIn(
            "一咖舍", [group["display_name"] for group in declarations["ok-nte"]]
        )

    def test_options_extend_existing_switch_declaration(self):
        from src.config.native_task_switch import load_native_task_switch_map

        options = mod.load_declarations()
        switches = load_native_task_switch_map()
        self.assertTrue(set(options) <= set(switches))
        standalone = [
            (script, group["display_name"])
            for script, groups in options.items()
            for group in groups
            if not group["tasks"]
        ]
        self.assertEqual(standalone, [("BetterGI", "完成后操作"), ("ok-ef", "刷体力")])
        self.assertEqual(options["ok-nte"][0]["tasks"], ["日常领取"])
        self.assertNotIn("options", switches["ok-nte"][0])

    def test_absent_script_has_no_options(self):
        with patch.object(mod, "get_script_root_dir", return_value=None):
            self.assertEqual(self.options.read(), [])

    def test_corrupt_resource_omits_only_affected_choice(self):
        field = self.groups[0]["fields"][1]
        del field["values"]
        field["source"] = {"path": "broken.json", "field": "zh"}
        (self.root / "broken.json").write_text("{broken", encoding="utf-8")
        with self.assertLogs(mod.logger, level="WARNING") as logs:
            self.assertEqual(
                [row["id"] for row in self.options.read()], ["enabled", "targets"]
            )
        self.assertIn("JSONDecodeError", logs.output[0])

    def test_changed_upstream_resource_shape_is_reported_and_omitted(self):
        field = self.groups[0]["fields"][1]
        del field["values"]
        field["source"] = {"path": "changed.json", "field": "zh"}
        for content in ["[]", '{"one":{"name":"renamed"}}', '{"one":{"zh":1}}']:
            with self.subTest(content=content):
                (self.root / "changed.json").write_text(content, encoding="utf-8")
                with self.assertLogs(mod.logger, level="WARNING") as logs:
                    self.assertEqual(
                        [row["id"] for row in self.options.read()],
                        ["enabled", "targets"],
                    )
                self.assertIn("ValueError", logs.output[0])

    def test_undeclared_script_does_not_read_user_configuration(self):
        with patch.object(
            mod, "get_script_root_dir", side_effect=AssertionError("unexpected IO")
        ):
            self.assertEqual(mod.TaskOptions("custom", []).read(), [])
