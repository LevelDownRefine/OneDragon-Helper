"""下载并安装官方脚本包，只有完整的安装才向表单返回启动路径。"""

import hashlib
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path, PureWindowsPath

import portalocker
import requests

from src.config.script_resources import get_script_resources
from src.service.script_download import release_package
from src.service.script_entry import find_entry
from src.service.script_service import example_scripts
from src.utils import get_root_dir
from src.utils.utils_sub_config import get_script_name


def _download(asset, package, report):
    size = asset["size"]
    received = 0
    digest = hashlib.sha256()
    failures = 0
    with package.open("xb") as output, requests.Session() as session:
        while received < size:
            end = min(received + 16 * 1024 * 1024, size) - 1
            headers = {
                "Range": f"bytes={received}-{end}",
                "Accept-Encoding": "identity",
            }
            try:
                with session.get(
                    asset["browser_download_url"],
                    headers=headers,
                    stream=True,
                    timeout=(10, 45),
                ) as response:
                    response.raise_for_status()
                    if response.status_code == 206:
                        if (
                            response.headers.get("Content-Range", "")
                            != f"bytes {received}-{end}/{size}"
                        ):
                            raise ValueError("下载区间与官方附件大小不符")
                    elif response.status_code == 200:
                        if received:
                            output.seek(0)
                            output.truncate()
                            digest = hashlib.sha256()
                            received = 0
                        end = size - 1
                    else:
                        raise ValueError(f"下载响应无效：HTTP {response.status_code}")
                    for chunk in response.iter_content(1024 * 1024):
                        received += len(chunk)
                        if received > end + 1:
                            raise ValueError("下载内容超过请求区间")
                        output.write(chunk)
                        digest.update(chunk)
                        report(received, size)
                    if received != end + 1:
                        raise requests.ConnectionError("下载中断")
            except requests.RequestException as exc:
                failures += 1
                if failures >= 4 or (
                    exc.response is not None and 400 <= exc.response.status_code < 500
                ):
                    raise ValueError(
                        f"官方下载失败（{type(exc).__name__}），请检查网络后重试"
                    ) from None
            else:
                failures = 0
    expected = asset.get("digest", None)
    if expected and expected != "sha256:" + digest.hexdigest():
        raise ValueError("安装包 SHA-256 校验失败")


def _member(root, name):
    path = PureWindowsPath(name)
    if (
        not path.parts
        or path.anchor
        or ".." in path.parts
        or any(
            part.endswith((" ", "."))
            or re.search(r'[<>:"|?*\x00-\x1f]', part)
            or PureWindowsPath(part).is_reserved()
            for part in path.parts
        )
    ):
        raise ValueError(f"安装包中包含无效路径：{name!r}")
    return root.joinpath(*path.parts)


def _extract(package, folder):
    if package.suffix == ".zip":
        with zipfile.ZipFile(package) as archive:
            for item in archive.infolist():
                path = _member(folder, item.filename)
                if stat.S_ISLNK(item.external_attr >> 16):
                    raise ValueError("安装包包含符号链接")
                if item.is_dir():
                    path.mkdir(parents=True, exist_ok=True)
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(item) as src, path.open("xb") as dst:
                        shutil.copyfileobj(src, dst, 1024 * 1024)
        return
    # Windows 自带的 bsdtar 解码 7z。按条目写入新目录，沿用 ZIP 的路径检查。
    tar = (
        Path(os.environ["SYSTEMROOT"]) / "System32" / "tar.exe"
        if os.name == "nt"
        else "bsdtar"
    )
    with subprocess.Popen(
        [tar, "-cf", "-", "--format=pax", "@" + str(package)],
        stdout=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as proc:
        assert proc.stdout is not None
        with proc.stdout, tarfile.open(fileobj=proc.stdout, mode="r|") as archive:
            for item in archive:
                path = _member(folder, item.name)
                if item.isdir():
                    path.mkdir(parents=True, exist_ok=True)
                elif item.isfile():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    stream = archive.extractfile(item)
                    assert stream is not None
                    with stream, path.open("xb") as output:
                        shutil.copyfileobj(stream, output, 1024 * 1024)
                else:
                    raise ValueError("安装包包含非普通文件")
        if proc.wait() != 0:
            raise ValueError("7z 安装包解压失败")


def _install_nsis(package, destination):
    if os.name != "nt":
        raise ValueError("此安装程序需要 Windows")
    # NSIS 要求 /D= 位于命令行末尾，含空格的目录也不加引号。
    subprocess.run(
        f'"{package}" /S /D={destination}', executable=str(package), check=True
    )


def _archive_root(path: Path) -> Path:
    """让解压、发布及临时目录清理共用 Windows 扩展长度路径。"""
    if os.name != "nt":
        return path
    absolute = os.path.abspath(path)
    if absolute.startswith("\\\\?\\"):
        return Path(absolute)
    if absolute.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + absolute[2:])
    return Path("\\\\?\\" + absolute)


def install_script(script_name, report):
    resource = get_script_resources(script_name)
    if not resource or "download" not in resource:
        raise ValueError("该脚本未配置官方下载源")
    release = release_package(script_name)
    if release["kind"] != "asset":
        return release
    asset = release["asset"]
    suffix = PureWindowsPath(asset["name"]).suffix.lower()
    if suffix not in {".7z", ".zip"} and not (
        suffix == ".exe" and resource["download"].get("exe_installer", "") == "nsis"
    ):
        return {
            "kind": "release_page",
            "reason": "此附件需要手动安装",
            "value": release["page"],
        }
    if not all(
        type(asset.get(key, None)) is int and asset[key] > 0 for key in ("size", "id")
    ):
        raise ValueError("官方附件信息缺少大小或编号")
    if suffix == ".exe" and not re.fullmatch(
        r"sha256:[a-f0-9]{64}", asset.get("digest", "") or ""
    ):
        raise ValueError("安装程序缺少官方 SHA-256 校验值")
    expected = next(
        item["script_path"]
        for item in example_scripts()
        if get_script_name(item) == script_name
    )
    cmd = resource.get("cmd_launcher", "")
    install_dir = Path(get_root_dir()) / "installed" / script_name
    root = install_dir if suffix == ".exe" else _archive_root(install_dir)
    root.mkdir(parents=True, exist_ok=True)
    version = str(asset["id"])
    target = root / version
    with portalocker.Lock(str(root / ".install.lock"), mode="a", timeout=0):
        # 中断过的安装目录可能已有配置。重试使用新目录，保留之前的文件。
        for candidate in (target, *sorted(root.glob(f"{version}-*"))):
            if (candidate / ".odh-installed").is_file():
                entry = Path(find_entry(expected, str(candidate), cmd))
                return {
                    "kind": "path",
                    "tag": release["tag"],
                    "value": str(install_dir / entry.relative_to(root)),
                }
        with tempfile.TemporaryDirectory(dir=root) as temp:
            work = Path(temp)
            package = work / ("package" + suffix)
            _download(asset, package, report)
            if target.exists():
                target = root / f"{version}-{work.name}"
            if suffix == ".exe":
                _install_nsis(package, target)
                path = Path(find_entry(expected, str(target), cmd))
                (target / ".odh-installed").touch()
            else:
                extracted = work / "content"
                extracted.mkdir()
                _extract(package, extracted)
                entry = Path(find_entry(expected, str(extracted), cmd))
                # 单一外层目录可以直接发布，缩短脚本自身运行时的资源路径。
                content = extracted
                if entry.parent != extracted and list(extracted.iterdir()) == [
                    entry.parent
                ]:
                    content = entry.parent
                (content / ".odh-installed").touch()
                content.rename(target)
                path = target / entry.relative_to(content)
    return {
        "kind": "path",
        "tag": release["tag"],
        "value": str(install_dir / path.relative_to(root)),
    }
