"""Locate a Windows desktop session and reconnect through the native client."""

import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

SESSION_SCOPE = "ODH_RDP_SESSION_ID"


def process_in_scope(pid):
    scope = os.environ.get(SESSION_SCOPE, "")
    if not scope:
        return True
    import pywintypes
    import win32ts

    try:
        return win32ts.ProcessIdToSessionId(pid) == int(scope)
    except pywintypes.error:
        return False


def select_session(sessions, current):
    """Select a single eligible session, preferring the one we are in."""
    if current in sessions:
        return current
    if len(sessions) > 1:
        raise ValueError("当前账号有多个活动的 RDP 会话，请只保留一个后重试")
    return next(iter(sessions), None)


def _active_sessions():
    import win32api
    import win32security
    import win32ts

    server = win32ts.WTS_CURRENT_SERVER_HANDLE
    current_sid = win32security.GetTokenInformation(
        win32security.OpenProcessToken(
            win32api.GetCurrentProcess(), win32security.TOKEN_QUERY
        ),
        win32security.TokenUser,
    )[0]
    sessions = set()
    for session in win32ts.WTSEnumerateSessions(server):
        if session["State"] != win32ts.WTSActive:
            continue
        session_id = session["SessionId"]
        query = win32ts.WTSQuerySessionInformation
        if query(server, session_id, win32ts.WTSClientProtocolType) != 2:
            continue
        name = query(server, session_id, win32ts.WTSUserName)
        domain = query(server, session_id, win32ts.WTSDomainName)
        if name:
            sid, _, _ = win32security.LookupAccountName(
                None, f"{domain}\\{name}" if domain else name
            )
            if sid == current_sid:
                sessions.add(session_id)
    return sessions, win32ts.ProcessIdToSessionId(os.getpid())


def connect_session(timeout: float = 120) -> int:
    """Reuse an active session or let mstsc use Windows-managed credentials."""
    if os.name != "nt":
        raise ValueError("RDP 运行仅支持 Windows")
    session_id = select_session(*_active_sessions())
    if session_id is not None:
        return session_id
    client = Path(os.environ["SYSTEMROOT"]) / "System32" / "mstsc.exe"
    with TemporaryDirectory(prefix="odh-rdp-client-") as directory:
        profile = os.path.join(directory, "OneDragon.rdp")
        with open(profile, "w", encoding="utf-16") as stream:
            stream.write(
                "full address:s:127.0.0.1\n"
                "screen mode id:i:1\n"
                "desktopwidth:i:1920\n"
                "desktopheight:i:1080\n"
                "dynamic resolution:i:0\n"
                "smart sizing:i:1\n"
                "desktopscalefactor:i:100\n"
                "devicescalefactor:i:100\n"
            )
        process = subprocess.Popen([str(client), profile, "/v:127.0.0.1"])
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            session_id = select_session(*_active_sessions())
            if session_id is not None:
                return session_id
            if process.poll() is not None:
                raise ValueError("远程桌面窗口已关闭，未建立 RDP 会话")
            time.sleep(0.5)
        raise TimeoutError("等待 RDP 登录超时")


@contextmanager
def scope_session(session_id):
    """Fail closed if the scheduler selected another desktop."""
    active, current = _active_sessions()
    if current != session_id or current not in active:
        raise ValueError("运行进程未进入指定的活动 RDP 会话")
    previous = os.environ.get(SESSION_SCOPE, None)
    os.environ[SESSION_SCOPE] = str(session_id)
    try:
        yield
    finally:
        if previous is None:
            del os.environ[SESSION_SCOPE]
        else:
            os.environ[SESSION_SCOPE] = previous


def run_in_session(session_id, command, cwd):
    """Wait for a one-off interactive task and clean up its registration."""
    import win32api
    from win32com.client.dynamic import Dispatch

    scheduler = Dispatch("Schedule.Service")
    scheduler.Connect()
    folder = scheduler.GetFolder("\\")
    name = f"OneDragon-RDP-{uuid4().hex}"
    definition = scheduler.NewTask(0)
    user = win32api.GetUserNameEx(2)  # NameSamCompatible
    definition.Principal.UserId = user
    definition.Principal.LogonType = 3  # TASK_LOGON_INTERACTIVE_TOKEN
    definition.Principal.RunLevel = 1  # TASK_RUNLEVEL_HIGHEST
    definition.Settings.DisallowStartIfOnBatteries = False
    definition.Settings.StopIfGoingOnBatteries = False
    definition.Settings.ExecutionTimeLimit = "PT0S"
    action = definition.Actions.Create(0)
    action.Path = command[0]
    action.Arguments = subprocess.list2cmdline(command[1:])
    action.WorkingDirectory = str(cwd)
    task = folder.RegisterTaskDefinition(name, definition, 2, None, None, 3, None)
    try:
        # Windows PowerShell marshals the optional RunEx values as the scheduler expects.
        powershell = (
            Path(os.environ["SYSTEMROOT"])
            / "System32/WindowsPowerShell/v1.0/powershell.exe"
        )
        script = (
            "$ErrorActionPreference='Stop';"
            "$s=New-Object -ComObject Schedule.Service;"
            "$s.Connect();"
            f"$t=$s.GetFolder('\\').GetTask('{name}');"
            f"$null=$t.RunEx($null,4,{int(session_id)},$null)"
        )
        result = subprocess.run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=20,
        )
        if result.returncode:
            raise RuntimeError("Windows 无法在指定 RDP 会话中启动任务")
        while task.State in (2, 4):  # queued or running
            if session_id not in _active_sessions()[0]:
                raise ValueError("RDP 会话已断开，本次运行已停止")
            time.sleep(0.5)
        result = task.LastTaskResult
        if result:
            raise RuntimeError(f"RDP 任务退出码 0x{result & 0xFFFFFFFF:08X}")
        return 0
    finally:
        try:
            if task.State in (2, 4):
                task.Stop(0)
        finally:
            folder.DeleteTask(name, 0)
