import json
import unittest
from argparse import Namespace
from pathlib import Path, PureWindowsPath
from unittest.mock import patch

from src.headless import _dispatch_rdp
from src.service import rdp_session
from src.service.rdp_session import select_session
from src.service.schedule import RunOptions, _dump_run_options, _parse_run_options


class RdpSessionTests(unittest.TestCase):
    def test_no_session_requires_connection(self):
        self.assertIsNone(select_session(set(), 1))

    def test_reuses_single_remote_session(self):
        self.assertEqual(select_session({2}, 1), 2)

    def test_keeps_current_remote_session(self):
        self.assertEqual(select_session({2, 3}, 3), 3)

    def test_multiple_remote_sessions_are_ambiguous(self):
        with self.assertRaisesRegex(ValueError, "多个活动"):
            select_session({2, 3}, 1)

    def test_config_is_opt_in_and_round_trips(self):
        self.assertFalse(_parse_run_options({}).rdp_enabled)
        options = RunOptions(rdp_enabled=True)
        self.assertTrue(_parse_run_options(_dump_run_options(options)).rdp_enabled)

    def test_reconnect_uses_native_client_without_forcing_credential_prompt(self):
        with (
            patch.object(rdp_session.os, "name", "nt"),
            patch.object(rdp_session, "Path", PureWindowsPath),
            patch.dict(rdp_session.os.environ, {"SYSTEMROOT": "C:/Windows"}),
            patch.object(
                rdp_session, "_active_sessions", side_effect=[(set(), 1), ({2}, 1)]
            ),
            patch.object(rdp_session.subprocess, "Popen") as popup,
        ):
            self.assertEqual(rdp_session.connect_session(), 2)
            arguments = popup.call_args.args[0]
            self.assertEqual(arguments[2], "/v:127.0.0.1")
            self.assertNotIn("/prompt", arguments)

    def test_wrong_runner_session_is_rejected_before_work(self):
        with (
            patch.object(rdp_session, "_active_sessions", return_value=({2}, 1)),
            self.assertRaisesRegex(ValueError, "未进入"),
            rdp_session.scope_session(2),
        ):
            self.fail("错误的桌面不应运行脚本")

    @patch.object(rdp_session, "connect_session", return_value=2)
    @patch.object(rdp_session, "run_in_session")
    def test_manual_dispatch_passes_payload_without_credentials(self, run, _connect):
        def inspect(session, command, cwd):
            self.assertEqual(session, 2)
            self.assertEqual(cwd.name, "python-backend")
            self.assertIn("--rdp-session", command)
            path = Path(command[-1])
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["script_names"], ["example"])
            self.assertEqual(payload["options"]["auth_code"], "")
            return 0

        run.side_effect = inspect
        result = _dispatch_rdp(
            Namespace(command="run"),
            {"script_names": ["example"], "options": {"auth_code": "secret"}},
        )
        self.assertEqual(result, 0)
        self.assertFalse(Path(run.call_args.args[1][-1]).exists())

    @patch.object(rdp_session, "connect_session", return_value=2)
    @patch.object(rdp_session, "run_in_session", return_value=0)
    def test_daily_dispatch_preserves_plan_id(self, run, _connect):
        args = Namespace(
            command="daily", plan_id="test-plan", shutdown_ui="", shutdown_ui_args="[]"
        )
        self.assertEqual(_dispatch_rdp(args), 0)
        command = run.call_args.args[1]
        self.assertEqual(command[command.index("--plan-id") + 1], "test-plan")
        self.assertNotIn("--rdp-input", command)
