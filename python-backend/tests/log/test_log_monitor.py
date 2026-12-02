"""测试日志解析器"""

import logging as _logging
import os
import tempfile
import unittest
from datetime import datetime as _dt_real
from pathlib import Path
from unittest import mock

import src.log.monitor as collect_log
from src.log import (
    BGILogParser,
    M7ALogParser,
    MaaLogParser,
    OkApLogParser,
    OkEfLogParser,
    OkNteLogParser,
    OkWwLogParser,
    ScriptLogStatus,
    ZZZLogParser,
    parse_log,
)
from src.utils.utils_io import load_data, parse_data, save_data
from src.utils.utils_logger import today
from src.utils.utils_sub_config import get_script_name
from tests.support.framework_log import temp_framework_root


def _parse_content(parser, content: str) -> dict:
    """把 content 当作日志正文走 parser.parse()，返回解析结果（绕过真实日志文件读写）。

    Args:
        parser: 各 *LogParser 实例。
        content: 充当日志正文的文本。

    Returns:
        parse() 的解析结果 dict。
    """
    with tempfile.TemporaryDirectory() as tmp:
        log_file = Path(tmp) / "test.log"
        log_file.write_text("", encoding="utf-8")
        with (
            mock.patch.object(type(parser), "get_log_path", return_value=log_file),
            mock.patch.object(type(parser), "_read_file", return_value=content),
        ):
            return parser.parse()


class OkApLogTests(unittest.TestCase):
    def test_daily_completed_and_recoverable_startup_error(self):
        content = (
            "2026-12-02 12:37:12 ERROR start_controller:Game window is not connected\n"
            "2026-12-02 12:38:43 INFO TaskExecutor DailyTask:日常完成!\n"
        )
        result = _parse_content(OkApLogParser(), content)
        self.assertTrue(result["daily_done"])
        self.assertEqual(result["status"], ScriptLogStatus.SUCCESS)
        self.assertEqual(result["errors"], [])
        self.assertEqual(
            collect_log._prepare_action_lists(
                [{"script_name": "ok-ap", "result": result}]
            ),
            ([], []),
        )

    def test_failure_without_completion_and_error_is_reported(self):
        content = (
            "2026-12-02 12:31:09 INFO TaskExecutor DailyTask:开始执行日常任务...\n"
            "2026-12-02 12:31:39 ERROR TaskExecutor TaskExecutor:一键日常 exception stopped\n"
        )
        result = _parse_content(OkApLogParser(), content)
        self.assertFalse(result["daily_done"])
        self.assertEqual(result["status"], ScriptLogStatus.FAILED)
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("exception stopped", result["errors"][0])
        self.assertEqual(
            collect_log._prepare_action_lists(
                [{"script_name": "ok-ap", "result": result}]
            ),
            (["ok-ap"], ["ok-ap"]),
        )

    def test_supported_and_no_log(self):
        self.assertIn("ok-ap", {parser.script_name for parser in collect_log._PARSERS})
        with tempfile.TemporaryDirectory() as directory:
            result = parse_log("ok-ap", str(Path(directory) / "missing.exe"))
        self.assertEqual(result["status"], ScriptLogStatus.NO_LOG)
        self.assertFalse(result["daily_done"])


class TestLogParser(unittest.TestCase):
    def test_quoted_yaml_pattern_finds_matching_log(self):
        for quote in ("'", '"'):
            with self.subTest(quote=quote), tempfile.TemporaryDirectory() as directory:
                folder = Path(directory)
                expected = folder / "run.log"
                expected.write_text("done", encoding="utf-8")
                (folder / "zzz.txt").write_text("unrelated", encoding="utf-8")
                settings = parse_data(
                    f"log_path: {quote}*.log{quote}", file_format="yaml"
                )
                script = {"script_path": str(folder / "tool.exe")}
                with mock.patch(
                    "src.utils.utils_sub_config.get_log_paths", return_value=settings
                ):
                    path = collect_log.resolve_log_path(script, analysis=True)
                self.assertEqual(OkWwLogParser().get_log_path(str(path)), expected)

    def test_daily_completion_determines_status_for_each_parser(self):
        for parser_type, completed, incomplete in (
            (
                OkEfLogParser,
                "成功任务:\n  ⭐日常奖励",
                "执行状态: 完成\n失败任务:\n  ⭐日常奖励",
            ),
            (
                OkWwLogParser,
                "INFO current daily progress 180",
                "INFO TaskExecutor:Successfully Executed Task",
            ),
            (M7ALogParser, "游戏终止：StarRail\n每日实训已完成", "游戏终止：StarRail"),
            (
                OkNteLogParser,
                "INFO DailyRoutineTask:任务完成: 日常领取",
                "INFO TaskExecutor DailyTask:Task completed",
            ),
            (
                BGILogParser,
                "今日奖励已领取\n一条龙和配置组任务结束",
                '检查每日奖励结果："未领取"，请手动检查！\n一条龙和配置组任务结束',
            ),
            (
                ZZZLogParser,
                "[INFO]: 指令[ 一条龙 ] 执行成功 返回状态 全部结束\n日常奖励领取成功",
                "[INFO]: 指令[ 一条龙 ] 执行成功 返回状态 全部结束",
            ),
        ):
            for done, content in ((True, completed), (False, incomplete)):
                with self.subTest(parser=parser_type.__name__, done=done):
                    result = _parse_content(parser_type(), content)
                    self.assertEqual(
                        result["status"],
                        ScriptLogStatus.SUCCESS if done else ScriptLogStatus.FAILED,
                    )
                    self.assertIs(result["daily_done"], done)
                    self.assertNotIn("extra", result)

    def test_parse_log_rejects_unsupported(self):
        """不支持的脚本在 parse_logs 入口已过滤，进入 parse_log 即不可能 → 断言失败。"""
        with self.assertRaises(AssertionError):
            parse_log("unsupported-script")


class TestCollectLogSetup(unittest.TestCase):
    """测试 collect_log 的日志落盘配置（独立、仅标准库）。"""

    def test_get_root_dir_points_to_project_root(self):
        """get_root_dir 应落在项目根（含 src/ 与 config/config.example.yml）。"""
        root = collect_log.get_root_dir()
        self.assertTrue(os.path.isdir(os.path.join(root, "python-backend", "src")))
        self.assertTrue(
            os.path.isfile(os.path.join(root, "config", "config.example.yml"))
        )

    def test_setup_logging_writes_to_framework_log(self):
        """monitor 复用框架 setup_logging，日志写入 <root>/logs 的当日 gui 文件
        （用临时根避免污染真实 logs），且不写 collect_log.log。"""
        self.addCleanup(_logging.getLogger().setLevel, _logging.getLogger().level)
        with temp_framework_root() as tmp:
            collect_log.setup_logging()
            _logging.getLogger("__test_collect_log__").info("HELLO_FROM_TEST")
            for handler in _logging.getLogger().handlers:
                handler.flush()

            log_file = os.path.join(tmp, "logs", f"onedragon_helper-{today()}.log")
            self.assertTrue(os.path.exists(log_file))
            with open(log_file, encoding="utf-8") as f:
                self.assertIn("HELLO_FROM_TEST", f.read())

            targets = [
                getattr(h, "baseFilename", "") for h in _logging.getLogger().handlers
            ]
            self.assertIn(log_file, targets)
            self.assertFalse(any("collect_log.log" in t for t in targets))

    def test_setup_logging_is_idempotent(self):
        """重复调用复用框架 setup_logging 不会重复添加当日 gui 文件 handler。"""
        self.addCleanup(_logging.getLogger().setLevel, _logging.getLogger().level)
        with temp_framework_root():
            before = {id(h) for h in _logging.getLogger().handlers}
            collect_log.setup_logging()
            collect_log.setup_logging()
            # 幂等：仅新增 1 个指向当日 gui 文件的 handler；不依赖全局计数，
            # 避免被其它测试残留的 handler 干扰。
            added_count = sum(
                1
                for handler in _logging.getLogger().handlers
                if id(handler) not in before
                and f"onedragon_helper-{today()}.log"
                in getattr(handler, "baseFilename", "")
            )
            self.assertEqual(added_count, 1)


class TestParseLogsRerunList(unittest.TestCase):
    """测试 parse_logs 返回的重跑列表（含 NO_LOG）与 do_log 开关。"""

    def _make_config(self, tmp: str, scripts: list[dict]) -> None:
        cfg_dir = os.path.join(tmp, "config")
        os.makedirs(cfg_dir, exist_ok=True)
        save_data(
            os.path.join(cfg_dir, "config.yml"),
            {"script_list": scripts},
            file_format="yaml",
        )

    def _fake_exe(self, tmp: str, name: str = "fake.exe") -> str:
        # 游戏父目录不放 logs，使 parse 判定为 NO_LOG（未正常启动）。
        # name 默认 fake.exe；传入 "March7th Assistant.exe" 可构造崩铁（脚本标识 March7th-Launcher）。
        game_dir = os.path.join(tmp, os.path.splitext(name)[0])
        os.makedirs(game_dir, exist_ok=True)
        script_path = os.path.join(game_dir, name)
        with open(script_path, "w", encoding="utf-8") as f:
            f.write("")
        return script_path

    def _run_parse(self, tmp: str, do_log: bool = True) -> list[str]:
        # parse_logs 读 config 用的是 collect_log.get_root_dir()，并非
        # src.utils.utils_logger.get_root_dir，故此处 patch 前者才能让临时 config 生效。
        orig = collect_log.get_root_dir
        collect_log.get_root_dir = lambda: tmp  # type: ignore[assignment]
        # 诊断视图覆盖全部脚本：显式传 config 全部脚本集合（parse_logs 的 None/空=跳过）。
        config_data = load_data(
            os.path.join(tmp, "config", "config.yml"), file_format="yaml", cached=True
        )
        candidate = {get_script_name(s) for s in config_data.get("script_list", [])}
        before = {id(h) for h in _logging.getLogger().handlers}
        try:
            return collect_log.parse_logs(
                do_log=do_log, candidate_script_names=candidate
            )
        finally:
            after = {id(h) for h in _logging.getLogger().handlers}
            for h in list(_logging.getLogger().handlers):
                if id(h) in (after - before):
                    _logging.getLogger().removeHandler(h)
                    h.close()
            collect_log.get_root_dir = orig

    def test_parse_logs_includes_no_log_in_rerun_list(self):
        """无日志（NO_LOG）的游戏应被纳入重跑列表（可能未正常启动）。"""
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        script_path = self._fake_exe(tmp, "March7th Launcher.exe")
        self._make_config(
            tmp, [{"display_name": "崩坏：星穹铁道", "script_path": script_path}]
        )
        # 脚本唯一标识为进程名 March7th-Launcher（非 display_name）。
        result = self._run_parse(tmp)
        # 无日志 → 未正常退出 → 纳入重跑；但无报错 → 不纳入通知。
        self.assertEqual(result["rerun"], ["March7th-Launcher"])
        self.assertEqual(result["notify"], [])

    def test_parse_logs_do_log_false_suppresses_print(self):
        """do_log=False 时不应调用 logger.info，但仍返回重跑列表。"""
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        script_path = self._fake_exe(tmp, "March7th Launcher.exe")
        self._make_config(
            tmp, [{"display_name": "崩坏：星穹铁道", "script_path": script_path}]
        )
        with mock.patch.object(collect_log.logger, "info") as info:
            result = self._run_parse(tmp, do_log=False)
        info.assert_not_called()
        self.assertEqual(result["rerun"], ["March7th-Launcher"])

    def test_parse_logs_rerun_by_daily_notify_by_errors(self):
        """重跑依据=日常没做完；通知依据=有报错（两者独立、可分离）。

        - ok-ww：日常做完、但有报错 → 仅 notify（不 rerun）。
        - BetterGI：日常没做完、无报错 → 仅 rerun（不 notify）。
        """
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        cfg_dir = os.path.join(tmp, "config")
        os.makedirs(cfg_dir, exist_ok=True)
        save_data(
            os.path.join(cfg_dir, "config.yml"),
            {
                "script_list": [
                    {
                        "display_name": "A",
                        "script_path": os.path.join(tmp, "ok-ww", "ok-ww.exe"),
                    },
                    {
                        "display_name": "B",
                        "script_path": os.path.join(tmp, "BetterGI", "BetterGI.exe"),
                    },
                ]
            },
            file_format="yaml",
        )

        def fake_parse(script_name, script_path=""):
            # 返回 parse_log 的真实契约：完整归一化结构（六键）。
            if script_name == "ok-ww":
                # 日常做完：仅剩「有报错」这一条，故只进 notify。
                return {
                    "status": "Failed",
                    "log_path": "x",
                    "log_content": "",
                    "errors": ["ERR x"],
                    "stamina": None,
                    "daily_done": True,
                }
            if script_name == "BetterGI":
                # 日常没做完：进 rerun；无报错故不进 notify。
                return {
                    "status": "Failed",
                    "log_path": "y",
                    "log_content": "",
                    "errors": [],
                    "stamina": None,
                    "daily_done": False,
                }
            return {
                "status": "NoLog",
                "log_path": None,
                "log_content": "",
                "errors": [],
                "stamina": None,
                "daily_done": False,
            }

        orig = collect_log.get_root_dir
        collect_log.get_root_dir = lambda: tmp  # type: ignore[assignment]
        before = {id(h) for h in _logging.getLogger().handlers}
        try:
            config_data = load_data(
                os.path.join(tmp, "config", "config.yml"),
                file_format="yaml",
                cached=True,
            )
            candidate = {get_script_name(s) for s in config_data.get("script_list", [])}
            with mock.patch.object(collect_log, "parse_log", side_effect=fake_parse):
                result = collect_log.parse_logs(
                    do_log=False, candidate_script_names=candidate
                )
        finally:
            after = {id(h) for h in _logging.getLogger().handlers}
            for h in list(_logging.getLogger().handlers):
                if id(h) in (after - before):
                    _logging.getLogger().removeHandler(h)
                    h.close()
            collect_log.get_root_dir = orig

        self.assertEqual(result["rerun"], ["BetterGI"])
        self.assertEqual(result["notify"], ["ok-ww"])
        # parse_logs 还应返回汇总表格文本（供 notify_mail 整表通知）。
        self.assertIn("report", result)
        self.assertIsInstance(result["report"], str)
        self.assertIn("脚本运行状况汇总报告", result["report"])

    def test_parse_logs_warn_when_success_with_errors(self):
        """正常完成（SUCCESS）但含报错 → 表格显示「警告」WARN，
        仅通知不重跑（rerun 看 daily_done，notify 看 errors，均不受 WARN 影响）。
        """
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        cfg_dir = os.path.join(tmp, "config")
        os.makedirs(cfg_dir, exist_ok=True)
        save_data(
            os.path.join(cfg_dir, "config.yml"),
            {
                "script_list": [
                    {
                        "display_name": "A",
                        "script_path": os.path.join(tmp, "BetterGI", "BetterGI.exe"),
                    },
                ]
            },
            file_format="yaml",
        )

        def fake_parse(script_name, script_path=""):
            # 正常退出、日常做完、但有报错：应归为 WARN，不进 rerun、进 notify。
            # 返回 parse_log 真实契约：完整归一化结构（六键）。
            return {
                "status": "Success",
                "log_path": "x",
                "log_content": "",
                "errors": ["ERR x"],
                "stamina": None,
                "daily_done": True,
            }

        orig = collect_log.get_root_dir
        collect_log.get_root_dir = lambda: tmp  # type: ignore[assignment]
        before = {id(h) for h in _logging.getLogger().handlers}
        try:
            config_data = load_data(
                os.path.join(tmp, "config", "config.yml"),
                file_format="yaml",
                cached=True,
            )
            candidate = {get_script_name(s) for s in config_data.get("script_list", [])}
            with mock.patch.object(collect_log, "parse_log", side_effect=fake_parse):
                result = collect_log.parse_logs(
                    do_log=False, candidate_script_names=candidate
                )
        finally:
            after = {id(h) for h in _logging.getLogger().handlers}
            for h in list(_logging.getLogger().handlers):
                if id(h) in (after - before):
                    _logging.getLogger().removeHandler(h)
                    h.close()
            collect_log.get_root_dir = orig

        # WARN 不影响决策：日常做完 → 不重跑；有报错 → 通知。
        self.assertEqual(result["rerun"], [])
        self.assertEqual(result["notify"], ["BetterGI"])
        # 表格状态列呈现「警告」以抓潜在问题，而非「成功」。
        self.assertIn("警告", result["report"])

    def test_parse_daily_returns_bool_driven_by_marker(self):
        """parse_daily 仅由 daily_success_marker 决定：命中标记=True，否则=False，绝不返回 None。"""
        for parser_cls in collect_log._PARSERS:
            p = parser_cls()
            # 中性内容（无任一成功标记）→ 一律 False（无标记即失败）。
            self.assertFalse(p.parse_daily("启动但啥也没发生，没有任何每日标记"))
            # 返回类型恒为 bool，绝不 None。
            self.assertIsInstance(p.parse_daily(""), bool)
            # 各成功标记命中应返 True。ok-ef 判定限定在「成功任务」栏内，需构造该栏。
            for marker in p.daily_success_marker:
                content = (
                    f"成功任务:\n  {marker}\n"
                    if parser_cls is OkEfLogParser
                    else marker
                )
                if parser_cls is MaaLogParser:
                    content = (
                        "[2026-11-02 13:04:34.642][INF][TaskQueueViewModel] "
                        f"<2> {marker}\n"
                    )
                self.assertTrue(p.parse_daily(content))

    def test_parse_daily_no_marker_returns_true(self):
        """未配 daily_success_marker 的脚本无法判定，返回 True。

        若返回 False，重跑判据（日常没做完即重跑）会让它每次都进重跑名单。
        """
        p = OkWwLogParser()
        p.daily_success_marker = []
        self.assertTrue(p.parse_daily("没有任何标记的内容"))

    def test_parse_daily_done_driven_by_marker(self):
        """daily_done 直接由 parse_daily 决定：命中每日成功标记=True，否则（含脚本成功但无标记）=False。"""
        p = OkWwLogParser()
        # 脚本整体成功但无每日完成标记 → 未做完每日（无标记即失败）。
        with tempfile.NamedTemporaryFile(
            "w", suffix=".log", delete=False, encoding="utf-8"
        ) as tf:
            tf.write("Successfully Executed Task, Exiting Game and App!")
            path = tf.name
        try:
            p.get_log_path = lambda sp="": Path(path)  # type: ignore[method-assign]
            res = p.parse("")
            # 成败判据已改为只看每日：脚本整体成功但每日没做完 → FAILED。
            self.assertEqual(res["status"], ScriptLogStatus.FAILED)
            self.assertFalse(res["daily_done"])
        finally:
            os.unlink(path)
        # 旧版坐标领奖标记保持兼容。
        with tempfile.NamedTemporaryFile(
            "w", suffix=".log", delete=False, encoding="utf-8"
        ) as tf:
            tf.write("DailyTask:claim daily reward via  coordinate")
            path = tf.name
        try:
            p.get_log_path = lambda sp="": Path(path)  # type: ignore[method-assign]
            res = p.parse("")
            self.assertTrue(res["daily_done"])
        finally:
            os.unlink(path)
        # 命中「current daily progress 180」（每日进度满分）兜底标记 → 当日做完。
        with tempfile.NamedTemporaryFile(
            "w", suffix=".log", delete=False, encoding="utf-8"
        ) as tf:
            tf.write("DailyTask:info_set current daily progress 180")
            path = tf.name
        try:
            p.get_log_path = lambda sp="": Path(path)  # type: ignore[method-assign]
            res = p.parse("")
            self.assertTrue(res["daily_done"])
        finally:
            os.unlink(path)

    def test_ok_ww_chinese_daily_markers(self):
        parser = OkWwLogParser()
        self.assertTrue(
            parser.parse_daily("INFO TaskExecutor DailyTask:每日任务已完成")
        )
        self.assertFalse(
            parser.parse_daily("INFO TaskExecutor DailyTask:通过坐标领取每日奖励")
        )
        self.assertFalse(parser.parse_daily("INFO TaskExecutor DailyTask:每日任务开始"))

    def test_parse_logs_report_never_shows_unknown_daily(self):
        """聚合方仅消费定稿后的 daily_done，不得自行产出「未知」。"""
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        cfg_dir = os.path.join(tmp, "config")
        os.makedirs(cfg_dir, exist_ok=True)
        save_data(
            os.path.join(cfg_dir, "config.yml"),
            {
                "script_list": [
                    {
                        "display_name": "A",
                        "script_path": os.path.join(tmp, "BetterGI", "BetterGI.exe"),
                    },
                ]
            },
            file_format="yaml",
        )

        def fake_parse(script_name, script_path=""):
            # 已定稿的 daily_done（True）；聚合方只消费，不应再出现「未知」。
            # 返回 parse_log 真实契约：完整归一化结构（六键）。
            return {
                "status": "Success",
                "log_path": "x",
                "log_content": "",
                "errors": [],
                "daily_done": True,
                "stamina": None,
            }

        orig = collect_log.get_root_dir
        collect_log.get_root_dir = lambda: tmp  # type: ignore[assignment]
        before = {id(h) for h in _logging.getLogger().handlers}
        try:
            config_data = load_data(
                os.path.join(tmp, "config", "config.yml"),
                file_format="yaml",
                cached=True,
            )
            candidate = {get_script_name(s) for s in config_data.get("script_list", [])}
            with mock.patch.object(collect_log, "parse_log", side_effect=fake_parse):
                result = collect_log.parse_logs(
                    do_log=False, candidate_script_names=candidate
                )
        finally:
            after = {id(h) for h in _logging.getLogger().handlers}
            for h in list(_logging.getLogger().handlers):
                if id(h) in (after - before):
                    _logging.getLogger().removeHandler(h)
                    h.close()
            collect_log.get_root_dir = orig

        self.assertNotIn("未知", result["report"])


class TestActionListsAndReport(unittest.TestCase):
    """直接锁定 parse_logs 拆出的两个职责函数：汇总表格 / 需处理脚本列表。"""

    @staticmethod
    def _entry(script_name, display_name, result):
        return {
            "script_name": script_name,
            "display_name": display_name,
            "result": result,
        }

    def test_prepare_action_lists_splits_rerun_and_notify(self):
        # 日常与报错两轴独立：ok-ww 做完了但有错→仅 notify；
        # BetterGI 没做完且无错→仅 rerun。
        entries = [
            self._entry(
                "ok-ww",
                "A",
                {
                    "status": "Failed",
                    "errors": ["e"],
                    "daily_done": True,
                },
            ),
            self._entry(
                "BetterGI",
                "B",
                {
                    "status": "Failed",
                    "errors": [],
                    "daily_done": False,
                },
            ),
        ]
        rerun, notify = collect_log._prepare_action_lists(entries)
        self.assertEqual(rerun, ["BetterGI"])
        self.assertEqual(notify, ["ok-ww"])

    def test_prepare_action_lists_reruns_when_daily_not_done(self):
        # 重跑只看日常是否做完：脚本可能跑完流程正常收尾、却一项日常都没做成
        # （ok-ef「部分失败」仍会写退出标记），看进程收尾会漏掉这类。
        entries = [
            self._entry(
                "ok-ef",
                "A",
                {
                    "status": "Failed",
                    "errors": [],
                    "daily_done": False,
                },
            ),
        ]
        rerun, notify = collect_log._prepare_action_lists(entries)
        self.assertEqual(rerun, ["ok-ef"])
        self.assertEqual(notify, [])

    def test_prepare_action_lists_no_rerun_when_daily_done(self):
        entries = [
            self._entry(
                "ok-ww",
                "A",
                {
                    "status": "Success",
                    "errors": [],
                    "daily_done": True,
                },
            ),
        ]
        rerun, _ = collect_log._prepare_action_lists(entries)
        self.assertEqual(rerun, [])

    def test_build_summary_report_renders_rows_without_unknown(self):
        entries = [
            self._entry(
                "BetterGI",
                "原神",
                {
                    "status": "Success",
                    "errors": [],
                    "daily_done": True,
                    "stamina": "120",
                },
            ),
        ]
        report = collect_log._build_summary_report(entries, do_log=False)
        self.assertIn("原神", report)
        self.assertIn("脚本运行状况汇总报告", report)
        self.assertNotIn("未知", report)

    def test_summary_counts_splits_by_status(self):
        """统计数字按状态归类：NO_LOG 归入无日志，与文本统计行同源。"""
        entries = [
            self._entry("ok-ww", "A", {"status": "Success"}),
            self._entry("ok-ef", "B", {"status": "Failed"}),
            self._entry("BetterGI", "C", {"status": "NoLog"}),
        ]
        self.assertEqual(
            collect_log.summary_counts(entries),
            {"total": 3, "success": 1, "failed": 1, "no_log": 1},
        )

    def test_summary_counts_line_uses_counts(self):
        """文本统计行由 summary_counts 拼出（数字与邮件徽章同一数据源）。"""
        entries = [self._entry("ok-ww", "A", {"status": "Success"})]
        self.assertEqual(
            collect_log.summary_counts_line(entries),
            "总计: 1 个脚本 | 成功: 1 | 失败: 0 | 无日志: 0",
        )

    def test_build_summary_report_counts_without_stale_action_lines(self):
        """统计行按状态计数；不再列「将重跑 / 将通知」（邮件在重跑之后发，且与表格冗余）。"""
        entries = [
            self._entry(
                "ok-ww",
                "A",
                {
                    "status": "Failed",
                    "errors": [],
                    "daily_done": False,
                    "stamina": None,
                },
            ),
            self._entry(
                "ok-nte",
                "B",
                {
                    "status": "Success",
                    "errors": [],
                    "daily_done": True,
                    "stamina": None,
                },
            ),
            self._entry(
                "BetterGI",
                "C",
                {
                    "status": "NoLog",
                    "errors": [],
                    "daily_done": False,
                    "stamina": None,
                },
            ),
        ]
        report = collect_log._build_summary_report(entries, do_log=False)
        self.assertIn("总计: 3 个脚本 | 成功: 1 | 失败: 1 | 无日志: 1", report)
        self.assertNotIn("将重跑", report)
        self.assertNotIn("将通知", report)

    def test_build_summary_report_prints_error_lines_then_log_tails(self):
        """各脚本报错信息先打印，全部结束后才打印各脚本日志尾部；两段均不进 report 文本。"""
        entries = [
            self._entry(
                "ok-ww",
                "A",
                {
                    "status": "Failed",
                    "log_path": "D:/log/A.log",
                    "errors": ["ERROR: x", "ERROR: y"],
                    "log_content": "a-line1\na-line2\na-line3",
                    "daily_done": False,
                    "stamina": None,
                },
            ),
            self._entry(
                "BetterGI",
                "B",
                {
                    "status": "Success",
                    "log_path": "D:/log/B.log",
                    "errors": ["WARNING: 未领取"],
                    "log_content": "tail-only-B",
                    "daily_done": True,
                    "stamina": "120",
                },
            ),
            self._entry(
                "ok-nte",
                "C",
                {
                    "status": "Success",
                    "errors": [],
                    "log_path": "D:/log/C.log",
                    "daily_done": True,
                    "stamina": None,
                },
            ),
        ]
        with mock.patch.object(collect_log, "log_info") as mock_log:
            report = collect_log._build_summary_report(entries, do_log=True)
        # 两段均不进入 report 文本（邮件已由 notify_mail 单独发逐脚本详情）。
        self.assertNotIn("ERROR: x", report)
        self.assertNotIn("tail-only-B", report)
        printed = "\n".join(str(c.args[0]) for c in mock_log.call_args_list)
        # 报错信息与日志尾部两段都在控制台。
        self.assertIn("各脚本报错明细", printed)
        self.assertIn("各脚本日志尾部", printed)
        self.assertIn("ERROR: x", printed)
        self.assertIn("ERROR: y", printed)
        self.assertIn("WARNING: 未领取", printed)
        # 报错信息（含 WARN）打印；但日志尾部仅 FAILED 才打，故 B(Success+报错) 无尾部。
        self.assertNotIn("tail-only-B", printed)
        # A(Failed) 的日志尾部应打印。
        self.assertIn("a-line1", printed)
        # 顺序：报错明细整体在日志尾部之前。
        self.assertLess(
            printed.index("各脚本报错明细"),
            printed.index("各脚本日志尾部"),
        )
        # 无报错脚本（C）不出现于这两段。
        self.assertNotIn("] C [", printed)


class TestFourFieldExtraction(unittest.TestCase):
    """验证各 Parser 的补充信息提取（体力 / 每日 / 报错）。"""

    def test_oww_stamina_daily_errors(self):
        p = OkWwLogParser()
        content = (
            "info_set current_stamina 240\n"
            "info_set back_up_stamina 79\n"
            "DailyTask:info_set current daily progress 180\n"
            "TaskExecutor:Successfully Executed Task, Exiting Game and App!\n"
            "ERROR CombatCheck:target_enemy failed, try recheck\n"  # 噪声：战斗复检
            "ERROR TaskExecutor Cantarella:clicked liberation but no effect\n"
            "ERROR TaskExecutor:Daily Task exception stopped Traceback\n"  # 真实报错
        )
        self.assertEqual(p.parse_stamina(content), "240")
        # 兼容 current_stamina 后跟冒号写法（部分 ok-ww 版本输出）。
        self.assertEqual(
            OkWwLogParser().parse_stamina("info_set current_stamina: 240"), "240"
        )
        self.assertTrue(p.parse_daily(content))
        # 战斗复检和技能释放噪声应被过滤，仅保留真实报错。
        self.assertEqual(
            p.collect_error_lines(content),
            ["ERROR TaskExecutor:Daily Task exception stopped Traceback"],
        )

    def test_oww_daily_none_and_false(self):
        p = OkWwLogParser()
        self.assertFalse(p.parse_daily("没有任何每日标记"))
        self.assertFalse(p.parse_daily("ERROR Daily Task exception stopped"))

    def test_oww_stamina_takes_last_occurrence(self):
        p = OkWwLogParser()
        # TacetTask 反复记 info_set current_stamina，运行结束前以「current stamina: N」
        # 记真实剩余（格式不同：无 info_set 前缀、空格而非下划线）。末次匹配应为结束剩余 0，
        # 而非中途的 120/240。
        content = (
            "info_set current_stamina 240\n"
            "info_set current_stamina 120\n"
            "current stamina: 0 not enough to continue\n"
        )
        self.assertEqual(p.parse_stamina(content), "0")

    def test_onte_stamina_daily_errors(self):
        p = OkNteLogParser()
        content = (
            "AnomalyHunter:info_set 当前体力 355\n"
            "DailyRoutineTask:开始执行日常任务\n"
            "DailyRoutineTask:任务完成: 日常领取\n"
            "DailyRoutineTask:info_set failed []\n"
            "DailyRoutineTask:结束执行日常任务\n"
            "TaskExecutor:Successfully Executed Task, Exiting Game and App!\n"
            "ERROR CombatCheck:target_enemy failed, try recheck\n"  # 噪声
            "ERROR DailyRoutineTask:任务运行失败: 喷泉签到 Traceback\n"  # 真实
        )
        self.assertEqual(p.parse_stamina(content), "355")
        self.assertTrue(p.parse_daily(content))
        self.assertEqual(
            p.collect_error_lines(content),
            ["ERROR DailyRoutineTask:任务运行失败: 喷泉签到 Traceback"],
        )

    def test_onte_daily_claim_done_with_furniture_failure(self):
        """日常领奖完成后家具失败，仍不重跑每日，但保留报错通知。"""
        error = (
            "2026-10-26 11:04:41,381 ERROR TaskExecutor "
            "FurnitureTask:异象家具奖励未能全部领取成功"
        )
        content = (
            "2026-10-26 11:00:23,448 INFO TaskExecutor "
            "DailyRoutineTask:任务完成: 日常领取\n"
            f"{error}\n"
            "DailyRoutineTask:info_set success ['日常领取', '喷泉签到']\n"
            "DailyRoutineTask:info_set failed ['异象家具']\n"
            "TaskExecutor:Successfully Executed Task, Exiting Game and App!\n"
        )
        result = _parse_content(OkNteLogParser(), content)
        self.assertTrue(result["daily_done"])
        self.assertEqual(result["status"], ScriptLogStatus.SUCCESS)
        self.assertEqual(result["errors"], [error])
        self.assertEqual(collect_log.display_status(result), ScriptLogStatus.WARN)
        self.assertEqual(
            collect_log._prepare_action_lists(
                [{"script_name": "ok-nte", "result": result}]
            ),
            ([], ["ok-nte"]),
        )

    def test_onte_daily_requires_completed_claim(self):
        for detail in (
            "DailyRoutineTask:任务失败: 日常领取\n"
            "DailyRoutineTask:info_set failed ['日常领取']\n",
            "DailyRoutineTask:info_set failed []\n"
            "DailyRoutineTask:info_set skipped ['日常领取']\n",
            "DailyRoutineTask:开始任务: 日常领取\nDailyClaimTask:正在领取活跃度奖励\n",
            "DailyRoutineTask:info_set failed ['喷泉签到']\n",
            "完全没有日常相关标记\n",
        ):
            with self.subTest(detail=detail):
                result = _parse_content(
                    OkNteLogParser(),
                    detail + "TaskExecutor:Successfully Executed Task\n",
                )
                self.assertFalse(result["daily_done"])
                self.assertEqual(result["status"], ScriptLogStatus.FAILED)

    def test_oef_report_fields(self):
        p = OkEfLogParser()
        # 成功任务栏含 ⭐日常奖励 → 日常做完（终末地判定依据）。
        content_done = (
            "日常任务执行情况汇总 - 2026-08-18 05:26:41\n"
            "执行状态: 完成\n"
            "成功任务:\n"
            "  ⭐送礼, ⭐日常奖励, ⭐刷体力\n"
            "失败任务:\n"
            "  - ⭐刷体力 : 二次寻路失败：没有找到按钮\n"
        )
        self.assertIsNone(p.parse_stamina(content_done))  # 终末地日志无体力数字
        self.assertTrue(p.parse_daily(content_done))
        # 报错取「- 」缩进明细行（含刷体力失败原因）。
        self.assertEqual(
            p.collect_error_lines(content_done),
            ["- ⭐刷体力 : 二次寻路失败：没有找到按钮"],
        )

        # 部分失败但成功任务栏含 ⭐日常奖励 → 日常仍算做完（非日常类小任务失败不应误判）。
        content_partial = (
            "执行状态: 部分失败\n"
            "成功任务:\n"
            "  ⭐送礼, ⭐日常奖励, ⭐刷体力\n"
            "失败任务:\n"
            "  - ⭐买信用商店 : 购买失败: 信用不足\n"
        )
        self.assertTrue(p.parse_daily(content_partial))

        # 日常奖励本身失败（成功任务栏不含 ⭐日常奖励，仅出现在失败任务栏）→ 日常没做完。
        content_daily_failed = (
            "执行状态: 部分失败\n"
            "成功任务:\n"
            "  ⭐送礼, ⭐刷体力\n"
            "失败任务:\n"
            "  - ⭐日常奖励 : 未找到通行证奖励入口，任务失败\n"
        )
        self.assertFalse(p.parse_daily(content_daily_failed))

        # 无成功任务栏（异常结束）→ 无法判定为做完。
        content_abnormal = "执行状态: 异常结束\n当前正在执行的任务:\n  ⭐送礼\n"
        self.assertFalse(p.parse_daily(content_abnormal))

    def test_m7a_stamina_daily_and_error_truncation(self):
        p = M7ALogParser()
        content = (
            "开拓力 249/300\n"  # March7th 真实日志的空格分隔写法
            "每日实训已完成\n"
            "2026-08-02 05:24:00,000 | ERROR | 当前界面：未知\n"
            "游戏终止：StarRail\n"
            "2026-08-02 05:31:23,466 | ERROR | 发生错误 [WinError 233]\n"  # 终止后良性
        )
        self.assertEqual(p.parse_stamina(content), "249")
        # 兼容冒号分隔写法（全角/半角）；主用例已用真实空格格式。
        self.assertEqual(M7ALogParser().parse_stamina("开拓力：249/300"), "249")
        self.assertEqual(M7ALogParser().parse_stamina("开拓力: 249/300"), "249")
        self.assertTrue(p.parse_daily(content))
        # 「游戏终止」之后的收尾报错（WinError 233）属良性，应被截断过滤。
        self.assertEqual(
            p.collect_error_lines(content),
            ["2026-08-02 05:24:00,000 | ERROR | 当前界面：未知"],
        )

    def test_m7a_stamina_prefers_explicit_remaining_in_summary(self):
        # 运行结束「停止运行」统一总结块：开局开拓力 + 结尾开拓力: X/300 + 显式开拓力剩余X/300。
        # 正则 (?:剩余|[：:\s]+)? 同时匹配两类，findall 末次命中显式剩余行，取值即真实剩余。
        p = M7ALogParser()
        summary = (
            "开拓力: 233/300\n"  # 开局
            "开拓力: 34/300\n"  # 结尾同格式
            "开拓力剩余34/300\n"  # 显式剩余标记（仅结尾出现，无分隔符）
        )
        self.assertEqual(p.parse_stamina(summary), "34")
        # 防御：若未来版本去掉结尾「开拓力: X/300」、仅留「开拓力剩余X/300」，仍应取到剩余。
        self.assertEqual(M7ALogParser().parse_stamina("开拓力剩余34/300"), "34")
        # 全角冒号分隔同样兼容。
        self.assertEqual(M7ALogParser().parse_stamina("开拓力：249/300"), "249")

    def test_m7a_no_game_terminate_yields_all_errors(self):
        p = M7ALogParser()
        content = "ERROR 当前界面：未知\nERROR 获取当前界面超时\n"
        self.assertEqual(len(p.collect_error_lines(content)), 2)

    def test_zzz_stamina_daily_errors(self):
        # 仅「等待大世界画面 未到达大世界」属重试瞬时噪声应排除；其余单步失败
        # （如「代理人方案培养 找不到」）仍应计入报错，交由状态判定真相。
        p = ZZZLogParser()
        content = (
            "[charge_plan_app.py 141] [INFO]: 剩余电量 119 储蓄电量 888 以太电池 44\n"
            "指令[ 一条龙 ] 执行成功 返回状态 全部结束\n"
            "[operation.py 678] [INFO]: 日常奖励领取成功\n"
            "[operation.py 677] [ERROR]: 指令[ 等待大世界画面 ] 执行失败 返回状态 未到达大世界\n"
            "[operation.py 677] [ERROR]: 指令[ 快捷手册 选择副本类型 代理人方案培养 ] 执行失败 返回状态 找不到 代理人方案培养\n"
        )
        self.assertEqual(p.parse_stamina(content), "119")
        self.assertTrue(p.parse_daily(content))
        errs = p.collect_error_lines(content)
        # 仅屏蔽「等待大世界画面」那行；「代理人方案培养」仍被收集。
        self.assertEqual(len(errs), 1)
        self.assertIn("代理人方案培养", errs[0])
        self.assertNotIn("等待大世界画面", errs[0])

    def test_zzz_collects_non_transient_errors(self):
        # 非「等待大世界画面」噪声的 [ERROR] 仍应被收集，不误伤真实错误。
        p = ZZZLogParser()
        content = (
            "指令[ 一条龙 ] 执行成功 返回状态 全部结束\n"
            "[ERROR]: OCR 模型加载失败，识别功能不可用\n"
        )
        errs = p.collect_error_lines(content)
        self.assertEqual(len(errs), 1)
        self.assertIn("OCR 模型加载失败", errs[0])

    def test_zzz_daily_false_on_exec_failure(self):
        p = ZZZLogParser()
        self.assertFalse(p.parse_daily("指令[ 一条龙 ] 执行失败 返回状态 xxx"))
        self.assertFalse(p.parse_daily("启动但啥也没发生"))

    def test_zzz_daily_true_only_on_reward_claimed(self):
        # ZZZ「领取每日」标志为「日常奖励领取成功」，与整轮「一条龙 执行成功」区分：
        # 仅一条龙成功、无领取标记不算当日做完（成败判据即每日），
        # 避免把未实际领取当成已完成。
        p = ZZZLogParser()
        self.assertTrue(
            p.parse_daily(
                "指令[ 执行应用组 one_dragon ] 执行成功\n[INFO]: 日常奖励领取成功"
            )
        )
        self.assertFalse(p.parse_daily("指令[ 一条龙 ] 执行成功 返回状态 全部结束"))

    def test_bgi_stamina_daily_errors(self):
        p = BGILogParser()
        content = (
            "原粹树脂：22，浓缩树脂：0\n"
            '检查每日奖励结果："今日奖励已领取"\n'
            "一条龙和配置组任务结束\n"
            "[ERR] 任务执行失败\n"
            "异常: 未知错误\n"
            '自动秘境：点击 "地脉异常"\n'  # 游戏内正常术语，不应算报错
        )
        self.assertEqual(p.parse_stamina(content), "22")
        self.assertTrue(p.parse_daily(content))
        errs = p.collect_error_lines(content)
        self.assertEqual(len(errs), 2)
        self.assertIn("[ERR] 任务执行失败", errs)
        self.assertIn("异常: 未知错误", errs)
        # 「地脉异常」不带冒号，不应计入报错。
        self.assertFalse(any("地脉异常" in e for e in errs))

    def test_bgi_daily_false_when_unclaimed(self):
        p = BGILogParser()
        self.assertFalse(p.parse_daily('检查每日奖励结果："未领取"，请手动检查！'))

    def test_parse_returns_all_four_fields(self):
        """parse() 应在保留旧键（status/log_path/log_content）的同时并入三类信息。"""
        p = OkWwLogParser()
        with tempfile.NamedTemporaryFile(
            "w", suffix=".log", delete=False, encoding="utf-8"
        ) as tf:
            tf.write(
                "info_set current_stamina 100\n"
                "DailyTask:info_set current daily progress 180\n"
                "Successfully Executed Task, Exiting Game and App!"
            )
            path = tf.name
        try:
            p.get_log_path = lambda sp="": Path(path)  # type: ignore[method-assign]
            result = p.parse("")
            self.assertEqual(result["status"], ScriptLogStatus.SUCCESS)
            self.assertEqual(result["stamina"], "100")
            self.assertTrue(result["daily_done"])
            self.assertEqual(result["errors"], [])
            for key in (
                "status",
                "log_path",
                "log_content",
                "stamina",
                "daily_done",
                "errors",
            ):
                self.assertIn(key, result)
        finally:
            os.unlink(path)

    def test_parse_no_log_has_no_extra_fields(self):
        """无日志时 parse() 仅含 status/log_path，不抛四类字段（调用方用 .get 兜底）。"""
        p = OkWwLogParser()
        p.get_log_path = lambda sp="": None  # type: ignore[method-assign]
        result = p.parse("")
        self.assertEqual(result["status"], ScriptLogStatus.NO_LOG)
        self.assertNotIn("stamina", result)

    def test_parse_log_no_log_resolves_daily_done_false(self):
        """无日志路径在 parse_log 层定稿 daily_done 为确定 bool（False），不向显示层漏 None。"""
        # ok-ww 指向不存在的日志 → NO_LOG，聚合方应拿到 daily_done=False 而非 None，
        # 否则「日常没做完即重跑」的判据会把 None 当成待重跑而误判。
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        cfg_dir = os.path.join(tmp, "config")
        os.makedirs(cfg_dir, exist_ok=True)
        save_data(
            os.path.join(cfg_dir, "config.yml"),
            {
                "script_list": [
                    {
                        "display_name": "A",
                        "script_path": os.path.join(tmp, "ok-ww", "ok-ww.exe"),
                    }
                ]
            },
            file_format="yaml",
        )
        orig = collect_log.get_root_dir
        collect_log.get_root_dir = lambda: tmp  # type: ignore[assignment]
        before = {id(h) for h in _logging.getLogger().handlers}
        try:
            res = parse_log("ok-ww", os.path.join(tmp, "ok-ww", "ok-ww.exe"))
        finally:
            after = {id(h) for h in _logging.getLogger().handlers}
            for h in list(_logging.getLogger().handlers):
                if id(h) in (after - before):
                    _logging.getLogger().removeHandler(h)
                    h.close()
            collect_log.get_root_dir = orig
        self.assertEqual(res["status"], ScriptLogStatus.NO_LOG)
        self.assertFalse(res["daily_done"])
        self.assertIsInstance(res["daily_done"], bool)


class TestScriptNameIdentifier(unittest.TestCase):
    """验证各 Parser 以脚本唯一标识 script_name 定位（exe=进程名 / python=display_name）。

    这同时修复此前的 bug：崩铁 display_name 为「崩坏：星穹铁道」（全称，与展示用的
    「崩铁」无关）、script_path 指向 March7th Assistant.exe，其脚本标识仍为进程名
    March7th-Launcher，必须能命中 M7ALogParser——故按 display_name 查找必然落空。
    """

    def test_parse_log_dispatches_by_script_name(self):
        """parse_log 按 script_name 分派到对应 Parser（已合入原 _find_parser 的查找）。"""
        # 受支持标识分派命中对应 Parser，返回真实状态（非不支持哨兵）。
        for name in (
            "March7th-Launcher",
            "ok-ww",
            "BetterGI",
            "OneDragon-Launcher",
            "ok-ef",
            "ok-nte",
        ):
            res = parse_log(name)
            self.assertIn(
                res["status"],
                (
                    ScriptLogStatus.SUCCESS,
                    ScriptLogStatus.FAILED,
                    ScriptLogStatus.NO_LOG,
                    ScriptLogStatus.WARN,
                ),
                name,
            )

    def test_supported_set_from_script_name(self):
        supported = {cls.script_name for cls in collect_log._PARSERS if cls.script_name}
        self.assertIn("March7th-Launcher", supported)
        self.assertIn("ok-ww", supported)


class TestReportTableHelpers(unittest.TestCase):
    """验证汇总表格对齐辅助函数。"""

    def test_cell_width_counts_cjk_as_two(self):
        self.assertEqual(collect_log._cell_width("中"), 2)
        self.assertEqual(collect_log._cell_width("ab"), 2)
        self.assertEqual(collect_log._cell_width("a中"), 3)

    def test_pad_row_reaches_total_width(self):
        row = collect_log._pad_row(["原神", "成功", "22"], [14, 8, 10])
        self.assertEqual(collect_log._cell_width(row), 14 + 8 + 10)


class TestIsValidLog(unittest.TestCase):
    """_is_valid_log 是每日/体力/报错/额外解析共用的前置日期闸门，运行日从
    04:00 切分（定时运行在 04:10）：现在 >= 4 点只认「今天 04:00 之后」，现在
    < 4 点（凌晨）只认「昨天运行日」（昨天 04:00 之后）。两个分支都以 4 点为界，
    避免把更早的日志误判成当前运行日。"""

    def _make_log(self, mtime: float) -> Path:
        d = Path(self.enterContext(tempfile.TemporaryDirectory()))
        log = d / "log.txt"
        log.write_text("x", encoding="utf-8")
        os.utime(log, (mtime, mtime))
        return log

    def _dt(self, y, mo, d, h=9, mi=0):
        return _dt_real(y, mo, d, h, mi)

    def _patch_now(self, fake_now):
        real_dt = collect_log.datetime
        fake = mock.MagicMock(wraps=real_dt)
        fake.now = mock.Mock(return_value=fake_now)
        return mock.patch.object(collect_log, "datetime", fake)

    # ---- 现在 >= 4 点：只认「今天 04:00 之后」----
    def test_log_mtime_uses_four_am_day_boundary(self):
        for hour, modified, valid in (
            (9, "2026-08-24 04:10", True),
            (9, "2026-08-24 03:00", False),
            (9, "2026-08-23 13:12", False),
            (9, "2026-08-22 13:12", False),
            (2, "2026-08-23 13:12", True),
            (2, "2026-08-23 03:00", False),
            (2, "2026-08-24 00:05", True),
            (2, "2026-08-22 13:12", False),
        ):
            with (
                self.subTest(hour=hour, modified=modified),
                self._patch_now(self._dt(2026, 8, 24, hour)),
            ):
                log = self._make_log(_dt_real.fromisoformat(modified).timestamp())
                self.assertEqual(ZZZLogParser()._is_valid_log(log), valid)

    # ---- 现在 < 4 点（凌晨）：只认「昨天运行日」即昨天 04:00 之后 ----

    def test_applies_to_all_parsers(self):
        # 同一个日期闸门对所有脚本类型一致生效
        with self._patch_now(self._dt(2026, 8, 24, 9)):
            log = self._make_log(self._dt(2026, 8, 23, 13, 12).timestamp())
            for parser in (
                OkEfLogParser(),
                M7ALogParser(),
                OkWwLogParser(),
                BGILogParser(),
                ZZZLogParser(),
            ):
                self.assertFalse(parser._is_valid_log(log), parser.__class__.__name__)


class TestLogAnalysisConfigDriven(unittest.TestCase):
    """日志分析关键词应来自 config/log_analysis.yml，而非 hardcode 在 Parser 子类。

    回归护栏：确保重构后关键词确由配置注入，且配置与代码中的脚本标识保持一致。
    """

    def test_config_covers_all_parsers_and_allows_path_only_scripts(self):
        """所有解析器都有声明；没有解析器的条目只允许配置日志位置。"""
        cfg = collect_log._load_log_analysis_config()
        assert "parsers" in cfg
        parsers = cfg["parsers"]
        configured = set(parsers.keys())
        declared = {cls.script_name for cls in collect_log._PARSERS if cls.script_name}
        self.assertLessEqual(declared, configured)
        for name in configured:
            with self.subTest(name=name):
                self.assertIn("log_path", parsers[name])
                if name not in declared:
                    self.assertLessEqual(
                        set(parsers[name]),
                        {"log_path", "log_analysis_path", "failure_image_path"},
                    )

    def test_keywords_loaded_from_config(self):
        """Parser 实例的判定关键词应由配置注入，而非依赖类属性 hardcode。"""
        oww = OkWwLogParser()
        self.assertNotIn("log_pattern", collect_log._keywords_for("ok-ww"))
        self.assertEqual(oww.error_markers, ("ERROR",))
        self.assertEqual(
            oww.daily_success_marker,
            (
                "claim daily reward via  coordinate",
                "current daily progress 180",
                "每日任务已完成",
            ),
        )

        bgi = BGILogParser()
        self.assertEqual(bgi.error_markers, ("[ERR]", "异常:", "异常："))
        self.assertEqual(bgi.daily_success_marker, ("今日奖励已领取",))

    def test_ok_ef_has_no_error_markers(self):
        """终末地靠「- 」缩进明细收集报错，配置不含 error_markers → 应为空元组。"""
        oef = OkEfLogParser()
        self.assertEqual(oef.error_markers, ())
        self.assertEqual(oef.daily_success_marker, ("⭐日常奖励",))


if __name__ == "__main__":
    unittest.main()
