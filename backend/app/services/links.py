"""Web links in tasks: checking what the user types and finding the useful one in a pasted post.

A link suggested by a model is only used if it is really in the text, so it can't be made up.

Used when a task is created by hand and by the AI capture code. No page is ever opened here.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

MAX_LINK = 2000

# With http(s):// or www., or a bare "lnkd.in/abc" on a common web ending. The lookbehind skips email addresses.
_LINK_RE = re.compile(
    r"https?://[^\s<>\"'`]+"
    r"|(?<![\w@./-])(?:www\.[^\s<>\"'`]+|(?:[a-z0-9-]+\.)+(?:com|in|gle|ly|co|io|org|ai|dev|app|me|to|link|jobs)/[^\s<>\"'`]+)",
    re.I,
)
# The link to act on, rather than a company home page or a profile.
_ACT_RE = re.compile(r"apply|application|form|regist|career|job|sign.?up|rsvp|book|submit|greenhouse|lever\.co", re.I)


def normalize_link(value: str | None) -> str | None:
    """A clean http(s) address, or None if it isn't one."""
    link = (value or "").strip()
    if not link:
        return None
    # Add https:// when there is no scheme. "localhost:3000" looks like it has one, but that is a port.
    if not re.match(r"[a-z][a-z0-9+.-]*:", link, re.I) or re.match(r"[\w.-]+:\d+(?:/|$)", link):
        link = f"https://{link}"
    if len(link) > MAX_LINK or re.search(r"[\s<>\"]", link):
        return None
    try:
        parts = urlsplit(link)
        host = parts.hostname or ""
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or ("." not in host and host != "localhost"):
        return None
    return link


def _trim(raw: str) -> str:
    """Remove punctuation that belongs to the sentence around the link."""
    link = raw.rstrip(".,;:!?*_\u2019\u201d\u2026")
    # Drop a closing bracket only if it was not opened inside the link, e.g. "(see https://a.com/b)".
    while link and link[-1] in ")]}" and link.count(link[-1]) > link.count("([{"[")]}".index(link[-1])]):
        link = link[:-1].rstrip(".,;:!?*_")
    return link


def _key(link: str) -> str:
    """A form for comparing links: no scheme, no www., no final slash, lower case."""
    return re.sub(r"^(?:https?://)?(?:www\.)?", "", link.strip(), flags=re.I).rstrip("/").lower()


def match_link(text: str | None, suggested: str | None) -> str | None:
    """``suggested`` exactly as it is written in ``text``, or None if it isn't there."""
    if not suggested:
        return None
    for m in _LINK_RE.finditer(text or ""):
        if _key(_trim(m.group(0))) == _key(_trim(suggested)):
            return normalize_link(_trim(m.group(0)))
    return None


def pick_link(text: str | None, suggested: str | None = None) -> str | None:
    """The link to keep with a task made from ``text``: the suggested one if it is there, else the best guess."""
    found = match_link(text, suggested)
    if found:
        return found
    best, best_score = None, -1
    for m in _LINK_RE.finditer(text or ""):
        link = normalize_link(_trim(m.group(0)))
        if link is None:
            continue
        # Prefer a link that looks like "apply" or "register". The 50 characters before it ("Apply here:")
        # count too, but less. On a tie the first link wins.
        before = (text or "")[max(0, m.start() - 50):m.start()]
        score = 2 * bool(_ACT_RE.search(link)) + bool(_ACT_RE.search(before))
        if score > best_score:
            best, best_score = link, score
    return best
