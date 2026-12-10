"""Windows RDP client launched through mstsc for both packaged frontends."""

import logging
import os
import subprocess
import tempfile
from pathlib import PureWindowsPath

logger = logging.getLogger(__name__)

_CREDENTIAL_TARGET = "OneDragon-Helper/RDP/127.0.0.1"

# 本机回环连接：disableconnectionsharing 创建独立会话，避免重连当前控制台；
# authentication level 0 跳过自签名证书的发布者警告。
_RDP_PROFILE = """\
full address:s:127.0.0.1
username:s:{user}
prompt for credentials:i:0
authentication level:i:0
enablecredsspsupport:i:1
disableconnectionsharing:i:1
screen mode id:i:1
desktopwidth:i:{width}
desktopheight:i:{height}
session bpp:i:32
smart sizing:i:1
redirectclipboard:i:0
redirectdrives:i:0
redirectprinters:i:0
redirectsmartcards:i:0
audiomode:i:2
password 51:b:{password}
"""


def _protect_password(password):
    import win32crypt

    blob = win32crypt.CryptProtectData(
        password.encode("utf-16-le"), None, None, None, None, 0
    )
    return blob.hex()


def _write_rdp_profile(credential, resolution):
    assert "user" in credential
    assert "password" in credential
    width, height = resolution
    content = _RDP_PROFILE.format(
        user=credential["user"],
        width=width,
        height=height,
        password=_protect_password(credential["password"]),
    )
    with tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-16",
        newline="\r\n",
        prefix="odh-rdp-",
        suffix=".rdp",
        delete=False,
    ) as handle:
        handle.write(content)
        name = handle.name
    return name


def local_credentials():
    import pywintypes
    import win32cred
    import winerror

    for target in (_CREDENTIAL_TARGET, "TERMSRV/127.0.0.1"):
        try:
            entry = win32cred.CredRead(target, win32cred.CRED_TYPE_GENERIC)
        except pywintypes.error as exc:
            if exc.winerror in (winerror.ERROR_NOT_FOUND, winerror.ERROR_ACCESS_DENIED):
                continue
            raise
        blob = entry["CredentialBlob"]
        password = (
            blob.decode("utf-16-le").rstrip("\0") if isinstance(blob, bytes) else blob
        )
        if entry["UserName"] and password:
            return {"user": entry["UserName"], "password": password}, False
    try:
        user, password, save = win32cred.CredUIPromptForCredentials(
            _CREDENTIAL_TARGET,
            0,
            None,
            None,
            False,
            win32cred.CREDUI_FLAGS_GENERIC_CREDENTIALS
            | win32cred.CREDUI_FLAGS_ALWAYS_SHOW_UI
            | win32cred.CREDUI_FLAGS_EXPECT_CONFIRMATION
            | win32cred.CREDUI_FLAGS_SHOW_SAVE_CHECK_BOX,
            {
                "CaptionText": "OneDragon-Helper",
                "MessageText": "登录本机远程桌面 127.0.0.1，请输入 Windows 账号和密码。",
            },
        )
    except pywintypes.error as exc:
        if exc.winerror == winerror.ERROR_CANCELLED:
            raise ValueError("已取消本机 RDP 登录") from None
        raise
    return {"user": user, "password": password}, save


def confirm_credentials(connected):
    import win32cred

    win32cred.CredUIConfirmCredentials(_CREDENTIAL_TARGET, connected)


def open_local_client(credential, *, resolution):
    profile = _write_rdp_profile(credential, resolution)
    mstsc = PureWindowsPath(os.environ["SYSTEMROOT"]) / "System32/mstsc.exe"
    process = subprocess.Popen([str(mstsc), profile])
    process.odh_rdp_file = profile
    return process


def cleanup_local_client(process):
    profile = getattr(process, "odh_rdp_file", None)
    if isinstance(profile, str):
        try:
            os.unlink(profile)
        except OSError:
            logger.debug("无法删除临时 RDP 配置: %s", profile, exc_info=True)
