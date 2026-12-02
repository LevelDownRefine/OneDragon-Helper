"""按声明优先级选择 GitHub 最新正式版的 Windows 安装包。"""

from fnmatch import fnmatchcase
from urllib.parse import quote

import requests

from src.config.script_resources import get_script_resources


def download_target(script_name: str) -> dict:
    resource = get_script_resources(script_name)
    if not resource or "download" not in resource:
        return {"kind": "unavailable", "reason": "该脚本尚未配置下载源"}
    source = resource["download"]
    repo = source["repo"]
    try:
        response = requests.get(
            f"https://api.github.com/repos/{repo}/releases/latest", timeout=(5, 12)
        )
        response.raise_for_status()
        release = response.json()
    except (requests.RequestException, ValueError) as exc:
        return {"kind": "unavailable", "reason": f"查询 {repo} 正式版失败：{exc}"}
    if isinstance(release, dict):
        tag = release.get("tag_name", "")
        assets = release.get("assets", [])
        if isinstance(tag, str) and tag and isinstance(assets, list):
            for pattern in source["assets"]:
                for asset in assets:
                    filename = asset.get("name", "") if isinstance(asset, dict) else ""
                    if isinstance(filename, str) and fnmatchcase(
                        filename.lower(), pattern.lower()
                    ):
                        return {
                            "kind": "url",
                            "value": f"https://github.com/{repo}/releases/download/{quote(tag, safe='')}/{quote(filename, safe='')}",
                        }
    return {
        "kind": "unavailable",
        "reason": f"{repo} 最新正式版没有匹配的 Windows 安装包",
    }
