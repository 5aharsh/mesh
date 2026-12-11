"""Map Mesh's URLs onto filesystem paths.

URLs expose absolute paths in POSIX form:

    /                       home: the drive list on Windows, "/" elsewhere
    /C:/Users/ada/          a Windows drive
    /home/ada/              a POSIX path

When Mesh is started with ``--root`` the URL namespace is rebased onto that
folder (``/`` is the root, ``/sub/`` is root/sub) and every resolved path is
checked so it cannot escape the root.
"""

from __future__ import annotations

import os
import posixpath
import re
import string
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, unquote

WINDOWS = os.name == "nt"

_DRIVE_URL = re.compile(r"^/([A-Za-z]):(/.*)?$")


class InvalidPath(ValueError):
    """A request path that cannot be mapped to a safe filesystem location."""


@dataclass(frozen=True)
class Entry:
    """One child of a directory."""

    name: str
    is_dir: bool
    is_link: bool
    is_broken: bool = False


@dataclass(frozen=True)
class Crumb:
    """One step of the breadcrumb trail."""

    label: str
    url: str


def quote_segment(name: str) -> str:
    """Quote a single path component for use inside a URL path."""
    return quote(name, safe="", errors="surrogatepass")


def scan_directory(path) -> list[Entry]:
    """List a directory, folders first, then case-insensitive by name."""
    entries = []
    with os.scandir(path) as iterator:
        for child in iterator:
            try:
                is_link = child.is_symlink()
                is_dir = child.is_dir()
                is_broken = is_link and not is_dir and not child.is_file()
            except OSError:
                is_link = False
                is_dir = False
                is_broken = False
            entries.append(Entry(child.name, is_dir, is_link, is_broken))
    entries.sort(key=lambda entry: (not entry.is_dir, entry.name.casefold()))
    return entries


class Roots:
    """The set of paths Mesh is allowed to serve."""

    def __init__(self, root=None):
        self.root = None
        if root:
            candidate = Path(os.path.expanduser(str(root)))
            if not candidate.is_dir():
                raise InvalidPath(f"not a folder: {candidate}")
            self.root = candidate.resolve()
        self._drives = None

    def description(self) -> str:
        """Human-readable summary of what is being served."""
        if self.root is not None:
            return f"{self.root} (restricted to this folder)"
        return "your drives" if WINDOWS else "the whole filesystem"

    @property
    def home_path(self):
        """The folder behind ``/``, or None when home is the drive list."""
        if self.root is not None:
            return self.root
        return None if WINDOWS else Path("/")

    def drives(self) -> list[Path]:
        """Existing Windows drives (empty elsewhere). Cached for the process."""
        if not WINDOWS:
            return []
        if self._drives is None:
            found = []
            lister = getattr(os, "listdrives", None)
            if lister is not None:
                try:
                    found = [Path(item) for item in lister()]
                except OSError:
                    found = []
            if not found:
                for letter in string.ascii_uppercase:
                    candidate = "%s:\\" % letter
                    try:
                        if os.path.exists(candidate):
                            found.append(Path(candidate))
                    except OSError:
                        continue
            self._drives = found
        return list(self._drives)

    # -- URL -> path ---------------------------------------------------
    def resolve(self, url_path: str) -> Path:
        """Turn a request path into a filesystem path, or raise InvalidPath."""
        decoded = unquote(url_path, errors="surrogatepass")
        if "\x00" in decoded:
            raise InvalidPath("path contains a NUL byte")

        if self.root is not None:
            # Anchor the path so ".." and "//" cannot climb out of the URL space.
            normalised = posixpath.normpath("/" + decoded.lstrip("/"))
            pieces = [p for p in normalised.split("/") if p not in ("", ".")]
            try:
                resolved = self.root.joinpath(*pieces).resolve()
            except (OSError, RuntimeError) as exc:
                raise InvalidPath(str(exc)) from exc
            if resolved != self.root and self.root not in resolved.parents:
                raise InvalidPath("path escapes the configured root")
            return resolved

        if WINDOWS:
            normalised = posixpath.normpath("/" + decoded.lstrip("/"))
            match = _DRIVE_URL.match(normalised)
            if not match:
                raise InvalidPath("expected a drive path such as /C:/Users")
            drive = match.group(1).upper() + ":"
            available = {str(item)[:2].upper() for item in self.drives()}
            if available and drive not in available:
                raise InvalidPath(f"drive {drive} is not available")
            return Path(drive + (match.group(2) or "/"))

        return Path(posixpath.normpath("/" + decoded.lstrip("/")))

    # -- path -> URL ---------------------------------------------------
    def inside(self, path) -> bool:
        """True when ``path`` is servable under the configured root."""
        if self.root is None:
            return True
        try:
            resolved = Path(path).resolve()
        except (OSError, RuntimeError):
            return False
        return resolved == self.root or self.root in resolved.parents

    def url_for_dir(self, path) -> str:
        return self._url_for(path, directory=True)

    def url_for_file(self, path) -> str:
        return self._url_for(path, directory=False)

    def _url_for(self, path, directory: bool) -> str:
        path = Path(path)
        if self.root is not None:
            # Lexical: callers pass paths that already live under the root.
            relative = path.relative_to(self.root)
            pieces = [] if str(relative) == "." else list(relative.parts)
            url = "/" + "".join(quote_segment(piece) + "/" for piece in pieces)
        elif WINDOWS:
            raw = str(path).replace("\\", "/")
            drive, _, rest = raw.partition(":")
            pieces = [piece for piece in rest.split("/") if piece]
            url = "/" + drive.upper() + ":/" + "".join(
                quote_segment(piece) + "/" for piece in pieces
            )
        else:
            pieces = [piece for piece in str(path).split("/") if piece]
            url = "/" + "".join(quote_segment(piece) + "/" for piece in pieces)

        if not directory:
            return url[:-1] or "/"
        return url

    # -- navigation ----------------------------------------------------
    def crumbs(self, path) -> list[Crumb]:
        """Breadcrumb trail from Home to ``path``."""
        path = Path(path)
        out = [Crumb("Home", "/")]

        if self.root is not None:
            relative = path.relative_to(self.root)
            pieces = [] if str(relative) == "." else list(relative.parts)
        elif WINDOWS:
            raw = str(path).replace("\\", "/")
            drive, _, rest = raw.partition(":")
            pieces = [piece for piece in rest.split("/") if piece]
            if drive:
                drive = drive.upper() + ":"
                out.append(Crumb(drive, "/" + drive + "/"))
        else:
            pieces = [piece for piece in str(path).split("/") if piece]

        url = out[-1].url
        for piece in pieces:
            url += quote_segment(piece) + "/"
            out.append(Crumb(piece, url))
        return out

    def parent_url(self, path):
        """URL of the parent folder, or None at the top of the tree."""
        crumbs = self.crumbs(path)
        return crumbs[-2].url if len(crumbs) > 1 else None
