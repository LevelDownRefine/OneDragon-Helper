"""无 Qt 助手入口；JSON-RPC 2.0 分发由 jsonrpcserver 处理。"""

import argparse
import json
import logging
import os
import sys
from contextlib import (
    ExitStack,
    contextmanager,
    nullcontext,
    redirect_stderr,
    redirect_stdout,
)
from dataclasses import asdict, fields
from functools import wraps
from pathlib import Path

from jsonrpcserver import Error, Success, dispatch_to_serializable

logger = logging.getLogger(__name__)


class InvalidParams(ValueError):
    """助手表单的字段类型或取值无效。"""


def _reject_constant(value: str):
    raise ValueError(f"JSON 不支持常量 {value}")


def _unique_object(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON 字段重复: {key}")
        result[key] = value
    return result


def _parse_json(payload: str):
    return json.loads(
        payload, parse_constant=_reject_constant, object_pairs_hook=_unique_object
    )


def _parse_run_options(values: dict, *, require_shutdown_ui: bool = True):
    """将完整 JSON 表单转换为 RunOptions，检查类型、范围和前端能力。"""
    from src.service.schedule import RunOptions
    from src.utils.utils_shutdown import shutdown_ui_supported

    if isinstance(values, dict):
        values = {
            "rdp_enabled": False,
            "rdp_width": RunOptions.rdp_width,
            "rdp_height": RunOptions.rdp_height,
            **values,
        }
    if not isinstance(values, dict) or set(values) != {
        field.name for field in fields(RunOptions)
    }:
        raise InvalidParams("运行选项字段不完整或包含未知字段")
    for key, default in asdict(RunOptions()).items():
        assert key in values
        if type(values[key]) is not type(default):
            raise InvalidParams(f"运行选项 {key} 类型无效")
    options = RunOptions(
        **{
            key: value.strip() if isinstance(value, str) else value
            for key, value in values.items()
        }
    )
    if not 0 <= options.shutdown_delay <= 86400:
        raise InvalidParams("关机延迟须为 0～86400 秒")
    if not (640 <= options.rdp_width <= 4096 and 480 <= options.rdp_height <= 4096):
        raise InvalidParams("RDP 分辨率的宽须为 640～4096，高须为 480～4096")
    if require_shutdown_ui and options.shutdown_enabled and not shutdown_ui_supported():
        raise InvalidParams("关机确认入口不可用，请关闭自动关机或重新启动前端")
    if options.smtp_port and (
        not options.smtp_port.isdecimal() or not 1 <= int(options.smtp_port) <= 65535
    ):
        raise InvalidParams("SMTP 端口须为 1～65535")
    if options.auth_code and not options.email:
        raise InvalidParams("填写授权码时请同时填写邮箱")
    return options


def _run_target(script_names: list[str], options) -> dict:
    """构造独立 CLI 运行命令，脚本名单和选项只经 stdin 传递。"""
    from src.utils import get_root_dir
    from src.utils.utils_shutdown import SHUTDOWN_UI_ARGS_ENV, SHUTDOWN_UI_ENV

    args = ["run"]
    if not getattr(sys, "frozen", False):
        args = ["-m", "src.headless", *args]
    return {
        "kind": "command",
        "program": sys.executable,
        "args": args,
        "cwd": (
            get_root_dir()
            if getattr(sys, "frozen", False)
            else os.path.join(get_root_dir(), "python-backend")
        ),
        "env": (
            {
                key: os.environ[key]
                for key in (SHUTDOWN_UI_ENV, SHUTDOWN_UI_ARGS_ENV)
                if key in os.environ
            }
            if SHUTDOWN_UI_ENV in os.environ
            else {}
        ),
        "console": True,
        "input": json.dumps(
            {"script_names": script_names, "options": asdict(options)},
            ensure_ascii=False,
        ),
    }


def _daily_task(plan_id="default"):
    """计划任务只保存 CLI 入口与前端路径，每次触发读取最新配置。"""
    from src.service.daily_plan import WindowsDailyTask
    from src.utils.utils_shutdown import SHUTDOWN_UI_ARGS_ENV, SHUTDOWN_UI_ENV

    frontend = ""
    if SHUTDOWN_UI_ENV in os.environ:
        frontend = os.environ[SHUTDOWN_UI_ENV]
    args = ["daily", "--shutdown-ui", frontend]
    if SHUTDOWN_UI_ARGS_ENV in os.environ:
        args.extend(["--shutdown-ui-args", os.environ[SHUTDOWN_UI_ARGS_ENV]])
    if plan_id != "default":
        args.extend(["--plan-id", plan_id])
    if not getattr(sys, "frozen", False):
        args = ["-m", "src.headless", *args]
    if plan_id == "default":
        return WindowsDailyTask(entry=(sys.executable, args))
    return WindowsDailyTask(entry=(sys.executable, args), plan_id=plan_id)


class HeadlessApi:
    """将 CLI 表单转换为业务对象；配置读写统一经 AppService。"""

    def __init__(self, service):
        self.service = service

    def update_script(
        self,
        script_name,
        display_name,
        config_patch,
        weekly_timeouts,
        switches,
        task_options=None,
    ):
        from src.service.script_service import ScriptEdit

        edit = ScriptEdit(
            script_name,
            display_name,
            config_patch,
            weekly_timeouts,
            switches,
            {} if task_options is None else task_options,
        )
        return {"script_name": self.service.update_script(edit)}

    def settings_view(self):
        from src.utils.utils_shutdown import shutdown_ui_supported

        return {
            **self.service.settings_view(),
            "shutdown_supported": shutdown_ui_supported(),
        }

    def save_startup(self, options):
        from src.service.schedule import MAX_STARTUP_DELAY_SECONDS, StartupOptions

        if not isinstance(options, dict) or set(options) != {
            "enabled",
            "delay_seconds",
        }:
            raise InvalidParams("启动选项字段无效")
        assert "enabled" in options and "delay_seconds" in options
        if (
            type(options["enabled"]) is not bool
            or type(options["delay_seconds"]) is not int
            or not 1 <= options["delay_seconds"] <= MAX_STARTUP_DELAY_SECONDS
        ):
            raise InvalidParams("自动启动需要布尔开关与 1～3600 秒倒计时")
        return self.service.apply_startup_options(StartupOptions(**options))

    def save_run(self, options):
        return self.service.apply_run_options(_parse_run_options(options))

    def run_view(self, script_names):
        from src.utils.utils_shutdown import shutdown_ui_supported

        return {
            **self.service.run_view(script_names),
            "shutdown_supported": shutdown_ui_supported(),
        }

    def prepare_run(self, script_names, options, confirm_invalid):
        if type(confirm_invalid) is not bool:
            raise InvalidParams("运行确认格式无效")
        saved = self.service.prepare_run(
            script_names, _parse_run_options(options), confirm_invalid
        )
        return _run_target(script_names, saved)

    def saved_run(self, script_names):
        saved = self.service.saved_run(script_names)
        return _run_target(script_names, _parse_run_options(asdict(saved)))

    def plan_view(self):
        from src.utils.utils_shutdown import shutdown_ui_supported

        return {
            **self.service.daily_plan_view(task=_daily_task()),
            "shutdown_supported": shutdown_ui_supported(),
        }

    def save_plan(self, plan):
        from src.service.daily_plan import DailyPlanOptions
        from src.service.schedule import is_valid_target_time
        from src.utils.utils_shutdown import shutdown_ui_supported

        if not isinstance(plan, dict) or set(plan) - {"selected_scripts"} != {
            "enabled",
            "target_time",
            "run_options",
        }:
            raise InvalidParams("每日计划字段不完整")
        assert all(key in plan for key in ("enabled", "target_time", "run_options"))
        if type(plan["enabled"]) is not bool or not is_valid_target_time(
            plan["target_time"]
        ):
            raise InvalidParams("计划需要布尔开关与有效的 HH:MM 时间")
        selected = plan.get("selected_scripts", None)
        if selected is not None and (
            not isinstance(selected, list)
            or not all(isinstance(item, str) and item for item in selected)
        ):
            raise InvalidParams("计划脚本选择无效")
        if plan["enabled"] and not shutdown_ui_supported():
            raise InvalidParams("启用每日计划需要有效的 Windows 关机确认程序")
        options = _parse_run_options(
            plan["run_options"], require_shutdown_ui=plan["enabled"]
        )
        return self.service.apply_daily_plan(
            DailyPlanOptions(plan["enabled"], plan["target_time"], options, selected),
            task=_daily_task(),
        )

    def plans_list(self):
        from src.utils.utils_shutdown import shutdown_ui_supported

        return {
            **self.service.plans_list(task_factory=_daily_task),
            "shutdown_supported": shutdown_ui_supported(),
        }

    def plans_save(
        self, id, name, enabled, target_time, run_options, selected_scripts=None
    ):
        from src.service.daily_plan import DailyPlanOptions
        from src.service.schedule import is_valid_target_time

        if (
            not isinstance(id, str)
            or not isinstance(name, str)
            or type(enabled) is not bool
            or not is_valid_target_time(target_time)
            or (
                selected_scripts is not None
                and (
                    not isinstance(selected_scripts, list)
                    or not all(
                        isinstance(item, str) and item for item in selected_scripts
                    )
                )
            )
        ):
            raise InvalidParams("计划字段无效")
        options = _parse_run_options(run_options, require_shutdown_ui=enabled)
        return self.service.plans_save(
            id,
            name,
            DailyPlanOptions(enabled, target_time, options, selected_scripts),
            task_factory=_daily_task,
        )

    def plans_delete(self, id):
        if not isinstance(id, str):
            raise InvalidParams("计划 ID 无效")
        return self.service.plans_delete(id, task_factory=_daily_task)


def rpc_methods(service, *, persistent=True) -> dict:
    """显式开放助手方法，保留业务互斥和错误语义；协议和参数绑定交给库。"""
    from src.service.chain_service import InvalidRunRequest
    from src.service.script_service import InvalidScript
    from src.service.task_service import InvalidTaskSelection
    from src.utils.utils_job import InvalidJob
    from src.utils.utils_wallpaper import InvalidWallpaper

    api = HeadlessApi(service)
    methods = {
        "app.snapshot": service.app_snapshot,
        "backup.start": service.start_backup,
        "script.install.start": service.start_script_install,
        "restore.start": service.start_restore,
        "job.poll": service.poll_job,
        "job.cancel": service.cancel_job,
        "update.view": service.update_view,
        "update.check": service.start_update_check,
        "update.download": service.start_update_download,
        "update.install": service.start_update_install,
        "settings.view": api.settings_view,
        "startup.view": api.settings_view,
        "plan.view": api.plan_view,
        "plans.list": api.plans_list,
        "plans.save": api.plans_save,
        "plans.delete": api.plans_delete,
        "plan.save": api.save_plan,
        "settings.startup_save": api.save_startup,
        "settings.run_save": api.save_run,
        "run.saved": api.saved_run,
        "run.view": api.run_view,
        "run.prepare": api.prepare_run,
        "script.view": service.script_view,
        "script.target": service.resolve_script_target,
        "script.find_entry": service.find_script_entry,
        "script.icon_path": service.game_icon_path,
        "wallpaper.current": service.wallpaper_view,
        "wallpaper.view": service.wallpaper_view,
        "wallpaper.set": service.set_wallpaper,
        "wallpaper.cache": service.save_wallpaper_cache,
        "script.launch_target": service.resolve_launch_target,
        "script.edit_view": service.script_edit_view,
        "script.add": service.add_script,
        "script.remove": service.remove_script,
        "script.reorder": service.reorder_scripts,
        "script.edit_save": api.update_script,
        "daily.select": service.select_daily,
        "daily.enable": service.enable_daily,
        "weekly.select": service.select_weekly,
        "weekly.start": service.start_weekly,
    }
    readonly = {
        "app.snapshot",
        "job.poll",
        "update.view",
        "settings.view",
        "startup.view",
        "plan.view",
        "plans.list",
        "run.saved",
        "run.view",
        "script.view",
        "script.target",
        "script.find_entry",
        "script.icon_path",
        "wallpaper.current",
        "wallpaper.view",
        "script.launch_target",
        "script.edit_view",
    }
    session_only = {
        "script.install.start",
        "backup.start",
        "restore.start",
        "job.poll",
        "job.cancel",
        "update.check",
        "update.download",
        "update.install",
    }

    def unsupported(*args, **kwargs):
        return Error(-32600, "后台任务仅支持 serve --stdio 会话")

    def adapt(name, method):
        @wraps(method)
        def invoke(*args, **kwargs):
            if service.jobs.running and name not in {"job.poll", "job.cancel"}:
                return Error(
                    -32003, "后台操作进行中，请等待完成", {"refresh_required": False}
                )
            try:
                return Success(method(*args, **kwargs))
            except (
                InvalidParams,
                InvalidTaskSelection,
                InvalidScript,
                InvalidRunRequest,
                InvalidJob,
                InvalidWallpaper,
            ) as exc:
                return Error(-32602, str(exc))
            except Exception:  # noqa: BLE001 -- 业务边界记录失败；写入可能已部分完成。
                logger.exception("助手请求失败，method=%s", name)
                return Error(
                    -32002,
                    "操作失败，详情见 stderr 或助手日志",
                    {"refresh_required": name not in readonly},
                )

        return invoke

    return {
        name: unsupported
        if not persistent and name in session_only
        else adapt(name, method)
        for name, method in methods.items()
    }


def _emit(response, output=None) -> None:
    # JSON-RPC notification 没有响应；不能向管道写 null 或空行。
    if response is None:
        return
    output = sys.stdout if output is None else output
    output.write(json.dumps(response, ensure_ascii=False, allow_nan=False) + "\n")
    output.flush()


def _serve(service) -> int:
    output = sys.stdout
    # 后台线程也可能输出诊断；整个会话的业务 stdout 指向 stderr。
    with redirect_stdout(sys.stderr):
        try:
            methods = rpc_methods(service)
            for line in sys.stdin:
                response = dispatch_to_serializable(
                    line, methods=methods, deserializer=_parse_json
                )
                _emit(response, output)
        finally:
            service.close()
    return 0


def _call(service, method: str) -> int:
    def request(payload):
        return {
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": _parse_json(payload),
        }

    with redirect_stdout(sys.stderr):
        response = dispatch_to_serializable(
            sys.stdin.read(),
            methods=rpc_methods(service, persistent=False),
            deserializer=request,
        )
    _emit(response)
    return 1 if "error" in response else 0


def _installed_frontend() -> str:
    """更新目标来自本地版本元数据，与连接 CLI 的前端无关。"""
    from src.update import VERSION_FILE, read_version
    from src.utils import get_root_dir

    root = Path(get_root_dir())
    return read_version(root)["frontend"] if (root / VERSION_FILE).is_file() else "qt"


def main(argv: list[str] | None = None) -> int:
    """更新闸门先于配置初始化；整个 stdio 会话持有运行共享锁。"""
    arguments = sys.argv[1:] if argv is None else argv
    if getattr(sys, "frozen", False):
        from src.update import APP_EXE
        from src.utils.utils_shutdown import SHUTDOWN_UI_ENV

        os.environ.setdefault(
            SHUTDOWN_UI_ENV, str(Path(sys.executable).parent / APP_EXE)
        )
    if not arguments or arguments[0] not in {
        "call",
        "serve",
        "run",
        "daily",
        "legacy",
        "rdp-launch",
    }:
        arguments = ["legacy", "--", *arguments]
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "call", help="从 stdin 读取参数对象，输出一个响应"
    ).add_argument("method")
    commands.add_parser("serve", help="逐行处理 JSON 请求，EOF 退出").add_argument(
        "--stdio", action="store_true", required=True
    )
    run = commands.add_parser(
        "run", help="从 stdin 读取一次运行配置，在独立进程中执行批量任务"
    )
    daily = commands.add_parser("daily", help="系统每日计划入口，读取独立计划配置")
    daily.add_argument("--plan-id", default="default")
    daily.add_argument("--shutdown-ui", required=True)
    daily.add_argument("--shutdown-ui-args", default="[]")
    run.add_argument("--rdp-input", type=Path, help=argparse.SUPPRESS)
    run.add_argument("--shutdown-ui", help=argparse.SUPPRESS)
    run.add_argument("--shutdown-ui-args", help=argparse.SUPPRESS)
    launch = commands.add_parser("rdp-launch", help="在 RDP 会话启动单个脚本或游戏")
    launch.add_argument("--script", required=True)
    launch.add_argument("--target", choices=("script", "game"), required=True)
    for command in (run, daily, launch):
        command.add_argument("--rdp-session", type=int, help=argparse.SUPPRESS)
    commands.add_parser("legacy", help="原助手 CLI 参数透传").add_argument(
        "arguments", nargs=argparse.REMAINDER
    )
    args = parser.parse_args(arguments)
    output = (
        _console_output()
        if args.command in ("run", "daily") and os.name == "nt"
        else nullcontext()
    )
    with output:
        return _run_command(args)


@contextmanager
def _console_output():
    """将独立运行进程的输出绑定到新控制台，stdin 留给 JSON 载荷。"""
    with ExitStack() as stack:
        try:
            console = stack.enter_context(
                open("CONOUT$", "w", encoding="utf-8", buffering=1)
            )
        except OSError:
            # 任务计划程序启动 pythonw 时没有控制台；运行日志仍由 setup_logging 写文件。
            console = stack.enter_context(
                open(os.devnull, "w", encoding="utf-8", buffering=1)
            )
        stack.enter_context(redirect_stdout(console))
        stack.enter_context(redirect_stderr(console))
        yield


def _dispatch_rdp(args, payload=None, *, options=None):
    from tempfile import TemporaryDirectory

    from src.service.rdp_session import connect_session, run_in_session
    from src.utils import get_root_dir
    from src.utils.utils_shutdown import SHUTDOWN_UI_ARGS_ENV, SHUTDOWN_UI_ENV

    if options is None:
        from src.service.schedule import load_run_options

        options = load_run_options()
    session_id = connect_session(resolution=(options.rdp_width, options.rdp_height))
    root = Path(get_root_dir())
    command = [sys.executable]
    frozen = getattr(sys, "frozen", False)
    if not frozen:
        command.extend(("-m", "src.headless"))
    command.extend((args.command, "--rdp-session", str(session_id)))
    cwd = root if frozen else root / "python-backend"
    if args.command == "rdp-launch":
        command.extend((f"--script={args.script}", f"--target={args.target}"))
        return run_in_session(session_id, command, cwd)
    if payload is None:
        command.extend(("--plan-id", args.plan_id))
        command.extend(("--shutdown-ui", args.shutdown_ui))
        command.extend(("--shutdown-ui-args", args.shutdown_ui_args))
        return run_in_session(session_id, command, cwd)
    for flag, key in (
        ("--shutdown-ui", SHUTDOWN_UI_ENV),
        ("--shutdown-ui-args", SHUTDOWN_UI_ARGS_ENV),
    ):
        if key in os.environ:
            command.extend((flag, os.environ[key]))
    assert "options" in payload
    payload["options"] = {**payload["options"], "auth_code": ""}
    with TemporaryDirectory(prefix="odh-rdp-") as directory:
        path = Path(directory) / "run.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return run_in_session(session_id, [*command, "--rdp-input", str(path)], cwd)


def _run_command(args: argparse.Namespace) -> int:
    """在同一租约边界内初始化并执行一次入口。"""
    from src.update import application_lease
    from src.utils import get_root_dir

    try:
        with application_lease(Path(get_root_dir())), ExitStack() as session_scope:
            with redirect_stdout(sys.stderr):
                from src.config.generate_config import config_workflow
                from src.service.app_service import AppService
                from src.utils.utils_logger import install_crash_hooks, setup_logging

                # 计划/运行出口与 GUI 分文件落盘（同 gui.launcher 的判定）。
                setup_logging(
                    role="plan" if args.command in ("daily", "run", "legacy") else "gui"
                )
                install_crash_hooks()
                config_workflow()
                service = AppService(frontend=_installed_frontend())
            if getattr(args, "rdp_session", None) is not None:
                from src.service.rdp_session import scope_session

                session_scope.enter_context(scope_session(args.rdp_session))
            if args.command == "rdp-launch":
                if args.rdp_session is None:
                    return _dispatch_rdp(args)
                return _launch_in_rdp(args.script, args.target)
            if args.command == "legacy":
                from src.cli import build_parser, run_cli

                arguments = args.arguments
                if arguments and arguments[0] == "--":
                    arguments = arguments[1:]
                result = run_cli(build_parser().parse_args(arguments))
                if result is None:
                    raise ValueError("请指定 CLI 操作；请启动图形界面入口")
                return result
            if args.command == "daily":
                from src.utils.utils_shutdown import (
                    SHUTDOWN_UI_ARGS_ENV,
                    SHUTDOWN_UI_ENV,
                )

                os.environ[SHUTDOWN_UI_ENV] = args.shutdown_ui
                os.environ[SHUTDOWN_UI_ARGS_ENV] = args.shutdown_ui_args
                if os.name == "nt" and getattr(args, "rdp_session", None) is None:
                    from src.service.daily_plan import load_daily_plan_by_id

                    plan = load_daily_plan_by_id(getattr(args, "plan_id", "default"))
                    if plan and plan.enabled and plan.run_options.rdp_enabled:
                        return _dispatch_rdp(args, options=plan.run_options)
                if getattr(args, "plan_id", "default") == "default":
                    service.run_daily_plan()
                else:
                    service.run_daily_plan(args.plan_id)
                return 0
            if args.command == "run":
                from src.utils.utils_shutdown import (
                    SHUTDOWN_UI_ARGS_ENV,
                    SHUTDOWN_UI_ENV,
                )

                rdp_input = getattr(args, "rdp_input", None)
                if rdp_input is not None:
                    if args.rdp_session is None:
                        raise ValueError("缺少 RDP 会话编号")
                    if args.shutdown_ui is not None:
                        os.environ[SHUTDOWN_UI_ENV] = args.shutdown_ui
                    if args.shutdown_ui_args is not None:
                        os.environ[SHUTDOWN_UI_ARGS_ENV] = args.shutdown_ui_args
                payload = _parse_json(
                    rdp_input.read_text(encoding="utf-8")
                    if rdp_input
                    else sys.stdin.read()
                )
                if not isinstance(payload, dict) or set(payload) != {
                    "script_names",
                    "options",
                }:
                    raise ValueError("运行载荷字段无效")
                assert "script_names" in payload and "options" in payload
                options = _parse_run_options(payload["options"])
                if options.rdp_enabled and getattr(args, "rdp_session", None) is None:
                    return _dispatch_rdp(args, payload, options=options)
                service.run_batch(payload["script_names"], options)
                return 0
            return (
                _serve(service)
                if args.command == "serve"
                else _call(service, args.method)
            )
    except BrokenPipeError:
        # 父进程已关闭管道；用 _exit 避免解释器再次 flush 同一断开的 stdout。
        os._exit(0)
    except Exception:  # noqa: BLE001 -- 入口失败须输出启动错误并释放租约。
        logger.exception("无 GUI CLI 启动或传输失败")
        if args.command in ("run", "daily", "legacy", "rdp-launch"):
            return 2
        _emit(
            {
                "jsonrpc": "2.0",
                "id": None,
                "error": {
                    "code": -32004,
                    "message": "会话无法继续，详情见 stderr 或助手日志",
                    "data": {"refresh_required": True},
                },
            }
        )
        return 2


def _launch_in_rdp(script_name: str, target: str) -> int:
    import subprocess

    from src.link import resolve_launch_target
    from src.utils import open_in_explorer

    launch = resolve_launch_target(script_name, target, in_rdp=True)
    if launch["kind"] == "unavailable":
        raise ValueError(launch["reason"])
    if launch["kind"] == "association":
        open_in_explorer(launch["path"])
        return 0
    assert launch["kind"] == "command"
    completed = subprocess.run(
        [launch["program"], *launch["args"]],
        cwd=launch["cwd"],
        env={**os.environ, **launch["env"]},
        check=False,
    )
    return completed.returncode


if __name__ == "__main__":
    sys.exit(main())
