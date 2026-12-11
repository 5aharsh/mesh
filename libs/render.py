"""Build the HTML fragments Mesh serves.

Everything that comes from the filesystem goes through ``text()`` or
``attr()``; nothing is interpolated into markup unescaped.
"""

from __future__ import annotations

import html
import string
from urllib.parse import quote

from .paths import Crumb

FAVICON = "data:image/svg+xml," + quote(
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'>"
    "<rect width='64' height='64' rx='12' fill='#1e293b'/>"
    "<path d='M8 18h18l6 7h24v27a4 4 0 0 1-4 4H12a4 4 0 0 1-4-4z' fill='#1a80c4'/>"
    "</svg>",
    safe="",
)

_ICONS = {"folder": "📁", "drive": "💾", "link": "🔗", "file": "📝"}


def text(value) -> str:
    """Escape for element content."""
    return html.escape(str(value), quote=False)


def attr(value) -> str:
    """Escape for an attribute value."""
    return html.escape(str(value), quote=True)


def breadcrumbs(crumbs: list[Crumb]) -> str:
    if not crumbs:
        return ""
    parts = []
    for index, crumb in enumerate(crumbs):
        last = index == len(crumbs) - 1
        if last:
            parts.append(
                '<span class="crumb current" aria-current="page">%s</span>'
                % text(crumb.label)
            )
        else:
            parts.append(
                '<a class="crumb" href="%s">%s</a>'
                % (attr(crumb.url), text(crumb.label))
            )
        if not last:
            parts.append('<span class="sep" aria-hidden="true">›</span>')
    return "".join(parts)


def folder_item(
    label: str,
    url: str,
    kind: str = "folder",
    sub: str = None,
    hint: str = None,
) -> str:
    icon = _ICONS.get(kind, _ICONS["folder"])
    extra = '<span class="sub">%s</span>' % text(sub) if sub else ""
    title = "%s — %s" % (label, hint) if hint else label
    return (
        '<li class="directory-item folder-item %s-item" data-name="%s">'
        '<a class="directory-link" href="%s" title="%s">'
        '<span class="icon" aria-hidden="true">%s</span>'
        '<span class="name">%s</span>%s</a></li>'
    ) % (attr(kind), attr(label), attr(url), attr(title), icon, text(label), extra)


def file_item(
    label: str,
    url: str,
    danger: bool = False,
    sub: str = None,
    hint: str = None,
) -> str:
    extra = '<span class="sub">%s</span>' % text(sub) if sub else ""
    badge = '<span class="badge">run</span>' if danger else ""
    danger_attr = ' data-danger="1"' if danger else ""
    title = "%s — %s" % (label, hint) if hint else label
    return (
        '<li class="directory-item file-item" data-name="%s">'
        '<button class="directory-link" type="submit" form="open-form"'
        ' name="path" value="%s" title="%s" data-name="%s"%s>'
        '<span class="icon" aria-hidden="true">%s</span>'
        '<span class="name">%s</span>%s%s</button></li>'
    ) % (attr(label), attr(url), attr(title), attr(label), danger_attr,
         _ICONS["file"], text(label), extra, badge)


def blocked_item(label: str, reason: str = "outside the allowed root", sub: str = None) -> str:
    """A folder or file that exists but cannot be reached through the root."""
    parent = '<span class="sub">%s</span>' % text(sub) if sub else ""
    return (
        '<li class="directory-item folder-item blocked-item" data-name="%s">'
        '<span class="directory-link" aria-disabled="true" title="%s">'
        '<span class="icon" aria-hidden="true">🔒</span>'
        '<span class="name">%s</span>%s'
        '<span class="sub">%s</span></span></li>'
    ) % (attr(label), attr(label), text(label), parent, text(reason))


def search_form(
    scope_url: str, mode: str = "this", term: str = "", show_scope: bool = True
) -> str:
    selected_all = " selected" if mode == "all" else ""
    selected_this = "" if mode == "all" else " selected"
    if show_scope:
        scope_field = (
            '<label class="sr-only" for="search-mode">Search scope</label>'
            '<select id="search-mode" name="mode">'
            '<option value="this"%s>This folder</option>'
            '<option value="all"%s>Everywhere</option>'
            "</select>" % (selected_this, selected_all)
        )
    else:
        # The drive list has no single folder to scope to.
        scope_field = '<input type="hidden" name="mode" value="all">'
    return (
        '<form class="search" id="search-form" role="search" method="get"'
        ' action="/__search">'
        + scope_field
        + '<label class="sr-only" for="search-text">Search term</label>'
        '<input type="search" id="search-text" name="q" value="%s"'
        ' placeholder="Search names…" autocomplete="off" spellcheck="false">'
        '<input type="hidden" name="scope" value="%s">'
        '<button type="submit" id="search-btn">Search</button>'
        "</form>"
    ) % (attr(term), attr(scope_url))


def status_line(message: str = "") -> str:
    return (
        '<p class="status" id="status" role="status" aria-live="polite">%s</p>'
        % text(message)
    )


def empty_block(message: str, title: str = "") -> str:
    heading = '<p class="empty-title">%s</p>' % text(title) if title else ""
    return (
        '<div class="empty">%s<p>%s</p>'
        '<p><a class="button" href="/">Back to Mesh home</a></p></div>'
    ) % (heading, text(message))


def page(
    *,
    template: str,
    style: str,
    script: str,
    nonce: str,
    token: str,
    title: str,
    crumbs: list[Crumb],
    search: str = "",
    status: str = "",
    listing: str = "",
) -> bytes:
    document = string.Template(template).substitute(
        style=style,
        script=script,
        nonce=attr(nonce),
        token=attr(token),
        favicon=attr(FAVICON),
        title=text(title),
        crumbs=breadcrumbs(crumbs),
        search=search,
        status=status,
        listing=listing,
    )
    return document.encode("utf-8", "surrogateescape")
