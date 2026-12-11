# Mesh

Windows Explorer, but in your browser: browse folders, filter and search them,
and open a file in its native program with one click.

![Preview](assets/img/preview.png)

## Features

1. Browse the whole filesystem (all Windows drives, `/` elsewhere) or a single
   folder with `--root`
2. Click a file to open it in its default program
3. Instant "filter this folder" as you type, plus a real recursive
   "Everywhere" search on the server
4. Breadcrumb navigation, folder-first sorting, symlink-aware listings
5. Keyboard and screen-reader friendly, responsive down to a phone width
6. No dependencies: standard library only

## Requirements

- Python 3.9 or newer
- A desktop session, for opening files: `open` on macOS, `os.startfile` on
  Windows, `xdg-open` on Linux

## Run

```bash
python3 main.py                 # browse the whole filesystem on 127.0.0.1:8000
python3 main.py --root ~/Docs   # only expose one folder
python3 main.py --port 0        # pick a free port
```

| Option | Meaning |
| --- | --- |
| `--host` | Address to bind (default `127.0.0.1`) |
| `--port` | Port to bind (default `8000`, `0` = any free port) |
| `--root` | Restrict browsing to this folder |
| `--allow-remote` | Allow non-loopback clients and skip Host/Origin checks (dangerous) |

Mesh prints the URL it is serving on startup and stops on `Ctrl+C`.

## How opening works

Clicking a file submits a form to `POST /__open` containing the path and a
random token generated at startup. The server then:

1. accepts the request only from a loopback client with a loopback `Host`
2. requires `Sec-Fetch-Site: same-origin` (or absent) and, when present, a
   same-origin `Origin`/`Referer`
3. compares the form token with `hmac.compare_digest`
4. resolves the requested path inside the configured root
5. launches it with an argument list (`open`, `os.startfile`, `xdg-open`) —
   never through a shell — and answers with `303 See Other`

Executables and scripts are badged and ask for confirmation in the browser
before they run. That confirm is a usability guard, not a security boundary:
any file you open runs with your own privileges.

## Security notes

This tool intentionally opens files, so treat the port as privileged:

- It binds to loopback by default. Do not combine `--allow-remote` with
  `--root /` unless you trust everyone who can reach the port.
- Directory pages are rendered by the server; filenames are escaped, and a
  nonce-based Content-Security-Policy blocks injected scripts.
- Paths are normalised and, with `--root`, resolved and checked so they cannot
  escape the root. `/__search` and `/__open` are reserved route names.
- Requests are not authenticated. Anyone who can reach the loopback port can
  browse and open files; the token only stops other origins from doing it.

## Layout

```
main.py                      command line entry point
libs/paths.py                URL <-> filesystem mapping, roots, breadcrumbs
libs/render.py               escaped HTML fragments and the page template
libs/server.py               request handling, search, launching files
libs/assetLoader/__init__.py template/CSS/JS loading with mtime cache
assets/explorer.html         page template ($style, $listing, ...)
assets/css/style.css         dark theme, responsive grid
assets/js/post-script.js     filter, keyboard handling, run confirmation
```

## Limitations

- "Everywhere" search stops after 500 matches or 5 seconds and skips package
  caches and pseudo filesystems (`.git`, `node_modules`, `proc`, `sys`, ...).
- New drives are picked up when the server starts, not while it runs.
- Opening a file waits for the request to return; slow file associations can
  make the browser pause briefly.
