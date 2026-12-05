"""按声明优先级选择 GitHub 最新正式版的 Windows 安装包。"""

import logging
from fnmatch import fnmatchcase
from urllib.parse import quote

import requests

from src.config.script_resources import get_script_resources

logger = logging.getLogger(__name__)


def release_package(script_name: str) -> dict:
    resource = get_script_resources(script_name)
    if not resource or "download" not in resource:
        return {"kind": "unavailable", "reason": "该脚本尚未配置下载源"}
    source = resource["download"]
    repo = source["repo"]
    page = f"https://github.com/{repo}/releases"
    try:
        releases_url = f"https://api.github.com/repos/{repo}/releases"
        response = requests.get(f"{releases_url}/latest", timeout=(5, 12))
        if response.status_code == 404:
            response = requests.get(
                releases_url, params={"per_page": 10}, timeout=(5, 12)
            )
            response.raise_for_status()
            releases = response.json()
            if not isinstance(releases, list):
                raise ValueError("发布列表格式无效")
            release = next(
                (
                    item
                    for item in releases
                    if isinstance(item, dict)
                    and item.get("draft", None) is False
                    and item.get("prerelease", None) is False
                ),
                None,
            )
            if release is None:
                return {
                    "kind": "release_page",
                    "value": page,
                    "reason": f"{repo} 最近没有正式版",
                }
        else:
            response.raise_for_status()
            release = response.json()
    except (requests.RequestException, ValueError) as exc:
        return {
            "kind": "release_page",
            "value": page,
            "reason": f"查询 {repo} 正式版失败：{exc}",
        }
    if isinstance(release, dict):
        tag = release.get("tag_name", "")
        assets = release.get("assets", [])
        if isinstance(tag, str) and tag and isinstance(assets, list):
            files = [
                a
                for a in assets
                if isinstance(a, dict) and isinstance(a.get("name", None), str)
            ]
            for pattern in source["assets"]:
                for asset in files:
                    url = asset.get("browser_download_url", "")
                    if (
                        fnmatchcase(asset["name"].lower(), pattern.lower())
                        and isinstance(url, str)
                        and url.startswith("https://github.com/")
                    ):
                        return {
                            "kind": "asset",
                            "asset": asset,
                            "tag": tag,
                            "page": f"{page}/tag/{quote(tag, safe='')}",
                        }
            logger.warning(
                "%s %s 未匹配到可下载的附件，实际附件：%s",
                repo,
                tag,
                [a["name"] for a in files],
            )
            return {
                "kind": "release_page",
                "value": f"{page}/tag/{quote(tag, safe='')}",
                "reason": f"{repo} {tag} 没有匹配的 Windows 安装包",
            }
    return {
        "kind": "release_page",
        "value": page,
        "reason": f"{repo} 正式版信息格式无效",
    }


def download_target(script_name: str) -> dict:
    package = release_package(script_name)
    if package["kind"] == "asset":
        return {"kind": "url", "value": package["asset"]["browser_download_url"]}
    return package
