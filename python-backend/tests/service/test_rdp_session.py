import json
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from src.headless import _dispatch_rdp
from src.service import rdp_client, rdp_session
from src.service.rdp_session import select_session
from src.service.schedule import RunOptions, _dump_run_options, _parse_run_options


class RdpSessionTests(unittest.TestCase):
    def test_runex_targets_session_and_deletes_task(self):
        class ComError(Exception):
            pass

        scheduler = MagicMock()
        folder = scheduler.GetFolder.return_value
        task = folder.RegisterTaskDefinition.return_value
        task.State = 3
        task.LastTaskResult = 0
        modules = {
            "win32api": Mock(),
            "pywintypes": Mock(com_error=ComError),
            "win32com.client.dynamic": Mock(Dispatch=Mock(return_value=scheduler)),
        }
        with patch.dict("sys.modules", modules):
            self.assertEqual(rdp_session.run_in_session(42, ["python.exe"], "."), 0)
            task.RunEx.assert_called_once_with(None, 4, 42, "")
            folder.DeleteTask.assert_called_once()
            folder.DeleteTask.reset_mock()

            task.RunEx.side_effect = ComError()
            with self.assertRaisesRegex(RuntimeError, "无法在指定 RDP 会话"):
                rdp_session.run_in_session(42, ["python.exe"], ".")
            folder.DeleteTask.assert_called_once()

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
        options = RunOptions(rdp_enabled=True, rdp_width=1600, rdp_height=900)
        self.assertTrue(_parse_run_options(_dump_run_options(options)).rdp_enabled)
        self.assertEqual(_parse_run_options(_dump_run_options(options)), options)

    def test_reconnect_uses_native_client_without_forcing_credential_prompt(self):
        credential = {"user": "example", "password": "example-password"}
        with (
            patch.object(rdp_session.os, "name", "nt"),
            patch.object(
                rdp_session, "_active_sessions", side_effect=[(set(), 1), ({2}, 1)]
            ),
            patch.object(
                rdp_client, "local_credentials", return_value=(credential, True)
            ),
            patch.object(rdp_client, "open_local_client") as popup,
            patch.object(rdp_client, "confirm_credentials") as confirm,
        ):
            self.assertEqual(rdp_session.connect_session(resolution=(1600, 900)), 2)
            popup.assert_called_once_with(credential, resolution=(1600, 900))
            confirm.assert_called_once_with(True)

    def test_native_client_profile_creates_separate_session(self):
        credential = {"user": "example", "password": "secret"}
        crypt = Mock()
        crypt.CryptProtectData.return_value = b"\x01\x02"
        with (
            patch.dict("sys.modules", {"win32crypt": crypt}),
            patch.dict("os.environ", {"SYSTEMROOT": r"C:\Windows"}),
            patch("subprocess.Popen") as popen,
        ):
            process = rdp_client.open_local_client(credential, resolution=(1600, 900))
        args = popen.call_args.args[0]
        self.assertEqual(args[0], r"C:\Windows\System32\mstsc.exe")
        profile = Path(args[1])
        self.addCleanup(profile.unlink, missing_ok=True)
        content = profile.read_text(encoding="utf-16")
        self.assertIn("full address:s:127.0.0.1", content)
        self.assertIn("username:s:example", content)
        self.assertIn("disableconnectionsharing:i:1", content)
        self.assertIn("authentication level:i:0", content)
        self.assertIn("desktopwidth:i:1600", content)
        self.assertIn("desktopheight:i:900", content)
        self.assertIn("password 51:b:0102", content)
        self.assertEqual(process.odh_rdp_file, str(profile))
        rdp_client.cleanup_local_client(process)
        self.assertFalse(profile.exists())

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
            options=RunOptions(rdp_width=1600, rdp_height=900),
        )
        self.assertEqual(result, 0)
        self.assertFalse(Path(run.call_args.args[1][-1]).exists())

    @patch.object(rdp_session, "connect_session", return_value=2)
    @patch.object(rdp_session, "run_in_session", return_value=0)
    def test_daily_dispatch_preserves_plan_id(self, run, _connect):
        args = Namespace(
            command="daily", plan_id="test-plan", shutdown_ui="", shutdown_ui_args="[]"
        )
        self.assertEqual(_dispatch_rdp(args, options=RunOptions()), 0)
        command = run.call_args.args[1]
        self.assertEqual(command[command.index("--plan-id") + 1], "test-plan")
        self.assertNotIn("--rdp-input", command)

    @patch.object(rdp_session, "connect_session", return_value=2)
    @patch.object(rdp_session, "run_in_session", return_value=0)
    def test_single_launch_dispatch_preserves_script_and_target(self, run, _connect):
        for target in ("script", "game"):
            args = Namespace(command="rdp-launch", script="example", target=target)
            self.assertEqual(_dispatch_rdp(args, options=RunOptions()), 0)
            self.assertEqual(run.call_args.args[0], 2)
            self.assertEqual(
                run.call_args.args[1][-5:],
                [
                    "rdp-launch",
                    "--rdp-session",
                    "2",
                    "--script=example",
                    f"--target={target}",
                ],
            )
