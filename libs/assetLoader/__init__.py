"""Load Mesh's template and static assets.

Paths are resolved relative to this file, so the server can be started from
any working directory. Files are cached and re-read when their mtime changes,
which keeps edits visible without a restart.
"""

from __future__ import annotations

from pathlib import Path

ASSET_DIR = Path(__file__).resolve().parents[2] / "assets"

_FILES = {
    "template": "explorer.html",
    "style": "css/style.css",
    "script": "js/post-script.js",
}

_cache = {}


def _load(key: str) -> str:
    path = ASSET_DIR / _FILES[key]
    try:
        stamp = path.stat().st_mtime_ns
    except OSError as exc:
        raise RuntimeError(f"Mesh asset is missing: {path}") from exc

    cached = _cache.get(key)
    if cached is None or cached[0] != stamp:
        cached = (stamp, path.read_text(encoding="utf-8"))
        _cache[key] = cached
    return cached[1]


def template() -> str:
    return _load("template")


def style() -> str:
    return _load("style")


def script() -> str:
    return _load("script")
