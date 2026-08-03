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

REPO = "Humoresque811/AirportCEO-Mod-Loader"
LATEST_RELEASE_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
_USER_AGENT = "AirportCEO-Mod-Installer (+https://github.com/Humoresque811/AirportCEO-Mod-Loader)"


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

    def asset(self, name: str) -> Asset | None:
        for a in self.assets:
            if a.name.lower() == name.lower():
                return a
        return None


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


def fetch_latest_release() -> Release:
    req = urllib.request.Request(
        LATEST_RELEASE_URL,
        headers={"User-Agent": _USER_AGENT, "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 403:
            raise GitHubError("GitHub API rate limit hit. Try again in a few minutes.") from e
        raise GitHubError(f"GitHub API error {e.code}: {e.reason}") from e
    except urllib.error.URLError as e:
        raise GitHubError(f"Could not reach GitHub: {e.reason}") from e

    assets = [
        Asset(name=a["name"], url=a["browser_download_url"], size=int(a.get("size", 0)))
        for a in payload.get("assets", [])
    ]
    return Release(tag=payload.get("tag_name", "unknown"), assets=assets)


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
