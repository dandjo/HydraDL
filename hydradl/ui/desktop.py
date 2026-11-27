"""Integration into desktops other than KDE Plasma (GNOME and others).

Under Plasma the KDE platform theme provides colors and icons. Elsewhere its configuration
(kdeglobals) is missing, so the KDE style (org.kde.desktop) would always stay light. HydraDL therefore
follows the desktop's light/dark setting itself: with its own Adwaita-style color schemes and Breeze icons
in the matching variant.

The source of the setting is the XDG portal (org.freedesktop.appearance color-scheme), otherwise
QStyleHints.colorScheme. Qt's GTK3 platform theme (Ubuntu default) only reports at startup whether the
GTK3 theme is light or dark; under GNOME that stays light even if the desktop is dark.
"""

from __future__ import annotations

import configparser
import logging
import os
import queue
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontInfo, QGuiApplication, QIcon, QPalette
from PySide6.QtWidgets import QApplication, QProxyStyle, QStyle

log = logging.getLogger(__name__)

COLORS_DIR = Path(__file__).resolve().parent / "colors"
SCHEMES = {False: COLORS_DIR / "adwaita-light.colors", True: COLORS_DIR / "adwaita-dark.colors"}
ICON_THEMES = {False: "breeze", True: "breeze-dark"}
# KColorScheme (and thus the KDE style) reads the color scheme from this application property
SCHEME_PROPERTY = "KDE_COLOR_SCHEME_PATH"

PORTAL = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
PORTAL_SETTINGS = "org.freedesktop.portal.Settings"
APPEARANCE = "org.freedesktop.appearance"
# color-scheme values: 0 no preference, 1 dark, 2 light
PREFER_DARK, PREFER_LIGHT = 1, 2
_STOP = object()


def is_kde(desktop: str) -> bool:
    """Is HydraDL running under KDE Plasma? ``desktop`` is XDG_CURRENT_DESKTOP, e.g. "KDE" or "ubuntu:GNOME"."""
    return any(part.strip().upper() == "KDE" for part in desktop.split(":"))


def read_scheme(path: Path) -> dict[str, dict[str, QColor]]:
    """Read a KDE color scheme: {"View": {"BackgroundNormal": QColor, …}, …}."""
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str  # do not lowercase the keys
    parser.read(path, encoding="utf-8")
    sets: dict[str, dict[str, QColor]] = {}
    for section in parser.sections():
        if not section.startswith("Colors:") or "]" in section:  # skip [Colors:Header][Inactive]
            continue
        sets[section.removeprefix("Colors:")] = {
            key: QColor(*(int(v) for v in value.split(","))) for key, value in parser[section].items()}
    return sets


def _mix(a: QColor, b: QColor, amount: float) -> QColor:
    """Color between a (0) and b (1)."""
    return QColor.fromRgbF(*(x + (y - x) * amount for x, y in zip(a.getRgbF()[:3], b.getRgbF()[:3])))


def palette_from_scheme(path: Path) -> QPalette:
    """Qt palette from a KDE color scheme, for Qt widgets (login window) and as a trigger for the KDE style."""
    sets = read_scheme(path)
    window, view, button = sets["Window"], sets["View"], sets["Button"]
    selection, tooltip = sets["Selection"], sets["Tooltip"]
    roles = {
        QPalette.ColorRole.Window: window["BackgroundNormal"],
        QPalette.ColorRole.WindowText: window["ForegroundNormal"],
        QPalette.ColorRole.Base: view["BackgroundNormal"],
        QPalette.ColorRole.AlternateBase: view["BackgroundAlternate"],
        QPalette.ColorRole.Text: view["ForegroundNormal"],
        QPalette.ColorRole.PlaceholderText: view["ForegroundInactive"],
        QPalette.ColorRole.Button: button["BackgroundNormal"],
        QPalette.ColorRole.ButtonText: button["ForegroundNormal"],
        QPalette.ColorRole.BrightText: window["ForegroundNegative"],
        QPalette.ColorRole.Highlight: selection["BackgroundNormal"],
        QPalette.ColorRole.HighlightedText: selection["ForegroundNormal"],
        QPalette.ColorRole.Accent: selection["BackgroundNormal"],
        QPalette.ColorRole.ToolTipBase: tooltip["BackgroundNormal"],
        QPalette.ColorRole.ToolTipText: tooltip["ForegroundNormal"],
        QPalette.ColorRole.Link: view["ForegroundLink"],
        QPalette.ColorRole.LinkVisited: view["ForegroundVisited"],
    }
    base = button["BackgroundNormal"]
    roles |= {
        QPalette.ColorRole.Light: base.lighter(130),
        QPalette.ColorRole.Midlight: base.lighter(115),
        QPalette.ColorRole.Mid: base.darker(130),
        QPalette.ColorRole.Dark: base.darker(160),
        QPalette.ColorRole.Shadow: QColor(0, 0, 0),
    }
    palette = QPalette()
    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive, QPalette.ColorGroup.Disabled):
        for role, color in roles.items():
            palette.setColor(group, role, color)
    # disabled: fade the text halfway into the background (like ContrastEffect in the color scheme)
    for role, background in ((QPalette.ColorRole.WindowText, QPalette.ColorRole.Window),
                             (QPalette.ColorRole.Text, QPalette.ColorRole.Base),
                             (QPalette.ColorRole.PlaceholderText, QPalette.ColorRole.Base),
                             (QPalette.ColorRole.ButtonText, QPalette.ColorRole.Button),
                             (QPalette.ColorRole.HighlightedText, QPalette.ColorRole.Highlight)):
        palette.setColor(QPalette.ColorGroup.Disabled, role, _mix(roles[role], roles[background], 0.55))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Highlight,
                     _mix(roles[QPalette.ColorRole.Highlight], roles[QPalette.ColorRole.Window], 0.5))
    return palette


def _xdg_icon_dirs() -> list[Path]:
    data_home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    data_dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    return [Path(d) / "icons" for d in (data_home, *data_dirs.split(":")) if d]


def icon_theme_installed(name: str) -> bool:
    """Icon theme present? Folders Qt does not search (e.g. offscreen) are added."""
    search = QIcon.themeSearchPaths()
    if any((Path(base) / name / "index.theme").is_file() for base in search):
        return True
    for base in _xdg_icon_dirs():
        if (base / name / "index.theme").is_file():
            QIcon.setThemeSearchPaths([*search, str(base)])
            return True
    return False


class AltMnemonicStyle(QProxyStyle):
    """Underline mnemonics (Alt+letter) only while the Alt key is held, as in GTK and Plasma.

    The KDE style draws buttons with the Qt widget style; Fusion always underlines the mnemonics. Kirigami
    redraws the buttons as soon as Alt is pressed or released.
    """

    def styleHint(self, hint, option=None, widget=None, returnData=None) -> int:
        if hint == QStyle.StyleHint.SH_UnderlineShortcut:
            return int(bool(QGuiApplication.queryKeyboardModifiers() & Qt.KeyboardModifier.AltModifier))
        return super().styleHint(hint, option, widget, returnData)


def hide_mnemonics_until_alt(app) -> QStyle | None:
    """Replace the application style with AltMnemonicStyle if it always underlines mnemonics."""
    if not isinstance(app, QApplication):
        return None  # no widgets, no widget style
    style = app.style()
    # without a name it is a foreign proxy style: leave it alone
    if not style.name() or not style.styleHint(QStyle.StyleHint.SH_UnderlineShortcut):
        return None
    proxy = AltMnemonicStyle(style.name())  # own instance: Qt frees the previous style on the switch
    app.setStyle(proxy)
    return proxy


def _unwrap_variant(value):
    """Unpack jeepney variants ("u", 1), also nested (older Read returns v in v)."""
    while isinstance(value, tuple) and len(value) == 2 and isinstance(value[0], str):
        value = value[1]
    return value


class PortalColorScheme(QObject):
    """Read the light/dark setting from the XDG portal and report changes (jeepney, own thread).

    ``bus``: "SESSION" or a D-Bus address (tests).
    """

    changed = Signal(int)  # new value of color-scheme

    def __init__(self, parent: QObject | None = None, bus: str = "SESSION") -> None:
        super().__init__(parent)
        self.bus = bus
        self._queue: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None

    def read(self, timeout: float = 1.0) -> int | None:
        """Current value (0, 1, 2) or None if there is no portal."""
        try:
            from jeepney import DBusAddress, MessageType, new_method_call
            from jeepney.io.blocking import open_dbus_connection

            address = DBusAddress(PORTAL_PATH, bus_name=PORTAL, interface=PORTAL_SETTINGS)
            with open_dbus_connection(self.bus) as conn:
                for method in ("ReadOne", "Read"):  # ReadOne since portal version 2
                    reply = conn.send_and_get_reply(
                        new_method_call(address, method, "ss", (APPEARANCE, "color-scheme")), timeout=timeout)
                    if reply.header.message_type == MessageType.method_return:
                        value = _unwrap_variant(reply.body[0])
                        return value if isinstance(value, int) else None
        except Exception as exc:  # no portal, no jeepney, timeout …
            log.info("Color scheme not available from the desktop portal: %s", exc)
        return None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._listen, name="hydradl-portal", daemon=True)
            self._thread.start()

    def close(self) -> None:
        if self._thread is not None:
            self._queue.put(_STOP)
            self._thread.join(timeout=2)
            self._thread = None

    def _listen(self) -> None:
        try:
            from jeepney import MatchRule, message_bus
            from jeepney.io.threading import open_dbus_router

            rule = MatchRule(type="signal", interface=PORTAL_SETTINGS, member="SettingChanged", path=PORTAL_PATH)
            with open_dbus_router(self.bus) as router:
                router.send_and_get_reply(message_bus.AddMatch(rule), timeout=5)
                with router.filter(rule, queue=self._queue):
                    while (msg := self._queue.get()) is not _STOP:
                        namespace, key, value = msg.body
                        value = _unwrap_variant(value)
                        if namespace == APPEARANCE and key == "color-scheme" and isinstance(value, int):
                            self.changed.emit(value)
        except Exception as exc:
            log.info("Not listening to the desktop portal: %s", exc)


class DesktopIntegration(QObject):
    """Outside KDE Plasma, follows the desktop's light/dark setting.

    ``desktop``: value like XDG_CURRENT_DESKTOP (default: from the environment).
    ``dark``: force light/dark instead of following the desktop (tests, screenshots).
    ``portal``: source of the portal setting (default: session bus; tests supply their own).
    """

    def __init__(self, app, desktop: str | None = None, dark: bool | None = None,
                 portal: PortalColorScheme | None = None) -> None:
        super().__init__(app)
        self.app = app
        self.desktop = os.environ.get("XDG_CURRENT_DESKTOP", "") if desktop is None else desktop
        self.active = not is_kde(self.desktop)
        self.dark: bool | None = None
        self._forced = dark
        self._system_icons = QIcon.themeName()
        self._font = QFont(app.font())
        self._portal_value: int | None = None
        self.portal: PortalColorScheme | None = None
        self._style: QStyle | None = None
        if not self.active:
            return
        self._style = hide_mnemonics_until_alt(app)  # before the palette: the style change resets it
        if dark is None:
            self.portal = portal or PortalColorScheme(self)
            self._portal_value = self.portal.read()
            self.portal.changed.connect(self._portal_changed)
            self.portal.start()
            app.styleHints().colorSchemeChanged.connect(self._scheme_changed)
        self.apply(self._wants_dark())

    def close(self) -> None:
        if self.portal is not None:
            self.portal.close()

    def _wants_dark(self) -> bool:
        if self._forced is not None:
            return self._forced
        if self._portal_value in (PREFER_DARK, PREFER_LIGHT):
            return self._portal_value == PREFER_DARK
        return self.app.styleHints().colorScheme() == Qt.ColorScheme.Dark

    @Slot(int)
    def _portal_changed(self, value: int) -> None:
        self._portal_value = value
        self._theme_changed()

    @Slot(Qt.ColorScheme)
    def _scheme_changed(self, _scheme) -> None:
        self._theme_changed()

    def _theme_changed(self) -> None:
        self.apply(self._wants_dark())
        # Qt resets the application font on a theme change, sometimes only afterwards: check twice
        QTimer.singleShot(0, self.check_font)
        QTimer.singleShot(500, self.check_font)

    @Slot()
    def check_font(self) -> None:
        """Under GNOME, Qt sometimes sets the application font to the monospace font after a
        light/dark switch (with Kirigami windows, GTK3 platform theme); tooltips and messages then
        appear in "monospace". In that case restore the system font (or the one from startup)."""
        current = self.app.font()
        if not QFontInfo(current).fixedPitch():
            self._font = QFont(current)  # adopt an intended change (e.g. new desktop font)
            return
        system = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont)
        wanted = system if not QFontInfo(system).fixedPitch() else self._font
        if QFontInfo(wanted).fixedPitch():
            return  # monospace font is apparently intended
        log.info("Application font switched to fixed-pitch %s, restoring %s", current.family(), wanted.family())
        self.app.setFont(wanted)

    def apply(self, dark: bool) -> None:
        if dark == self.dark:
            return
        self.dark = dark
        scheme = SCHEMES[dark]
        log.info("Desktop %s: %s color scheme", self.desktop or "unknown", "dark" if dark else "light")
        self.app.setProperty(SCHEME_PROPERTY, str(scheme))
        # new palette: Qt widgets recolor, the KDE style rereads the color scheme
        self.app.setPalette(palette_from_scheme(scheme))
        icons = ICON_THEMES[dark]
        if icon_theme_installed(icons):
            if self._system_icons and self._system_icons not in ICON_THEMES.values():
                QIcon.setFallbackThemeName(self._system_icons)  # missing icons from the desktop theme
            QIcon.setThemeName(icons)
        else:
            log.warning("Icon theme %s not installed – some icons may be missing", icons)
