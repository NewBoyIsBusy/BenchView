"""Read-only version checks against this project's public GitHub releases."""

import http.client
import json
import re


VERSION = '1.0.3'
REPOSITORY = 'NewBoyIsBusy/BenchView'
_MAX_RESPONSE = 1_048_576


def version_info():
    """Local metadata only. Never use a link supplied by a release."""
    return {'version': VERSION, 'url': f'https://github.com/{REPOSITORY}/releases'}


def _version(tag):
    if not isinstance(tag, str) or not re.fullmatch(
            r'v?(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}', tag):
        raise ValueError
    return tuple(map(int, tag.removeprefix('v').split('.')))


def check_update():
    """Return metadata only. Never follow a release link or download binaries."""
    def result(status, message):
        return dict(version_info(), status=status, message=message)

    try:
        conn = http.client.HTTPSConnection('api.github.com', timeout=5)
        try:
            conn.request('GET', f'/repos/{REPOSITORY}/releases/latest', headers={
                'Accept': 'application/vnd.github+json',
                'User-Agent': 'BenchView',
                'X-GitHub-Api-Version': '2026-03-10',
            })
            response = conn.getresponse()
            if response.status == 404:
                return result('unpublished', '未找到公开的正式版本，请稍后查看发布页。')
            if response.status in (403, 429):
                return result('error', 'GitHub 暂时限制了访问，请稍后再试。')
            if response.status != 200:
                return result('error', f'GitHub 返回 HTTP {response.status}，请稍后再试。')
            data = response.read(_MAX_RESPONSE + 1)
        finally:
            conn.close()
        if len(data) > _MAX_RESPONSE:
            raise ValueError
        release = json.loads(data)
        if not isinstance(release, dict):
            raise ValueError
        if release.get('draft') or release.get('prerelease'):
            return result('unpublished', '暂无可用的正式版本。')
        tag = release.get('tag_name')
        latest, current = _version(tag), _version(VERSION)
    except TimeoutError:
        return result('error', '连接 GitHub 超时，请稍后重试。')
    except (OSError, http.client.HTTPException):
        return result('error', '无法连接 GitHub，请检查网络或手动查看发布页。')
    except (ValueError, RecursionError):
        return result('error', '无法识别 GitHub 发布版本，请手动查看发布页。')

    if latest > current:
        return dict(result('available', f'发现新版本 {tag}，可前往发布页下载。'), latest=tag)
    if latest < current:
        return result('current', f'当前版本高于公开版本 {tag}。')
    return result('current', '已是最新正式版本。')
