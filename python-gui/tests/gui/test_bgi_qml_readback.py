import os
import subprocess
import sys
import textwrap
import unittest


class TestBgiQmlReadback(unittest.TestCase):
    def test_switch_to_bgi_updates_qml_daily_items_without_metacall_error(self):
        code = textwrap.dedent(
            """
            from unittest.mock import patch
            from PySide6.QtCore import QUrl, qInstallMessageHandler
            from PySide6.QtQml import QQmlComponent, QQmlEngine, qmlRegisterSingletonInstance
            from PySide6.QtWidgets import QApplication
            from src.config.task.daily import Daily
            from gui.controllers.background import BackgroundController
            from gui.main_window import QmlBridge
            from src.service.app_service import AppService

            app = QApplication([])
            messages = []
            qInstallMessageHandler(lambda kind, context, message: messages.append(message))
            scripts = [
                {"display_name": "其他脚本", "script_path": "other.py"},
                {"display_name": "原神", "script_path": "BetterGI.exe"},
            ]
            native = {
                "DomainName": "铭记之谷",
                "TaskDefinitions": {"domain": "自动秘境"},
                "TaskEnabledList": {"domain": True},
            }
            with (
                patch("src.utils.utils_sub_config._load_config_yml",
                      return_value={"script_list": []}),
                patch.object(AppService, "load_config", return_value={"script_list": scripts}),
                patch.object(AppService, "get_daily_map", return_value={}),
                patch("src.service.daily_plan.load_schedule", return_value={}),
                patch.object(BackgroundController, "resolve_bg", return_value=None),
                patch.object(Daily, "_load_daily_config", return_value=native),
                # 幽境危战的开关在另一份文件：判为无真相，避免读进真实安装目录。
                patch.object(Daily, "_load_routine_config", return_value=None),
            ):
                bridge = QmlBridge()
                qmlRegisterSingletonInstance(QmlBridge, "OneDragonHelper", 1, 0, "Bridge", bridge)
                engine = QQmlEngine()
                component = QQmlComponent(engine)
                component.setData(b'''import QtQuick
            import OneDragonHelper 1.0
            Item { property var rows: Bridge.dailyItems }
            ''', QUrl())
                root = component.create()
                assert root is not None, component.errors()
                assert root.property("rows") == []
                bridge.selectGame(1)
                app.processEvents()
                rows = root.property("rows")
                assert len(rows) == 4, rows
                assert rows[0]["task_label"] == "铭记之谷", rows
                assert rows[3]["name"] == "幽境危战", rows
                assert [row["can_disable"] for row in rows] == [True, False, False, False], rows
                assert not any("metacall" in m or "<NULL>" in m for m in messages), messages
            """
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            env=dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1"),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
