"""Small, side-effect-free Markdown and time formatting helpers."""

from datetime import datetime
import html
from itertools import islice
import math
import re
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


MAX_ROWS = 256
MAX_BYTES = 65536


def _text(value, budget=MAX_BYTES):
    if value is None:
        value = "Unknown"
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise ValueError("table cells must be text, numbers, links or None")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("table values must be finite")
    value = str(value)
    # Escaping never shrinks text: reject oversized input before allocating copies.
    if len(value) > budget:
        raise ValueError("table exceeds the output limit; narrow the selection")
    value = "".join(c if c.isprintable() else " " for c in value)
    value = html.escape(value, quote=False)
    value = re.sub(r"([\\|\[\]`*_~])", r"\\\1", value)
    if len(value.encode("utf-8")) > budget:
        raise ValueError("table exceeds the output limit; narrow the selection")
    return value


def _cell(value, budget=MAX_BYTES):
    if not isinstance(value, tuple):
        return _text(value, budget)
    if len(value) != 2 or not all(isinstance(item, str) for item in value):
        raise ValueError("links require a text label and reference")
    label, reference = value
    if len(label) + len(reference) + 3 > budget:
        raise ValueError("table exceeds the output limit; narrow the selection")
    safe = reference and reference.isprintable() and not reference.startswith("//")
    if safe:
        try:
            parsed = urlsplit(reference)
            safe = (parsed.scheme.lower() in ("", "http", "https")
                    and not parsed.username and not parsed.password
                    and (not parsed.scheme or parsed.netloc))
        except ValueError:
            safe = False
    if not safe:
        return _text(label + " (" + reference + ")", budget)
    destination = quote(reference, safe="/:[]#?=&%+~.-_" if parsed.scheme else "/")
    return f"[{_text(label, budget - len(destination) - 4)}]({destination})"


def table(headers, rows):
    """Render a Markdown table, limited to 256 rows and 64 KiB of UTF-8 output.

    Link cells are (label, reference). Relative/absolute POSIX references are
    literal filesystem paths, including %, ? and # in their filenames. HTTP(S)
    URLs retain URL semantics; use a full HTTP(S) URL for intentional anchors.
    Unsafe or opaque references remain escaped literal text, not links.
    """
    cells = []
    size = 4  # Fixed framing for the header and separator, including newlines.
    for header in headers:
        size += 9  # Per-column framing (3 bytes) and separator (6 bytes).
        cell = _text(header, MAX_BYTES - size)
        size += len(cell.encode("utf-8"))
        cells.append(cell)
    if not cells:
        raise ValueError("table dimensions exceed the limit")
    columns = len(cells)
    lines = ["| " + " | ".join(cells) + " |",
             "| " + " | ".join("---" for _ in cells) + " |"]
    for index, row in enumerate(islice(rows, MAX_ROWS + 1)):
        if index == MAX_ROWS:
            raise ValueError("table dimensions exceed the limit")
        if len(row) != columns:
            raise ValueError("table row does not match its columns")
        size += 3 * columns + 2
        if size > MAX_BYTES:
            raise ValueError("table exceeds the output limit; narrow the selection")
        cells = []
        for value in row:
            cell = _cell(value, MAX_BYTES - size)
            size += len(cell.encode("utf-8"))
            cells.append(cell)
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def _date(value):
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError("timestamp must be a bounded ISO8601 string")
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.utcoffset() is None:
        raise ValueError("timestamp must be offset-aware")
    return moment


def timestamp(value, timezone="UTC"):
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError, TypeError) as exc:
        raise ValueError("unknown display timezone") from exc
    return _date(value).astimezone(zone).strftime("%Y-%m-%d %H:%M %Z")


def eta_text(eta, timezone="UTC"):
    if eta is None:
        return "Unknown"
    if not isinstance(eta, dict) or not isinstance(eta.get("basis"), str) or not eta["basis"].strip():
        raise ValueError("an estimate requires a stated basis")
    if len(eta["basis"]) > 1024 or not eta["basis"].isprintable():
        raise ValueError("invalid estimate basis")
    if set(eta) == {"after_start_seconds", "basis"}:
        seconds = eta["after_start_seconds"]
        if type(seconds) is not int or seconds <= 0:
            raise ValueError("conditional runtime must be positive integer seconds")
        duration = f"{seconds // 60} min" if seconds % 60 == 0 else f"{seconds} s"
        return f"{duration} after start ({eta['basis']})"
    if not {"finish_at", "basis"} <= set(eta) <= {"finish_at", "finish_by", "basis"}:
        raise ValueError("invalid or mixed estimate fields")
    value = timestamp(eta["finish_at"], timezone)
    if "finish_by" in eta:
        if _date(eta["finish_by"]) < _date(eta["finish_at"]):
            raise ValueError("estimate range is reversed")
        value += " to " + timestamp(eta["finish_by"], timezone)
    return f"{value} ({eta['basis']})"
