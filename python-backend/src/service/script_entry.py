"""按已配置的启动文件名查找本机安装。"""

import logging
import os
import re
import sys
from pathlib import Path, PureWindowsPath

from src.service.script_service import InvalidScript
from src.utils.utils_shortcut import read_shortcut

logger = logging.getLogger(__name__)


def _shortcut_roots():
    if sys.platform != "win32":
        return
    from pywintypes import com_error
    from win32com.shell import shell, shellcon

    for folder, recursive in (
        (shellcon.CSIDL_DESKTOPDIRECTORY, False),
        (shellcon.CSIDL_COMMON_DESKTOPDIRECTORY, False),
        (shellcon.CSIDL_PROGRAMS, True),
        (shellcon.CSIDL_COMMON_PROGRAMS, True),
    ):
        try:
            yield Path(shell.SHGetFolderPath(0, folder, 0, 0)), recursive
        except com_error as exc:
            logger.warning("无法读取系统文件夹 %s：%s", folder, exc)


def _shortcut_targets(names):
    filenames = {name.casefold() for name in names}
    for root, recursive in _shortcut_roots():
        links = root.rglob("*.lnk") if recursive else root.glob("*.lnk")
        for link in links:
            try:
                target, arguments, working_dir = read_shortcut(str(link))
                path = Path(os.path.expandvars(target))
                if path.name.casefold() == "cmd.exe":
                    command = re.fullmatch(
                        r'/c\s+(?:"([^"]+)"|([^\s"]+))',
                        arguments.strip(),
                        re.IGNORECASE,
                    )
                    if not command:
                        continue
                    path = Path(os.path.expandvars(working_dir)) / (
                        command[1] or command[2]
                    )
                if (
                    path.name.casefold() in filenames
                    and path.is_absolute()
                    and path.is_file()
                ):
                    yield path
            except (OSError, ValueError) as exc:
                logger.debug("无法读取快捷方式 %s：%s", link, exc)


def _directory_targets(root: Path, names):
    if not root.is_absolute() or not root.is_dir():
        raise InvalidScript("请选择有效的安装目录")
    try:
        folders = [
            root,
            *(
                item
                for item in root.iterdir()
                if item.is_dir() and not item.is_symlink()
            ),
        ]
        for folder in folders:
            for name in names:
                candidate = folder / name
                if candidate.is_file():
                    yield candidate
    except OSError as exc:
        raise InvalidScript(f"无法读取安装目录：{exc}") from exc


def find_entry(configured_path: str, directory: str, cmd_launcher: str = "") -> str:
    name = PureWindowsPath(configured_path).name
    if cmd_launcher:
        names = (cmd_launcher, str(PureWindowsPath(cmd_launcher).with_suffix(".exe")))
    elif name.casefold().endswith(".exe"):
        names = (name,)
    else:
        raise InvalidScript("该脚本没有可识别的启动文件名")
    if not isinstance(directory, str):
        raise InvalidScript("安装目录必须是路径文本")
    candidates = (
        _directory_targets(Path(directory), names)
        if directory
        else _shortcut_targets(names)
    )
    matches = set(candidates)
    name = " / ".join(names)
    if not matches:
        where = "所选目录及其一级子目录" if directory else "桌面和开始菜单的快捷方式"
        raise InvalidScript(
            f"在{where}中找不到 {name}，请指定安装目录或手动选择启动文件"
        )
    if len(matches) > 1:
        raise InvalidScript(
            f"找到多个 {name}，请指定其中一个安装目录或手动选择启动文件"
        )
    return str(matches.pop())
