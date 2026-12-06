"""每日计划：Windows 负责触发，运行入口每次读取最新配置。

系统任务里只有触发时间和 ``--run-daily`` 入口，脚本名单与运行选项留在 schedule.yml，
故「每日计划是否生效」有两个来源：yml 是设置意图，系统任务是实际事实。两者会被用户
手动改动而分叉，因此界面回显实际状态（:class:`DailyTaskState`），保存时按回读结果
判断是否要重新注册。
"""

import getpass
import hashlib
import logging
import os
import re
import subprocess
import sys
import uuid
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

from ruamel.yaml.error import YAMLError

import src.service.chain_service as chain_service
from src.service.schedule import (
    RunOptions,
    _dump_run_options,
    _parse_run_options,
    is_valid_target_time,
    load_schedule,
    save_schedule,
)
from src.utils import get_root_dir
from src.utils.utils_config import load_config
from src.utils.utils_sub_config import get_script_name

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DailyPlanOptions:
    enabled: bool = False
    target_time: str = "04:10"
    run_options: RunOptions = RunOptions()
    selected_scripts: list[str] | None = None

    def __post_init__(self):
        assert type(self.enabled) is bool
        assert is_valid_target_time(self.target_time)
        assert isinstance(self.run_options, RunOptions)
        assert self.selected_scripts is None or (
            isinstance(self.selected_scripts, list)
            and all(isinstance(item, str) and item for item in self.selected_scripts)
        )


@dataclass(frozen=True)
class DailyTaskState:
    """系统任务的实际状态，由 ``WindowsDailyTask.read()`` 回读。

    未注册时三项均为缺省值。``target_time`` 为空串表示触发器时刻读不出来
    （无触发器或格式异常），此时按与设置不一致处理，保存会重新注册。
    """

    exists: bool = False
    enabled: bool = False
    target_time: str = ""
    entry_matches: bool = True

    def matches(self, options: DailyPlanOptions) -> bool:
        """系统任务是否已与计划一致。"""
        if not options.enabled:
            return not self.exists
        return (
            self.exists
            and self.enabled
            and self.target_time == options.target_time
            and self.entry_matches
        )


def load_daily_plan(schedule: dict | None = None) -> DailyPlanOptions:
    """读取每日计划；未设置时默认关闭，非法值关闭并记诊断。

    selected_scripts 缺省或为空值时运行全部脚本，空列表表示不运行任何脚本。
    旧 ``daily_run.script_names`` 残留忽略不读。
    """
    data = load_schedule() if schedule is None else schedule
    block = data.get("daily_run", None)
    if block is None:
        return DailyPlanOptions()
    if isinstance(block, dict):
        enabled = block.get("enabled", False)
        target = block.get("target_time", "04:10")
        if type(enabled) is bool and is_valid_target_time(target):
            run_options = (
                _parse_run_options(block["run_options"])
                if isinstance(block.get("run_options"), dict)
                else RunOptions()
            )
            selected = block.get("selected_scripts", None)
            if selected is not None and (
                not isinstance(selected, list)
                or not all(isinstance(item, str) and item for item in selected)
            ):
                logger.warning("[daily] 计划脚本选择无效，跳过运行")
                selected = []
            return DailyPlanOptions(enabled, target, run_options, selected)
    logger.warning("[daily] 每日计划配置无效，按关闭处理")
    return DailyPlanOptions()


@contextmanager
def _task_service():
    """使用 Windows 自带 COM 接口，不依赖 PowerShell 文本或命令转义。"""
    if sys.platform != "win32":
        raise OSError("每日计划仅支持 Windows")
    import pythoncom
    from win32com.client.dynamic import Dispatch

    initialized = False
    service = None
    try:
        try:
            pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
            initialized = True
        except pythoncom.com_error as exc:
            if (
                exc.hresult != -2147417850
            ):  # RPC_E_CHANGED_MODE：使用已有 COM apartment。
                raise
        service = Dispatch("Schedule.Service")
        service.Connect()
        yield service
    except pythoncom.com_error as exc:
        if exc.hresult == -2147024891:  # E_ACCESSDENIED
            raise OSError("权限不足，请以管理员身份打开助手后重新保存每日计划") from exc
        raise OSError(f"Windows 任务计划操作失败：{exc}") from exc
    finally:
        service = None
        if initialized:
            pythoncom.CoUninitialize()


def _trigger_time(task) -> str:
    """取任务首个触发器的 ``HH:MM``；无触发器或格式异常时返回空串。"""
    triggers = task.Definition.Triggers
    if triggers.Count == 0:
        return ""
    match = re.search(r"T(\d{2}:\d{2})", str(triggers.Item(1).StartBoundary))
    return match.group(1) if match else ""


class WindowsDailyTask:
    """按安装目录和用户区分任务；更新同一个任务，关闭时删除。"""

    def __init__(
        self,
        root_dir: str | None = None,
        entry: tuple[str, list[str]] | None = None,
        plan_id: str = "default",
    ):
        self.root_dir = os.path.abspath(root_dir or get_root_dir())
        self.entry = entry
        self.plan_id = plan_id
        self._snapshot_taken = False
        self._previous_xml: str | None = None
        self._previous_enabled = False
        identity = os.path.normcase(self.root_dir) + "\0" + getpass.getuser()
        digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
        self.name = f"OneDragon-Helper-Daily-{digest}"
        if plan_id != "default":
            self.name += f"-{plan_id}"

    def read(self) -> DailyTaskState:
        """回读当前安装对应的系统任务；未注册返回缺省状态。"""
        self._snapshot_taken = False
        self._previous_xml = None
        with _task_service() as service:
            folder = task = actions = action = None
            try:
                folder = service.GetFolder("\\")
                # GetTasks(1) 与 sync 同源，含隐藏任务，口径一致。
                for task in folder.GetTasks(1):
                    if task.Name == self.name:
                        entry_matches = True
                        self._previous_xml = str(task.Xml)
                        self._previous_enabled = bool(task.Enabled)
                        if self.entry is not None:
                            actions = task.Definition.Actions
                            entry_matches = actions.Count == 1
                            if entry_matches:
                                action = actions.Item(1)
                                entry_matches = (
                                    os.path.normcase(str(action.Path))
                                    == os.path.normcase(self.entry[0])
                                    and str(action.Arguments)
                                    == subprocess.list2cmdline(self.entry[1])
                                    and os.path.normcase(str(action.WorkingDirectory))
                                    == os.path.normcase(self.working_directory)
                                )
                        state = DailyTaskState(
                            True, bool(task.Enabled), _trigger_time(task), entry_matches
                        )
                        self._snapshot_taken = True
                        return state
                self._snapshot_taken = True
                return DailyTaskState()
            finally:
                # COM 包装对象须先释放，之后才能 CoUninitialize。
                action = actions = task = folder = service = None

    @property
    def working_directory(self) -> str:
        """源码入口从 Python 子项目导入模块，冻结入口使用安装目录。"""
        if getattr(sys, "frozen", False):
            return self.root_dir
        return os.path.join(self.root_dir, "python-backend")

    def sync(self, options: DailyPlanOptions) -> None:
        """注册每日交互任务，或删除当前安装对应的任务。"""
        with _task_service() as service:
            folder = definition = settings = trigger = action = None
            try:
                folder = service.GetFolder("\\")
                if not options.enabled:
                    # GetTasks(1) 包括隐藏任务，避免把访问错误当作任务不存在。
                    if any(task.Name == self.name for task in folder.GetTasks(1)):
                        folder.DeleteTask(self.name, 0)
                    return

                definition = service.NewTask(0)
                definition.RegistrationInfo.Description = (
                    f"OneDragon-Helper 每日按最新配置运行：{self.root_dir}"
                )
                definition.Principal.LogonType = 3  # 已登录用户的交互会话，不保存密码。
                definition.Principal.RunLevel = 1  # 与游戏自动化所需的管理员权限一致。
                settings = definition.Settings
                settings.Enabled = True
                settings.MultipleInstances = 2  # IgnoreNew，禁止同一系统任务重叠。
                settings.StartWhenAvailable = False  # 错过不在其他时间突然补跑。
                settings.DisallowStartIfOnBatteries = False
                settings.StopIfGoingOnBatteries = False
                settings.ExecutionTimeLimit = "PT0S"  # 由各脚本超时配置控制。
                settings.WakeToRun = False
                trigger = definition.Triggers.Create(2)  # TASK_TRIGGER_DAILY
                hour, minute = map(int, options.target_time.split(":"))
                now = datetime.now()
                start = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                if start <= now:
                    start += timedelta(days=1)
                trigger.StartBoundary = start.isoformat()
                trigger.DaysInterval = 1
                trigger.Enabled = True
                action = definition.Actions.Create(0)  # TASK_ACTION_EXEC
                if self.entry is not None:
                    program, args = self.entry
                else:
                    program = sys.executable
                    args = ["--run-daily"]
                    if self.plan_id != "default":
                        args.extend(["--plan-id", self.plan_id])
                    if not getattr(sys, "frozen", False):
                        args = ["-m", "gui.launcher", *args]
                action.Path = program
                action.Arguments = subprocess.list2cmdline(args)
                action.WorkingDirectory = self.working_directory
                folder.RegisterTaskDefinition(self.name, definition, 6, "", "", 3)
            finally:
                # COM 包装对象须先释放，之后才能 CoUninitialize。
                action = trigger = settings = definition = folder = service = None

    def restore(self) -> None:
        """恢复读取时的系统任务，包括其实际启用状态。"""
        assert self._snapshot_taken, "恢复系统任务前须读取原状态"
        if self._previous_xml is None:
            self.sync(DailyPlanOptions(enabled=False))
            return
        with _task_service() as service:
            folder = service.GetFolder("\\")
            restored = None
            try:
                restored = folder.RegisterTask(
                    self.name, self._previous_xml, 6, "", "", 3
                )
                restored.Enabled = self._previous_enabled
            finally:
                restored = folder = service = None


def apply_daily_plan(
    options: DailyPlanOptions,
    *,
    task: WindowsDailyTask | None = None,
    name: str | None = None,
) -> None:
    """先更新系统任务再保存配置；写盘失败时恢复原计划。

    是否重新注册「回读系统任务后再判断」，而不是只比 yml 里的旧值：用户在任务计划
    程序里删掉或禁用过任务时，再次保存同样的设置也能重新注册。
    """
    assert isinstance(options, DailyPlanOptions)
    data = load_schedule()
    task = WindowsDailyTask() if task is None else task
    synced = not task.read().matches(options)
    if synced:
        task.sync(options)
    # 合并既有 notify 块（与手动路径 apply_run_options 同语义）：通知关闭时保存，
    # 已存的邮箱/SMTP 设置不丢，重新开启无需重填。
    daily_run = data.get("daily_run")
    saved_options = (
        daily_run.get("run_options") if isinstance(daily_run, dict) else None
    )
    data["daily_run"] = {
        "enabled": options.enabled,
        "target_time": options.target_time,
        "selected_scripts": options.selected_scripts,
        "run_options": _dump_run_options(
            options.run_options,
            saved_options.get("notify") if isinstance(saved_options, dict) else None,
        ),
    }
    if name is not None:
        data["daily_run"]["name"] = name
    elif isinstance(daily_run, dict) and "name" in daily_run:
        data["daily_run"]["name"] = daily_run["name"]
    # 授权码（仅本次填写时）：注册进系统凭据管理器，避免明文落盘 schedule.yml。
    auth = options.run_options.auth_code
    if auth:
        try:
            from src.log.notify_mail import register_credentials

            register_credentials(options.run_options.email, auth)
        except Exception as exc:  # noqa: BLE001  # 凭据为最佳努力：失败记日志，不阻塞落盘
            logger.error(
                "[daily] 授权码写入系统凭据管理器失败(%s)：%s",
                type(exc).__name__,
                exc,
            )
    try:
        save_schedule(data)
    except (OSError, YAMLError):
        try:
            if synced:
                task.restore()
        except OSError:
            logger.exception("[daily] 保存失败后恢复系统任务也失败，请重新设置每日计划")
        raise


def daily_plan_view(*, task: WindowsDailyTask | None = None) -> dict:
    """聚合计划与系统任务状态；读取失败保留诊断，不当作未注册。"""
    task = WindowsDailyTask() if task is None else task
    state = None
    error = None
    try:
        state = asdict(task.read())
    except OSError as exc:
        logger.warning("[daily] 系统任务读取失败 %s(%s)", type(exc).__name__, exc)
        error = str(exc)
    return {
        "plan": asdict(load_daily_plan()),
        "state": state,
        "state_error": error,
        "supported": sys.platform == "win32",
    }


def read_daily_task_state() -> DailyTaskState:
    """回读系统任务实际状态供界面回显；读不到时按未注册处理并记诊断。"""
    try:
        return WindowsDailyTask().read()
    except OSError as exc:
        logger.warning("[daily] 读取系统任务状态失败，按未注册处理：%s", exc)
        return DailyTaskState()


def load_daily_plan_by_id(plan_id: str) -> DailyPlanOptions | None:
    if plan_id == "default":
        return load_daily_plan()
    plans = _extra_plans(load_schedule())
    if plan_id in plans:
        return load_daily_plan({"daily_run": plans[plan_id]})
    logger.warning("[daily] 计划不存在：%s", plan_id)
    return None


def run_daily_plan(plan_id: str = "default") -> None:
    """按计划运行所选脚本，使用该计划的运行选项。"""
    plan = load_daily_plan_by_id(plan_id)
    if plan is None:
        return
    if not plan.enabled:
        logger.info("[daily] 每日计划已关闭，跳过此次触发")
        return
    config = load_config()
    assert "script_list" in config
    scripts = {get_script_name(s) for s in config["script_list"]}
    if plan.selected_scripts is not None:
        selected = set(plan.selected_scripts)
        missing = selected - scripts
        if missing:
            logger.warning("[daily] 计划中的脚本不存在：%s", sorted(missing))
        scripts &= selected
    if not scripts:
        logger.info("[daily] 没有可运行的脚本，跳过此次触发")
        return
    opts = plan.run_options
    # 邮件通知配置独立构造；关闭时显式传禁用配置——None 会让 ScheduledRun 回落
    # schedule.yml 顶层 notify（手动运行默认），违反「运行选项仅对每日计划生效」。
    smtp_config = {"enabled": False}
    if opts.notify_enabled and opts.email:
        try:
            smtp_port = int(opts.smtp_port) if opts.smtp_port else None
        except ValueError:
            logger.warning("[daily] smtp_port 非法(%r)，邮件配置跳过", opts.smtp_port)
            smtp_port = None
        smtp_config = {
            "enabled": True,
            "email": opts.email,
            "smtp_host": opts.smtp_host,
            "smtp_port": smtp_port,
        }
    # 计划任务用独立链文件，避免与手动运行的 today.yml 互相覆盖。
    from updater.utils import FileLease, UpdateBusyError

    try:
        with FileLease(Path(get_root_dir()) / "config" / "daily-plan.lock", timeout=0):
            _run_plan_chain(scripts, opts, smtp_config)
    except UpdateBusyError:
        logger.warning("[daily] 其他计划正在运行，跳过 %s", plan_id)


def _run_plan_chain(scripts, opts, smtp_config):
    chain_service.schedule_run(
        scripts,
        "now",
        chain_name="plan",
        mute=opts.mute_enabled,
        unmute=opts.unmute_enabled,
        shutdown_delay=(
            opts.shutdown_delay
            if opts.shutdown_enabled and opts.shutdown_delay > 0
            else None
        ),
        close_running=opts.close_running_enabled,
        rerun_enabled=opts.rerun_enabled,
        smtp_config=smtp_config,
    )


def _extra_plans(data):
    value = data.get("daily_plans", {})
    if not isinstance(value, dict):
        raise ValueError("每日计划列表无效")
    return value


def plans_list(task_factory=None):
    data = load_schedule()
    factory = task_factory or (lambda plan_id: WindowsDailyTask(plan_id=plan_id))
    default = data.get("daily_run", {})
    if not isinstance(default, dict):
        logger.warning("[daily] 每日计划配置无效")
        default = {}
    items = (
        []
        if default.get("deleted", False)
        else [("default", default.get("name", "默认计划"), default)]
    )
    items.extend(
        (key, value["name"], value) for key, value in _extra_plans(data).items()
    )
    result = []
    for plan_id, name, block in items:
        error = None
        state = None
        try:
            state = asdict(factory(plan_id).read())
        except OSError as exc:
            error = str(exc)
        result.append(
            {
                "id": plan_id,
                "name": name,
                "plan": asdict(load_daily_plan({"daily_run": block})),
                "state": state,
                "state_error": error,
            }
        )
    config = load_config()
    assert "script_list" in config
    scripts = []
    for script in config["script_list"]:
        assert "display_name" in script
    names = Counter(script["display_name"] for script in config["script_list"])
    for script in config["script_list"]:
        ident = get_script_name(script)
        name = script["display_name"]
        if names[name] > 1:
            name = f"{name} ({ident})"
        scripts.append({"id": ident, "display_name": name})
    return {"plans": result, "scripts": scripts, "supported": sys.platform == "win32"}


def plans_save(plan_id, name, options, task_factory=None):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("计划名称不能为空")
    creating = not plan_id
    if creating:
        plan_id = uuid.uuid4().hex
    if plan_id != "default" and not re.fullmatch(r"[0-9a-f]{32}", plan_id):
        raise ValueError("计划 ID 无效")
    factory = task_factory or (lambda ident: WindowsDailyTask(plan_id=ident))
    task = factory(plan_id)
    if plan_id == "default":
        apply_daily_plan(options, task=task, name=name.strip())
        return plan_id
    data = load_schedule()
    plans = _extra_plans(data)
    if not creating and plan_id not in plans:
        raise ValueError("计划不存在")
    old = plans.get(plan_id, {})
    synced = not task.read().matches(options)
    if synced:
        task.sync(options)
    saved = old.get("run_options", {})
    plans[plan_id] = {
        "name": name.strip(),
        "enabled": options.enabled,
        "target_time": options.target_time,
        "selected_scripts": options.selected_scripts,
        "run_options": _dump_run_options(options.run_options, saved.get("notify")),
    }
    data["daily_plans"] = plans
    try:
        save_schedule(data)
    except (OSError, YAMLError):
        if synced:
            try:
                task.restore()
            except OSError:
                logger.exception("[daily] 保存失败后恢复系统任务也失败")
        raise
    if options.run_options.auth_code:
        from src.log.notify_mail import register_credentials

        try:
            register_credentials(
                options.run_options.email, options.run_options.auth_code
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("[daily] 授权码保存失败：%s", exc)
    return plan_id


def plans_delete(plan_id, task_factory=None):
    if plan_id == "default":
        data = load_schedule()
        factory = task_factory or (lambda ident: WindowsDailyTask(plan_id=ident))
        task = factory(plan_id)
        task.read()
        task.sync(DailyPlanOptions())
        data["daily_run"] = {"enabled": False, "deleted": True}
        try:
            save_schedule(data)
        except (OSError, YAMLError):
            try:
                task.restore()
            except OSError:
                logger.exception("[daily] 删除失败后恢复系统任务也失败")
            raise
        return
    data = load_schedule()
    plans = _extra_plans(data)
    if plan_id not in plans:
        raise ValueError("计划不存在")
    factory = task_factory or (lambda ident: WindowsDailyTask(plan_id=ident))
    task = factory(plan_id)
    task.read()
    task.sync(DailyPlanOptions())
    del plans[plan_id]
    try:
        save_schedule(data)
    except (OSError, YAMLError):
        try:
            task.restore()
        except OSError:
            logger.exception("[daily] 删除失败后恢复系统任务也失败")
        raise


def any_plan_enabled(schedule=None):
    data = load_schedule() if schedule is None else schedule
    return load_daily_plan(data).enabled or any(
        load_daily_plan({"daily_run": item}).enabled
        for item in _extra_plans(data).values()
    )
