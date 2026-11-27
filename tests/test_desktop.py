"""Einbindung außerhalb von KDE Plasma: Desktop-Erkennung, Farbschemata, Hell/Dunkel."""

from __future__ import annotations

import threading
import time

import pytest
from PySide6.QtGui import QFont, QFontDatabase, QFontInfo, QIcon, QPalette
from PySide6.QtWidgets import QApplication, QStyle

from hydradl.ui.desktop import (APPEARANCE, ICON_THEMES, PORTAL, PORTAL_PATH, PORTAL_SETTINGS, SCHEME_PROPERTY,
                                SCHEMES, AltMnemonicStyle, DesktopIntegration, PortalColorScheme, icon_theme_installed,
                                is_kde, palette_from_scheme, read_scheme)

KEYS = {"BackgroundNormal", "BackgroundAlternate", "ForegroundNormal", "ForegroundInactive", "ForegroundActive",
        "ForegroundLink", "ForegroundVisited", "ForegroundNegative", "ForegroundNeutral", "ForegroundPositive",
        "DecorationFocus", "DecorationHover"}


@pytest.fixture
def app():
    """QApplication; globale Qt-Einstellungen (Palette, Symbolthema) nach dem Test zurücksetzen."""
    app = QApplication.instance() or QApplication([])
    saved = (QPalette(app.palette()), QIcon.themeName(), QIcon.fallbackThemeName(), app.property(SCHEME_PROPERTY),
             QIcon.themeSearchPaths(), QFont(app.font()), app.style().name())
    yield app
    palette, theme, fallback, scheme, search, font, style = saved
    if app.style().name() != style or isinstance(app.style(), AltMnemonicStyle):
        app.setStyle(style)
    app.setFont(font)
    QIcon.setThemeSearchPaths(search)
    app.setPalette(palette)
    QIcon.setThemeName(theme)
    QIcon.setFallbackThemeName(fallback)
    app.setProperty(SCHEME_PROPERTY, scheme)


@pytest.mark.parametrize("desktop, kde", [("KDE", True), ("kde", True), ("ubuntu:GNOME", False), ("GNOME", False),
                                          ("X-Cinnamon", False), ("", False), ("KDE-ish", False)])
def test_is_kde(desktop, kde):
    assert is_kde(desktop) is kde


@pytest.mark.parametrize("dark", [False, True])
def test_schemes_are_complete_and_readable(dark):
    sets = read_scheme(SCHEMES[dark])
    assert set(sets) == {"Window", "View", "Button", "Header", "Selection", "Tooltip", "Complementary"}
    for name, colors in sets.items():
        assert set(colors) == KEYS, name
        assert all(c.isValid() for c in colors.values()), name
    window = sets["Window"]
    # Text muss sich klar vom Hintergrund abheben, auch der gedämpfte
    assert abs(window["ForegroundNormal"].lightness() - window["BackgroundNormal"].lightness()) > 150
    assert abs(window["ForegroundInactive"].lightness() - window["BackgroundNormal"].lightness()) > 70
    assert (window["BackgroundNormal"].lightness() < 128) is dark


def test_palette_from_scheme_dims_disabled_text():
    palette = palette_from_scheme(SCHEMES[True])
    active = palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.WindowText)
    disabled = palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText)
    window = palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Window)
    assert window.name() == "#222226"
    assert active.name() == "#ffffff"
    assert window.lightness() < disabled.lightness() < active.lightness()
    assert palette.color(QPalette.ColorRole.Accent) == palette.color(QPalette.ColorRole.Highlight)


def test_inactive_under_kde(app):
    before = app.palette().color(QPalette.ColorRole.Window)
    integration = DesktopIntegration(app, desktop="KDE", dark=True)
    assert not integration.active
    assert app.property(SCHEME_PROPERTY) in (None, "")
    assert app.palette().color(QPalette.ColorRole.Window) == before


def test_gnome_follows_dark_and_light(app):
    integration = DesktopIntegration(app, desktop="ubuntu:GNOME", dark=True)
    assert integration.active and integration.dark
    assert app.property(SCHEME_PROPERTY) == str(SCHEMES[True])
    assert app.palette().color(QPalette.ColorRole.Window).name() == "#222226"
    if icon_theme_installed(ICON_THEMES[True]):
        assert QIcon.themeName() == "breeze-dark"
    integration.apply(False)
    assert app.property(SCHEME_PROPERTY) == str(SCHEMES[False])
    assert app.palette().color(QPalette.ColorRole.Window).name() == "#fafafb"
    if icon_theme_installed(ICON_THEMES[False]):
        assert QIcon.themeName() == "breeze"


UNDERLINE = QStyle.StyleHint.SH_UnderlineShortcut


def test_mnemonics_underlined_only_with_alt_outside_kde(app):
    app.setStyle("fusion")
    assert app.style().styleHint(UNDERLINE) == 1  # Fusion unterstreicht immer
    DesktopIntegration(app, desktop="GNOME", dark=True)
    assert isinstance(app.style(), AltMnemonicStyle)
    assert app.style().baseStyle().name().lower() == "fusion"
    assert app.style().styleHint(UNDERLINE) == 0  # ohne gedrückte Alt-Taste
    # die eigene Palette bleibt trotz Stilwechsel
    assert app.palette().color(QPalette.ColorRole.Window).name() == "#222226"
    DesktopIntegration(app, desktop="GNOME", dark=True)
    assert isinstance(app.style(), AltMnemonicStyle)  # nicht doppelt verpackt


def test_style_untouched_under_kde(app):
    app.setStyle("fusion")
    before = app.style()
    DesktopIntegration(app, desktop="KDE")
    assert app.style() is before


def test_restores_proportional_font_after_switch_to_fixed_pitch(app):
    fixed = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    if not QFontInfo(fixed).fixedPitch() or QFontInfo(app.font()).fixedPitch():
        pytest.skip("no distinct fixed-pitch and proportional fonts installed")
    integration = DesktopIntegration(app, desktop="GNOME", dark=False)
    app.setFont(fixed)  # so wie Qt es nach einem Hell/Dunkel-Wechsel unter GNOME tut
    integration.check_font()
    assert not QFontInfo(app.font()).fixedPitch()


def test_keeps_a_new_proportional_font(app):
    integration = DesktopIntegration(app, desktop="GNOME", dark=False)
    wanted = QFont(app.font())
    wanted.setPointSize(wanted.pointSize() + 3)
    app.setFont(wanted)
    integration.check_font()
    assert app.font().pointSize() == wanted.pointSize()


# -- XDG-Portal: nachgebaut auf einem privaten D-Bus --------------------------------------------------------------

jeepney = pytest.importorskip("jeepney")
from jeepney import DBusAddress, HeaderFields, MessageType, message_bus, new_error, new_method_return, new_signal  # noqa: E402,I001
from jeepney.io.blocking import open_dbus_connection  # noqa: E402


class FakePortal:
    """Beantwortet Settings.ReadOne/Read für color-scheme; ``read_one=False`` wie ein Portal vor Version 2."""

    def __init__(self, address: str, value: int, read_one: bool = True) -> None:
        self.conn = open_dbus_connection(address)
        self.conn.send_and_get_reply(message_bus.RequestName(PORTAL), timeout=5)
        self.value, self.read_one = value, read_one
        self.calls: list[str] = []
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                msg = self.conn.receive(timeout=0.2)
            except TimeoutError:
                continue
            if msg.header.message_type != MessageType.method_call:
                continue
            member = msg.header.fields.get(HeaderFields.member)
            self.calls.append(member)
            if member == "ReadOne" and self.read_one:
                self.conn.send(new_method_return(msg, "v", (("u", self.value),)))
            elif member == "Read":  # altes Read: Variante in Variante
                self.conn.send(new_method_return(msg, "v", (("v", ("u", self.value)),)))
            else:
                self.conn.send(new_error(msg, "org.freedesktop.DBus.Error.UnknownMethod"))

    def change(self, value: int) -> None:
        self.value = value
        signal = new_signal(DBusAddress(PORTAL_PATH, interface=PORTAL_SETTINGS), "SettingChanged", "ssv",
                            (APPEARANCE, "color-scheme", ("u", value)))
        self.conn.send(signal)

    def close(self) -> None:
        self._stop.set()
        self.thread.join(timeout=5)
        self.conn.close()


def _wait_for(app, condition, timeout=5.0, step=None) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if step:
            step()
        app.processEvents()
        if condition():
            return True
        time.sleep(0.05)
    return False


@pytest.mark.parametrize("read_one", [True, False])
def test_portal_value_is_read(private_bus, read_one):
    portal = FakePortal(private_bus, 1, read_one)
    try:
        assert PortalColorScheme(bus=private_bus).read() == 1
        assert portal.calls == (["ReadOne"] if read_one else ["ReadOne", "Read"])
    finally:
        portal.close()


def test_without_portal_nothing_is_read(private_bus):
    assert PortalColorScheme(bus=private_bus).read(timeout=2) is None


def test_portal_overrides_qt_and_follows_changes(app, private_bus):
    """Der Portalwert gilt (Qts GTK3-Thema meldet unter GNOME hell), auch nach einem Wechsel zur Laufzeit."""
    portal = FakePortal(private_bus, 1)
    integration = DesktopIntegration(app, desktop="ubuntu:GNOME", portal=PortalColorScheme(bus=private_bus))
    try:
        assert integration.dark is True
        assert app.palette().color(QPalette.ColorRole.Window).name() == "#222226"
        # bis der Listener angemeldet ist, könnte ein Signal verloren gehen: so lange erneut senden
        assert _wait_for(app, lambda: integration.dark is False, step=lambda: portal.change(2))
        assert app.palette().color(QPalette.ColorRole.Window).name() == "#fafafb"
        assert _wait_for(app, lambda: integration.dark is True, step=lambda: portal.change(1))
    finally:
        integration.close()
        portal.close()
