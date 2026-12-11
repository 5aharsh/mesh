"""Mesh - a Windows-Explorer-style file browser that runs in your browser."""

from __future__ import annotations

import argparse
import secrets
import sys
from functools import partial
from http.server import ThreadingHTTPServer

from libs.paths import InvalidPath, Roots
from libs.server import FilerHandler


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        prog="mesh",
        description="Browse folders in your browser and open files in their programs.",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="address to listen on (default: 127.0.0.1, this machine only)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="port to listen on (default: 8000; 0 picks a free one)",
    )
    parser.add_argument(
        "--root",
        default=None,
        help="restrict browsing to this folder (default: whole filesystem / all drives)",
    )
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="allow non-loopback clients and skip Host/Origin guards (dangerous)",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    try:
        roots = Roots(args.root)
    except InvalidPath as exc:
        print(f"mesh: {exc}", file=sys.stderr)
        return 2

    token = secrets.token_urlsafe(32)
    handler = partial(FilerHandler, roots=roots, token=token)

    try:
        httpd = ThreadingHTTPServer((args.host, args.port), handler)
    except OSError as exc:
        print(f"mesh: cannot listen on {args.host}:{args.port}: {exc}", file=sys.stderr)
        return 1

    httpd.daemon_threads = True
    httpd.allow_remote = args.allow_remote

    if not args.allow_remote and args.host not in ("127.0.0.1", "::1", "localhost"):
        print(
            f"mesh: warning: listening on {args.host} but only loopback clients "
            "are allowed; pass --allow-remote to accept other machines.",
            file=sys.stderr,
        )

    host = httpd.server_address[0]
    if host in ("0.0.0.0", "::", "127.0.0.1"):
        host = "localhost"
    port = httpd.server_address[1]
    print(f"Mesh serving {roots.description()}")
    print(f"  http://{host}:{port}")
    print("Press Ctrl+C to stop.")

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nMesh stopped.")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
