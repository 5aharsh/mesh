"""The Mesh HTTP handler: browse folders, search them, launch files.

Files are never served or launched by a GET. Every launch is a POST to
``/__open`` that must carry the per-process form token and come from a
same-origin page, which stops other websites (and link prefetchers) from
running programs on this machine.
"""

from __future__ import annotations

import hmac
import ipaddress
import os
import secrets
import subprocess
import sys
import time
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import assetLoader, render
from .paths import Crumb, InvalidPath, Roots, scan_directory

# Fallback token so handler instances share one even without an explicit token.
DEFAULT_TOKEN = secrets.token_urlsafe(32)

MAX_FORM_BYTES = 64 * 1024
MAX_SEARCH_RESULTS = 500
MAX_SEARCH_VISITS = 200_000
SEARCH_TIME_BUDGET = 5.0
SEARCH_TERM_LIMIT = 120

# Folders skipped by "Everywhere" search: package caches and pseudo filesystems.
PRUNED_DIRS = frozenset(
    {
        ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv",
        ".tox", ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist", "build",
        ".idea", ".vscode", "$RECYCLE.BIN", "System Volume Information",
        "proc", "sys", "dev",
    }
)

# Clicking one of these asks for confirmation first: they can run code.
DANGEROUS_SUFFIXES = (
    ".app", ".bas", ".bat", ".cmd", ".com", ".command", ".cpl", ".exe", ".gadget",
    ".hta", ".inf", ".ins", ".isp", ".jar", ".js", ".jse", ".lnk", ".lua", ".msc",
    ".msi", ".msp", ".mst", ".php", ".pif", ".pl", ".ps1", ".psm1", ".py", ".pyw",
    ".rb", ".reg", ".scr", ".sh", ".vb", ".vbe", ".vbs", ".wsf", ".wsh",
)


def looks_executable(name: str) -> bool:
    lowered = name.lower()
    return any(lowered.endswith(suffix) for suffix in DANGEROUS_SUFFIXES)


def launch(path: Path):
    """Open ``path`` in its default program. Returns an error string or None."""
    try:
        if sys.platform == "win32":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(
                ["open", str(path)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        else:
            subprocess.Popen(
                ["xdg-open", str(path)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
    except FileNotFoundError:
        return "no program launcher was found (install xdg-open)"
    except OSError as exc:
        return str(exc)
    return None


def search_tree(bases, term: str, recursive: bool):
    """Find names containing ``term``. Returns (paths, truncated)."""
    needle = term.casefold()
    results = []

    if not recursive:
        for base in bases:
            try:
                entries = scan_directory(base)
            except OSError:
                continue
            for entry in entries:
                if needle in entry.name.casefold():
                    results.append(Path(base) / entry.name)
        return results, False

    deadline = time.monotonic() + SEARCH_TIME_BUDGET
    visited = 0
    truncated = False
    for base in bases:
        if truncated:
            break
        walker = os.walk(base, followlinks=False, onerror=lambda error: None)
        for dirpath, dirnames, filenames in walker:
            dirnames[:] = [name for name in dirnames if name not in PRUNED_DIRS]
            visited += len(dirnames) + len(filenames)
            for name in dirnames + filenames:
                if needle in name.casefold():
                    results.append(Path(dirpath) / name)
                    if len(results) >= MAX_SEARCH_RESULTS:
                        results.sort(key=lambda item: str(item).casefold())
                        return results, True
            if visited >= MAX_SEARCH_VISITS or time.monotonic() > deadline:
                truncated = True
                break

    results.sort(key=lambda item: str(item).casefold())
    return results, truncated


class FilerHandler(BaseHTTPRequestHandler):
    """Serve one browser view per request. No state is kept between requests."""

    server_version = "Mesh/2.0"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    # Give up on a client that stops talking mid-request.
    timeout = 30

    def version_string(self) -> str:
        """Do not advertise the Python version to clients."""
        return self.server_version

    def __init__(self, *args, roots: Roots = None, token: str = None, **kwargs):
        self.roots = roots or Roots()
        self.token = token or DEFAULT_TOKEN
        self._post_body_read = False
        super().__init__(*args, **kwargs)

    # -- request entry points ------------------------------------------
    def do_GET(self):
        self._handle_browse(send_body=True)

    def do_HEAD(self):
        self._handle_browse(send_body=False)

    def do_POST(self):
        try:
            if not self._client_allowed() or not self._host_allowed():
                self._error(HTTPStatus.FORBIDDEN, "This request was blocked.",
                            close=True)
                return
            if unquote(urlsplit(self.path).path, errors="surrogatepass") != "/__open":
                self._error(HTTPStatus.NOT_FOUND, "Unknown endpoint.", close=True)
                return
            if not self._origin_allowed():
                self._error(
                    HTTPStatus.FORBIDDEN,
                    "Cross-site requests cannot open files. Use the Mesh page.",
                    close=True,
                )
                return
            self._open_file()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except InvalidPath as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc), close=not self._post_body_read)
        except PermissionError:
            self._error(HTTPStatus.FORBIDDEN, "No permission to open that file.",
                        close=not self._post_body_read)
        except Exception:
            traceback.print_exc()
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Something went wrong.",
                        close=not self._post_body_read)

    # -- routing -------------------------------------------------------
    def _handle_browse(self, send_body: bool):
        try:
            if not self._client_allowed() or not self._host_allowed():
                self._error(HTTPStatus.FORBIDDEN, "This request was blocked.",
                            send_body=send_body, close=True)
                return
            parsed = urlsplit(self.path)
            route = unquote(parsed.path, errors="surrogatepass")
            if route == "/__search":
                self._search(parse_qs(parsed.query, keep_blank_values=True), send_body)
            elif route == "/__open":
                self._error(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    "Opening a file needs a POST from the Mesh page.",
                    send_body=send_body,
                )
            else:
                self._browse(route, send_body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except InvalidPath as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc), send_body=send_body)
        except PermissionError:
            self._error(HTTPStatus.FORBIDDEN,
                        "No permission to read that location.", send_body=send_body)
        except FileNotFoundError:
            self._error(HTTPStatus.NOT_FOUND, "That path does not exist.",
                        send_body=send_body)
        except Exception:
            traceback.print_exc()
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Something went wrong.",
                        send_body=send_body)

    def _browse(self, route: str, send_body: bool):
        if route == "/" and self.roots.home_path is None:
            self._render_drives(send_body)
            return

        path = self.roots.resolve(route)
        if path.is_dir():
            if not route.endswith("/"):
                self._redirect(self.roots.url_for_dir(path))
                return
            self._render_directory(path, send_body)
        elif path.is_file():
            self._error(
                HTTPStatus.METHOD_NOT_ALLOWED,
                "Pick the file from the folder view to open it in its program.",
                send_body=send_body,
            )
        else:
            self._error(HTTPStatus.NOT_FOUND,
                        f"No such folder: {path}", send_body=send_body)

    # -- pages ---------------------------------------------------------
    def _render_drives(self, send_body: bool):
        drives = self.roots.drives()
        items = [
            render.folder_item(
                str(drive)[:2].upper(), self.roots.url_for_dir(drive), kind="drive"
            )
            for drive in drives
        ]
        if not items:
            listing = (
                '<ul class="directory-list" id="directory-list"></ul>'
                + render.empty_block("No drives were found.")
            )
        else:
            listing = '<ul class="directory-list" id="directory-list">%s</ul>' % (
                "".join(items)
            )

        self._send_page(
            title="Home",
            crumbs=[Crumb("Home", "/")],
            listing=listing,
            search=render.search_form("/", mode="all", show_scope=False),
            status_text="%d drive%s" % (len(items), "" if len(items) == 1 else "s"),
            send_body=send_body,
        )

    def _render_directory(self, path: Path, send_body: bool):
        entries = scan_directory(path)
        items = []
        for entry in entries:
            child = path / entry.name
            if entry.is_broken:
                items.append(render.blocked_item(entry.name, reason="broken link"))
                continue
            if entry.is_link and not self.roots.inside(child):
                # A symlink that leaves the configured root: show it, but do not
                # hand out a link that would only fail when followed.
                items.append(render.blocked_item(entry.name))
                continue
            if entry.is_dir:
                kind = "link" if entry.is_link else "folder"
                items.append(
                    render.folder_item(
                        entry.name, self.roots.url_for_dir(child), kind=kind
                    )
                )
            else:
                items.append(
                    render.file_item(
                        entry.name,
                        self.roots.url_for_file(child),
                        danger=looks_executable(entry.name),
                    )
                )

        if items:
            listing = '<ul class="directory-list" id="directory-list">%s</ul>' % (
                "".join(items)
            )
        else:
            listing = (
                '<ul class="directory-list" id="directory-list"></ul>'
                + render.empty_block("This folder is empty.")
            )

        crumbs = self.roots.crumbs(path)
        title = crumbs[-1].label if len(crumbs) > 1 else "Home"
        count = len(items)
        self._send_page(
            title=title,
            crumbs=crumbs,
            listing=listing,
            search=render.search_form(self.roots.url_for_dir(path)),
            status_text="%d item%s" % (count, "" if count == 1 else "s"),
            send_body=send_body,
        )

    def _search(self, query, send_body: bool):
        term = " ".join((query.get("q") or [""])[0].split())[:SEARCH_TERM_LIMIT]
        mode = (query.get("mode") or ["this"])[0]
        if mode not in ("this", "all"):
            mode = "this"
        scope_url = (query.get("scope") or ["/"])[0]

        if scope_url == "/" and self.roots.home_path is None:
            # Home on Windows is a drive list, so "this folder" cannot apply.
            bases = self.roots.drives()
            recursive = True
            scope_crumbs = [Crumb("Home", "/")]
        else:
            base = self.roots.resolve(scope_url)
            if not base.is_dir():
                raise InvalidPath("the search scope is not a folder")
            bases = [base]
            recursive = mode == "all"
            scope_crumbs = self.roots.crumbs(base)

        show_scope = not (scope_url == "/" and self.roots.home_path is None)

        if not term:
            self._send_page(
                title="Search",
                crumbs=scope_crumbs + [Crumb("Search", scope_url)],
                listing='<ul class="directory-list" id="directory-list"></ul>'
                + render.empty_block("Type a name to search for."),
                search=render.search_form(scope_url, mode=mode, show_scope=show_scope),
                status_text="",
                send_body=send_body,
            )
            return

        results, truncated = search_tree(bases, term, recursive)
        single_base = bases[0] if len(bases) == 1 else None

        items = []
        for path in results:
            parent = path.parent
            if single_base is not None:
                try:
                    relative = parent.relative_to(single_base)
                    sub = "." if str(relative) == "." else str(relative)
                except ValueError:
                    sub = str(parent)
            else:
                sub = str(parent)
            if path.is_symlink() and not self.roots.inside(path):
                items.append(render.blocked_item(path.name, sub=sub))
                continue
            try:
                is_dir = path.is_dir()
            except OSError:
                is_dir = False
            if is_dir:
                items.append(
                    render.folder_item(
                        path.name,
                        self.roots.url_for_dir(path),
                        sub=sub,
                        hint=str(parent),
                    )
                )
            else:
                items.append(
                    render.file_item(
                        path.name,
                        self.roots.url_for_file(path),
                        danger=looks_executable(path.name),
                        sub=sub,
                        hint=str(parent),
                    )
                )

        if items:
            listing = '<ul class="directory-list" id="directory-list">%s</ul>' % (
                "".join(items)
            )
        else:
            listing = (
                '<ul class="directory-list" id="directory-list"></ul>'
                + render.empty_block(f'Nothing matched “{term}”.')
            )

        count = len(items)
        summary = '%d match%s for “%s”' % (
            count, "" if count == 1 else "es", term
        )
        if truncated:
            summary += " (stopped early, narrow the scope for full results)"

        self._send_page(
            title="Search: %s" % term,
            crumbs=scope_crumbs + [Crumb("Search", scope_url)],
            listing=listing,
            search=render.search_form(
                scope_url, mode=mode, term=term, show_scope=show_scope
            ),
            status_text=summary,
            send_body=send_body,
        )

    # -- launching -----------------------------------------------------
    def _open_file(self):
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type != "application/x-www-form-urlencoded":
            self._error(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                "Expected a form submission.",
                close=True,
            )
            return

        try:
            length = int(self.headers.get("Content-Length") or "")
        except ValueError:
            self._error(HTTPStatus.LENGTH_REQUIRED, "Expected a request body.", close=True)
            return
        if length < 0 or length > MAX_FORM_BYTES:
            self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                        "That form submission is too large.", close=True)
            return

        body = self.rfile.read(length) if length else b""
        self._post_body_read = True
        try:
            encoded = body.decode("utf-8")
        except UnicodeDecodeError:
            self._error(HTTPStatus.BAD_REQUEST, "Malformed form body.")
            return

        form = parse_qs(encoded, keep_blank_values=True)
        submitted = (form.get("token") or [""])[0]
        # compare_digest only accepts ASCII str, so compare bytes.
        if not hmac.compare_digest(
            submitted.encode("utf-8", "surrogatepass"), self.token.encode()
        ):
            self._error(
                HTTPStatus.FORBIDDEN,
                "This page is out of date. Reload Mesh and try again.",
            )
            return

        target = (form.get("path") or [""])[0]
        if not target:
            self._error(HTTPStatus.BAD_REQUEST, "No file was selected.")
            return

        path = self.roots.resolve(target)
        if path.is_dir():
            self._error(HTTPStatus.BAD_REQUEST, "Folders cannot be opened as files.")
            return
        if not path.is_file():
            self._error(HTTPStatus.NOT_FOUND, "That file no longer exists.")
            return

        failure = launch(path)
        if failure:
            self._error(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                f"Could not open {path.name}: {failure}",
            )
            return

        self._redirect(self.roots.url_for_dir(path.parent), code=HTTPStatus.SEE_OTHER)

    # -- responses -----------------------------------------------------
    def _send_page(
        self,
        *,
        title: str,
        crumbs,
        listing: str,
        search: str = "",
        status_text: str = "",
        status: HTTPStatus = HTTPStatus.OK,
        send_body: bool = True,
        include_token: bool = True,
    ):
        nonce = secrets.token_urlsafe(16)
        body = render.page(
            template=assetLoader.template(),
            style=assetLoader.style(),
            script=assetLoader.script(),
            nonce=nonce,
            token=self.token if include_token else "",
            title=title,
            crumbs=crumbs,
            search=search,
            status=render.status_line(status_text),
            listing=listing,
        )
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'nonce-{0}'; script-src 'nonce-{0}'; "
            "img-src 'self' data:; form-action 'self'; base-uri 'none'; "
            "frame-ancestors 'none'".format(nonce),
        )
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if send_body:
            self.wfile.write(body)

    def _redirect(self, location: str, code: HTTPStatus = HTTPStatus.MOVED_PERMANENTLY):
        self.send_response(code)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _error(
        self,
        status: HTTPStatus,
        message: str,
        send_body: bool = True,
        close: bool = False,
    ):
        if close:
            self.close_connection = True
        title = "%d %s" % (status.value, status.phrase)
        self._send_page(
            status=status,
            title=title,
            crumbs=[Crumb("Home", "/")],
            listing=render.empty_block(message, title=title),
            send_body=send_body,
            include_token=False,
        )

    # -- request guards ------------------------------------------------
    def _client_allowed(self) -> bool:
        if getattr(self.server, "allow_remote", False):
            return True
        try:
            address = ipaddress.ip_address(self.client_address[0])
        except ValueError:
            return False
        if address.is_loopback:
            return True
        mapped = getattr(address, "ipv4_mapped", None)
        return bool(mapped and mapped.is_loopback)

    def _host_allowed(self) -> bool:
        if getattr(self.server, "allow_remote", False):
            return True
        host = self.headers.get("Host") or ""
        try:
            hostname = urlsplit("//" + host).hostname
        except ValueError:
            return False
        if not hostname:
            return False
        return hostname.strip("[]").lower() in {"127.0.0.1", "localhost", "::1"}

    def _origin_allowed(self) -> bool:
        site = self.headers.get("Sec-Fetch-Site")
        if site is not None and site not in ("same-origin", "none"):
            return False

        expected = (self.headers.get("Host") or "").lower()
        origin = self.headers.get("Origin")
        if origin is not None:
            try:
                parsed = urlsplit(origin)
            except ValueError:
                return False
            return parsed.scheme in ("http", "https") and parsed.netloc.lower() == expected

        referer = self.headers.get("Referer")
        if referer is not None:
            try:
                parsed = urlsplit(referer)
            except ValueError:
                return False
            return parsed.scheme in ("http", "https") and parsed.netloc.lower() == expected

        return True
