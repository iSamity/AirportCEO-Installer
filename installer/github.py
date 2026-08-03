"""Fetch the AirportCEO-Mod-Loader release and download the right asset.

Uses only urllib so there's no ``requests`` dependency to bundle.
"""

from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

# The mod loader we install into the game.
REPO = "Humoresque811/AirportCEO-Mod-Loader"
# This installer's own repo, used for the self-update check.
INSTALLER_REPO = "iSamity/AirportCEO-Installer"
_USER_AGENT = "AirportCEO-Mod-Installer (+https://github.com/iSamity/AirportCEO-Installer)"


class GitHubError(RuntimeError):
    pass


@dataclass
class Asset:
    name: str
    url: str
    size: int


@dataclass
class Release:
    tag: str
    assets: list[Asset]
    prerelease: bool = False
    html_url: str = ""

    def asset(self, name: str) -> Asset | None:
        for a in self.assets:
            if a.name.lower() == name.lower():
                return a
        return None


def _parse_version(tag: str) -> tuple[tuple[int, ...], bool]:
    """Turn a tag like 'v0.1.0-beta' into ((0,1,0), is_prerelease).

    A trailing '-...' suffix (beta/rc/etc.) marks a pre-release, which sorts
    *below* the same numeric version without a suffix.
    """
    t = tag.strip().lstrip("vV")
    core, _, suffix = t.partition("-")
    parts: list[int] = []
    for chunk in core.split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts), bool(suffix)


def is_newer(candidate: str, current: str) -> bool:
    """True if release tag ``candidate`` is a newer version than ``current``."""
    c_ver, c_pre = _parse_version(candidate)
    cur_ver, cur_pre = _parse_version(current)
    # Pad to equal length so (0,1) compares against (0,1,0).
    width = max(len(c_ver), len(cur_ver))
    c_ver += (0,) * (width - len(c_ver))
    cur_ver += (0,) * (width - len(cur_ver))
    if c_ver != cur_ver:
        return c_ver > cur_ver
    # Same numbers: a stable release is newer than a pre-release of it.
    return cur_pre and not c_pre


def _open(url: str, timeout: int = 30):
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT, "Accept": "application/octet-stream"})
    # Some corporate/dev machines have broken cert stores; fall back gracefully
    # only after trying the secure default.
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.URLError as e:  # pragma: no cover - environment dependent
        if isinstance(getattr(e, "reason", None), ssl.SSLError):
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            return urllib.request.urlopen(req, timeout=timeout, context=ctx)
        raise


def _get_json(url: str):
    req = urllib.request.Request(
        url, headers={"User-Agent": _USER_AGENT, "Accept": "application/vnd.github+json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 403:
            raise GitHubError("GitHub API rate limit hit. Try again in a few minutes.") from e
        if e.code == 404:
            raise GitHubError("No release found.") from e
        raise GitHubError(f"GitHub API error {e.code}: {e.reason}") from e
    except urllib.error.URLError as e:
        raise GitHubError(f"Could not reach GitHub: {e.reason}") from e


def _release_from_json(payload: dict) -> Release:
    assets = [
        Asset(name=a["name"], url=a["browser_download_url"], size=int(a.get("size", 0)))
        for a in payload.get("assets", [])
    ]
    return Release(
        tag=payload.get("tag_name", "unknown"),
        assets=assets,
        prerelease=bool(payload.get("prerelease", False)),
        html_url=payload.get("html_url", ""),
    )


def fetch_latest_release(repo: str = REPO) -> Release:
    """Newest full (non-pre) release via the /latest endpoint."""
    return _release_from_json(_get_json(f"https://api.github.com/repos/{repo}/releases/latest"))


def fetch_newest_release(repo: str) -> Release | None:
    """Newest release *including* pre-releases (the /latest endpoint hides those).

    Returns None if the repo has no releases at all.
    """
    payload = _get_json(f"https://api.github.com/repos/{repo}/releases?per_page=10")
    if not isinstance(payload, list) or not payload:
        return None
    # The list is newest-first; skip drafts.
    for entry in payload:
        if not entry.get("draft"):
            return _release_from_json(entry)
    return None


def check_self_update(current_version: str) -> Release | None:
    """Return the installer's newest release if it's newer than ``current_version``.

    Best-effort: returns None on any network/API error so it never blocks use.
    """
    try:
        newest = fetch_newest_release(INSTALLER_REPO)
    except GitHubError:
        return None
    if newest and is_newer(newest.tag, current_version):
        return newest
    return None


def download(asset: Asset, dest: Path, progress: Callable[[int, int], None] | None = None) -> Path:
    """Download ``asset`` to ``dest``. Calls ``progress(done, total)`` if given."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    total = asset.size or 0
    done = 0
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        with _open(asset.url) as resp, open(tmp, "wb") as f:
            if not total:
                length = resp.headers.get("Content-Length")
                total = int(length) if length else 0
            while True:
                chunk = resp.read(64 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    except urllib.error.URLError as e:
        raise GitHubError(f"Download failed: {e.reason}") from e
    tmp.replace(dest)
    return dest
