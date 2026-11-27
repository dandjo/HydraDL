"""Display formats: texts via i18n, numbers and dates in the format of the chosen language (QLocale default)."""

from __future__ import annotations

import time

from PySide6.QtCore import QDate, QDateTime, QLocale

from ..i18n import N_, _

_UNITS = ("B", "KiB", "MiB", "GiB", "TiB")


def number(value: float, decimals: int = 2) -> str:
    """Decimal number in the language's format, without thousands separators ("1000,00" instead of "1 000,00")."""
    locale = QLocale()
    locale.setNumberOptions(locale.numberOptions() | QLocale.NumberOption.OmitGroupSeparator)
    return locale.toString(float(value), "f", decimals)


def size(value: int | float | None) -> str:
    if value is None:
        return "–"
    value = float(value)
    for unit in _UNITS:
        if abs(value) < 1024 or unit == _UNITS[-1]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{number(value)} {unit}"
        value /= 1024
    return "–"  # pragma: no cover


def speed(value: float | None) -> str:
    if not value:
        return ""
    return size(value) + "/s"


def percent(fraction: float) -> str:
    return _("{percent}%").format(percent=int(max(0.0, min(1.0, fraction)) * 100 + 1e-6))  # rounded down, without 0.29 -> 28


def duration(seconds: float | None) -> str:
    if seconds is None or seconds < 0 or seconds > 99 * 86400:
        return ""
    seconds = int(seconds)
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    if h >= 24:
        return _("{days} d {hours} h").format(days=h // 24, hours=h % 24)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def eta(remaining: int | None, rate: float) -> str:
    if remaining is None or rate <= 0:
        return ""
    return duration(remaining / rate)


def date(timestamp: float) -> str:
    """Date with a four-digit year in the language's short format."""
    fmt = QLocale().dateFormat(QLocale.FormatType.ShortFormat)
    if "yyyy" not in fmt:
        fmt = fmt.replace("yy", "yyyy")
    return QLocale().toString(QDateTime.fromSecsSinceEpoch(int(timestamp)).date(), fmt)


def date_time(timestamp: float) -> str:
    """Time of day, preceded by the date if it is a different day."""
    moment = QDateTime.fromSecsSinceEpoch(int(timestamp))
    clock = QLocale().toString(moment.time(), QLocale.FormatType.ShortFormat)
    if moment.date() == QDate.currentDate():
        return clock
    return f"{date(timestamp)} {clock}"


def clock(timestamp: float) -> str:
    return QLocale().toString(QDateTime.fromSecsSinceEpoch(int(timestamp)).time(), QLocale.FormatType.ShortFormat)


LINK_STATE_TEXT = {
    "unchecked": N_("Not checked"),
    "checking": N_("Checking…"),
    "online": N_("Online"),
    "offline": N_("Offline"),
    "unknown": N_("Unknown"),
    "queued": N_("Queued"),
    "starting": N_("Connecting…"),
    "downloading": N_("Downloading"),
    "waiting": N_("Waiting"),
    "paused": N_("Paused"),
    "finished": N_("Finished"),
    "skipped": N_("Skipped"),
    "failed": N_("Error"),
}

LINK_STATE_ICON = {
    "unchecked": "question",
    "checking": "view-refresh",
    "online": "checkmark",
    "offline": "dialog-cancel",
    "unknown": "question",
    "queued": "chronometer",
    "starting": "network-connect",
    "downloading": "download",
    "waiting": "chronometer-pause",
    "paused": "media-playback-pause",
    "finished": "dialog-ok-apply",
    "skipped": "dialog-ok-apply",
    "failed": "dialog-error",
}


def state_text(state: str) -> str:
    return _(LINK_STATE_TEXT[state]) if state in LINK_STATE_TEXT else state


def link_status(link: dict) -> str:
    state = link.get("state", "")
    text = state_text(state)
    message = link.get("message") or ""
    if state == "waiting":
        left = duration(max(0.0, link.get("retry_at", 0) - time.time()))
        text = _("Retry in {time}").format(time=left)
        return f"{text} – {message}" if message else text
    if state == "skipped":
        return f"{text} – {message}" if message else text
    if message and state in ("failed", "unknown", "offline", "queued"):
        return message if state == "queued" else f"{text}: {message}"
    return text


EXTRACT_TEXT = {
    "pending": N_("Waiting to extract"),
    "running": N_("Extracting…"),
    "done": N_("Extracted"),
    "failed": N_("Extraction failed"),
    "password": N_("Password required"),
}


def package_status(pkg: dict) -> str:
    state = pkg.get("extract_state", "none")
    if state == "running":
        return pkg.get("extract_message") or _(EXTRACT_TEXT["running"])
    if state in ("failed", "password"):
        msg = pkg.get("extract_message") or ""
        text = _(EXTRACT_TEXT[state])
        return f"{text}: {msg}" if msg and state == "failed" else text
    total = pkg.get("links_total", 0)
    finished = pkg.get("links_finished", 0)
    if pkg.get("stage") == "collector":
        return _("Links: {count}").format(count=total)
    if total and finished == total:
        if state == "done":
            return _("Finished, extracted")
        return _(EXTRACT_TEXT["pending"]) if state == "pending" else _("Finished")
    return _("{finished} of {total} finished").format(finished=finished, total=total)
