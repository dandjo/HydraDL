"""Einbindung in andere Desktops als KDE Plasma (GNOME und andere).

Unter Plasma liefert das KDE-Plattformthema Farben und Symbole. Anderswo fehlt dessen Konfiguration
(kdeglobals), der KDE-Stil (org.kde.desktop) bliebe dann immer hell. Hier folgt HydraDL deshalb selbst
der Hell/Dunkel-Einstellung des Desktops: mit eigenen Farbschemata im Adwaita-Stil und Breeze-Symbolen in
der passenden Variante.

Quelle der Einstellung ist das XDG-Portal (org.freedesktop.appearance color-scheme), sonst
QStyleHints.colorScheme. Qts GTK3-Plattformthema (Ubuntu-Standard) meldet beim Start nur, ob das
GTK3-Thema hell oder dunkel ist; unter GNOME bleibt das hell, auch wenn der Desktop dunkel ist.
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
# KColorScheme (und damit der KDE-Stil) liest das Farbschema aus dieser Eigenschaft der Anwendung
SCHEME_PROPERTY = "KDE_COLOR_SCHEME_PATH"

PORTAL = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
PORTAL_SETTINGS = "org.freedesktop.portal.Settings"
APPEARANCE = "org.freedesktop.appearance"
# Werte von color-scheme: 0 keine Vorliebe, 1 dunkel, 2 hell
PREFER_DARK, PREFER_LIGHT = 1, 2
_STOP = object()


def is_kde(desktop: str) -> bool:
    """Läuft HydraDL unter KDE Plasma? ``desktop`` ist XDG_CURRENT_DESKTOP, z. B. „KDE“ oder „ubuntu:GNOME“."""
    return any(part.strip().upper() == "KDE" for part in desktop.split(":"))


def read_scheme(path: Path) -> dict[str, dict[str, QColor]]:
    """KDE-Farbschema lesen: {"View": {"BackgroundNormal": QColor, …}, …}."""
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str  # Schlüssel nicht in Kleinbuchstaben wandeln
    parser.read(path, encoding="utf-8")
    sets: dict[str, dict[str, QColor]] = {}
    for section in parser.sections():
        if not section.startswith("Colors:") or "]" in section:  # [Colors:Header][Inactive] auslassen
            continue
        sets[section.removeprefix("Colors:")] = {
            key: QColor(*(int(v) for v in value.split(","))) for key, value in parser[section].items()}
    return sets


def _mix(a: QColor, b: QColor, amount: float) -> QColor:
    """Farbe zwischen a (0) und b (1)."""
    return QColor.fromRgbF(*(x + (y - x) * amount for x, y in zip(a.getRgbF()[:3], b.getRgbF()[:3])))


def palette_from_scheme(path: Path) -> QPalette:
    """Qt-Palette aus einem KDE-Farbschema, für Qt-Widgets (Anmeldefenster) und als Auslöser für den KDE-Stil."""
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
    # deaktiviert: Schrift zur Hälfte in den Hintergrund ausblenden (wie ContrastEffect im Farbschema)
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
    """Symbolthema vorhanden? Ordner, die Qt nicht durchsucht (z. B. offscreen), werden ergänzt."""
    search = QIcon.themeSearchPaths()
    if any((Path(base) / name / "index.theme").is_file() for base in search):
        return True
    for base in _xdg_icon_dirs():
        if (base / name / "index.theme").is_file():
            QIcon.setThemeSearchPaths([*search, str(base)])
            return True
    return False


class AltMnemonicStyle(QProxyStyle):
    """Tastenkürzel (Alt+Buchstabe) nur bei gedrückter Alt-Taste unterstreichen, wie in GTK und Plasma.

    Der KDE-Stil zeichnet Knöpfe mit dem Qt-Widget-Stil; Fusion unterstreicht die Kürzel immer. Kirigami
    zeichnet die Knöpfe neu, sobald Alt gedrückt oder losgelassen wird.
    """

    def styleHint(self, hint, option=None, widget=None, returnData=None) -> int:
        if hint == QStyle.StyleHint.SH_UnderlineShortcut:
            return int(bool(QGuiApplication.queryKeyboardModifiers() & Qt.KeyboardModifier.AltModifier))
        return super().styleHint(hint, option, widget, returnData)


def hide_mnemonics_until_alt(app) -> QStyle | None:
    """Den Anwendungsstil durch AltMnemonicStyle ersetzen, wenn er Kürzel immer unterstreicht."""
    if not isinstance(app, QApplication):
        return None  # ohne Widgets kein Widget-Stil
    style = app.style()
    # ohne Namen ist es ein fremder Proxy-Stil: den lassen wir in Ruhe
    if not style.name() or not style.styleHint(QStyle.StyleHint.SH_UnderlineShortcut):
        return None
    proxy = AltMnemonicStyle(style.name())  # eigene Instanz: den bisherigen Stil gibt Qt beim Wechsel frei
    app.setStyle(proxy)
    return proxy


def _unwrap_variant(value):
    """jeepney-Varianten ("u", 1) auspacken, auch verschachtelt (älteres Read liefert v in v)."""
    while isinstance(value, tuple) and len(value) == 2 and isinstance(value[0], str):
        value = value[1]
    return value


class PortalColorScheme(QObject):
    """Hell/Dunkel-Einstellung aus dem XDG-Portal lesen und Änderungen melden (jeepney, eigener Thread).

    ``bus``: "SESSION" oder eine D-Bus-Adresse (Tests).
    """

    changed = Signal(int)  # neuer Wert von color-scheme

    def __init__(self, parent: QObject | None = None, bus: str = "SESSION") -> None:
        super().__init__(parent)
        self.bus = bus
        self._queue: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None

    def read(self, timeout: float = 1.0) -> int | None:
        """Aktueller Wert (0, 1, 2) oder None, wenn es kein Portal gibt."""
        try:
            from jeepney import DBusAddress, MessageType, new_method_call
            from jeepney.io.blocking import open_dbus_connection

            address = DBusAddress(PORTAL_PATH, bus_name=PORTAL, interface=PORTAL_SETTINGS)
            with open_dbus_connection(self.bus) as conn:
                for method in ("ReadOne", "Read"):  # ReadOne ab Portal-Version 2
                    reply = conn.send_and_get_reply(
                        new_method_call(address, method, "ss", (APPEARANCE, "color-scheme")), timeout=timeout)
                    if reply.header.message_type == MessageType.method_return:
                        value = _unwrap_variant(reply.body[0])
                        return value if isinstance(value, int) else None
        except Exception as exc:  # kein Portal, kein jeepney, Zeitüberschreitung …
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
    """Folgt außerhalb von KDE Plasma der Hell/Dunkel-Einstellung des Desktops.

    ``desktop``: Wert wie XDG_CURRENT_DESKTOP (Standard: aus der Umgebung).
    ``dark``: Hell/Dunkel fest vorgeben statt dem Desktop zu folgen (Tests, Screenshots).
    ``portal``: Quelle für die Portal-Einstellung (Standard: Sitzungsbus; Tests geben eine eigene vor).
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
        self._style = hide_mnemonics_until_alt(app)  # vor der Palette: der Stilwechsel setzt sie zurück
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
        # Qt setzt die Anwendungsschrift beim Themenwechsel neu, teils erst danach: zweimal prüfen
        QTimer.singleShot(0, self.check_font)
        QTimer.singleShot(500, self.check_font)

    @Slot()
    def check_font(self) -> None:
        """Unter GNOME setzt Qt die Anwendungsschrift nach einem Hell/Dunkel-Wechsel teils auf die
        Festbreitenschrift (mit Kirigami-Fenstern, GTK3-Plattformthema); Tooltips und Meldungen erscheinen
        dann in „monospace“. Dann die Systemschrift (oder die vom Start) wiederherstellen."""
        current = self.app.font()
        if not QFontInfo(current).fixedPitch():
            self._font = QFont(current)  # gewollte Änderung (z. B. neue Desktop-Schrift) übernehmen
            return
        system = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont)
        wanted = system if not QFontInfo(system).fixedPitch() else self._font
        if QFontInfo(wanted).fixedPitch():
            return  # Festbreitenschrift ist offenbar gewollt
        log.info("Application font switched to fixed-pitch %s, restoring %s", current.family(), wanted.family())
        self.app.setFont(wanted)

    def apply(self, dark: bool) -> None:
        if dark == self.dark:
            return
        self.dark = dark
        scheme = SCHEMES[dark]
        log.info("Desktop %s: %s color scheme", self.desktop or "unknown", "dark" if dark else "light")
        self.app.setProperty(SCHEME_PROPERTY, str(scheme))
        # neue Palette: Qt-Widgets färben sich um, der KDE-Stil liest das Farbschema neu
        self.app.setPalette(palette_from_scheme(scheme))
        icons = ICON_THEMES[dark]
        if icon_theme_installed(icons):
            if self._system_icons and self._system_icons not in ICON_THEMES.values():
                QIcon.setFallbackThemeName(self._system_icons)  # fehlende Symbole aus dem Desktop-Thema
            QIcon.setThemeName(icons)
        else:
            log.warning("Icon theme %s not installed – some icons may be missing", icons)
