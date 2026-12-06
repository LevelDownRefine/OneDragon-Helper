"""Visible Windows RDP client for both packaged frontends."""

import base64
import json
import os
import subprocess
from pathlib import PureWindowsPath

_HOST = r"""
$ErrorActionPreference = 'Stop'
$connection = [Console]::In.ReadToEnd() | ConvertFrom-Json
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
Add-Type -ReferencedAssemblies System.Windows.Forms -TypeDefinition @'
using System.Windows.Forms;
public sealed class OneDragonRdpControl : AxHost
{
    public OneDragonRdpControl() : base("8B918B82-7985-4C24-89DF-C33AD2BBFBCD") {}
    public object Client { get { return GetOcx(); } }
}
'@
$form = New-Object Windows.Forms.Form
$form.Text = 'OneDragon-Helper - RDP (127.0.0.1)'
$form.ClientSize = New-Object Drawing.Size(960, 540)
$control = New-Object OneDragonRdpControl
$control.Dock = [Windows.Forms.DockStyle]::Fill
$form.Controls.Add($control)
$form.Add_Shown({
    try {
        $rdp = $control.Client
        $rdp.Server = '127.0.0.1'
        $rdp.DesktopWidth = [int]$connection.width
        $rdp.DesktopHeight = [int]$connection.height
        $rdp.ColorDepth = 32
        $settings = $rdp.AdvancedSettings9
        $settings.EnableCredSspSupport = $true
        $settings.AuthenticationLevel = [uint32]2
        $settings.SmartSizing = $true
        $settings.RedirectDrives = $false
        $settings.RedirectPrinters = $false
        $settings.RedirectClipboard = $false
        $settings.RedirectSmartCards = $false
        $credential = $connection.credential
        if ($credential -and $credential.password) {
            $name = $credential.user -split '\\', 2
            if ($name.Length -eq 2) {
                $rdp.Domain = $name[0]
                $rdp.UserName = $name[1]
            } else {
                $rdp.UserName = $name[0]
            }
            $settings.ClearTextPassword = $credential.password
            $script:connection.credential = $null
        }
        $rdp.Connect()
    } catch {
        [Console]::Error.WriteLine($_)
        $form.Close()
    }
})
try { [Windows.Forms.Application]::Run($form) }
finally { $form.Dispose() }
"""


_CREDENTIAL_TARGET = "OneDragon-Helper/RDP/127.0.0.1"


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
    powershell = (
        PureWindowsPath(os.environ["SYSTEMROOT"])
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    command = base64.b64encode(_HOST.encode("utf-16-le")).decode("ascii")
    width, height = resolution
    payload = json.dumps(
        {"credential": credential, "width": width, "height": height}
    ).encode("ascii")
    process = subprocess.Popen(
        [str(powershell), "-NoProfile", "-STA", "-EncodedCommand", command],
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdin=subprocess.PIPE,
    )
    assert process.stdin is not None
    with process.stdin:
        process.stdin.write(payload)
    return process
