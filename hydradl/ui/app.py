"""Programmstart: Qt-Anwendung, Einzelinstanz, Tray, QML-Oberfläche."""

from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import os
import sys
from pathlib import Path

from PySide6.QtCore import QByteArray, QLibraryInfo, QObject, QUrl, Slot
from PySide6.QtGui import QIcon, QImage
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon
from shiboken6 import delete as delete_now

from .. import APP_ID, APP_NAME, __version__, paths
from ..core.accounts import AccountStore
from ..core.engine import Engine
from ..core.settings import load_settings, settings_path
from ..i18n import Translations, _, prepare_environment
from .bridge import Bridge
from .desktop import DesktopIntegration
from .notify import DesktopNotifier

log = logging.getLogger("hydradl")

QML_DIR = Path(__file__).resolve().parent / "qml"
ICON_DIR = Path(__file__).resolve().parent / "icons"
ICON_LARGE = ICON_DIR / "hydradl.svg"  # ab 48 px
ICON_SMALL = ICON_DIR / "hydradl-small.svg"  # 16–32 px, vereinfacht


# Qt vor 6.12 schickt Fenstersymbole unter Wayland (xdg-toplevel-icon) mit nicht vormultipliziertem Alpha,
# der Compositor liest sie als vormultipliziert: halbtransparente Kanten werden zu hell (QTBUG-152458).
ICON_ALPHA_FIXED_IN = (6, 12)


def app_icon(compensate_alpha: bool = False) -> QIcon:
    """Programmsymbol: kleine Größen aus der vereinfachten Fassung, große aus der detaillierten.

    ``compensate_alpha``: Farbwerte vorab mit Alpha multiplizieren (Ausgleich für QTBUG-152458).
    """
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QImageReader, QPixmap

    icon = QIcon()
    for size in (16, 22, 24, 32, 48, 64, 96, 128, 256, 512):
        reader = QImageReader(str(ICON_SMALL if size <= 32 else ICON_LARGE))
        reader.setScaledSize(QSize(size, size))
        image = reader.read()
        if not image.isNull():
            icon.addPixmap(QPixmap.fromImage(premultiplied_as_straight(image) if compensate_alpha else image))
    return icon if not icon.isNull() else QIcon.fromTheme("folder-download")


def premultiplied_as_straight(image: QImage) -> QImage:
    """Vormultiplizierte Farbwerte als nicht vormultipliziert ausgeben: Farbe a·C bei Alpha a.

    Liest der Empfänger die Daten fälschlich als vormultipliziert, ergibt sich genau das richtige Bild.
    """
    result = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    result.reinterpretAsFormat(QImage.Format.Format_ARGB32)
    return result


def needs_icon_alpha_workaround(platform: str, qt_version: tuple[int, ...]) -> bool:
    """Fenstersymbol ausgleichen? Nur Wayland, nur Qt-Versionen mit QTBUG-152458."""
    return platform.startswith("wayland") and tuple(qt_version[:2]) < ICON_ALPHA_FIXED_IN


def window_icon(app: QApplication) -> QIcon:
    """Fenstersymbol für Fensterleiste, Taskleiste und Fensterwechsler."""
    version = tuple(QLibraryInfo.version().segments())
    return app_icon(compensate_alpha=needs_icon_alpha_workaround(app.platformName(), version))


def _setup_logging(debug: bool) -> None:
    log_dir = paths.state_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        logging.handlers.RotatingFileHandler(log_dir / "hydradl.log", maxBytes=2_000_000, backupCount=3,
                                             encoding="utf-8"),
        logging.StreamHandler(sys.stderr),
    ]
    logging.basicConfig(level=logging.DEBUG if debug else logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def _server_name() -> str:
    return f"{APP_ID}-{os.getuid()}"


def _send_to_running(files: list[str], token: str = "") -> bool:
    """Übergibt Dateien an eine laufende Instanz; True, wenn es eine gibt.

    ``token``: Aktivierungs-Token dieses Starts (Wayland), damit die laufende Instanz ihr Fenster nach vorn holen darf.
    """
    sock = QLocalSocket()
    sock.connectToServer(_server_name())
    if not sock.waitForConnected(500):
        return False
    sock.write(QByteArray(json.dumps({"files": files, "token": token}).encode()))
    sock.flush()
    sock.waitForBytesWritten(1000)
    sock.disconnectFromServer()
    return True


def _choose_style() -> None:
    if os.environ.get("QT_QUICK_CONTROLS_STYLE"):
        return
    from PySide6.QtQuickControls2 import QQuickStyle

    qml_root = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.QmlImportsPath))
    QQuickStyle.setStyle("org.kde.desktop" if (qml_root / "org/kde/desktop").is_dir() else "Fusion")


class Tray(QObject):
    def __init__(self, app: QApplication, bridge: Bridge, window) -> None:
        super().__init__(app)
        self.bridge = bridge
        self.window = window
        self.icon = QSystemTrayIcon(app_icon(), app)  # Tray läuft über D-Bus, ohne den Wayland-Fehler
        self.icon.setToolTip(APP_NAME)
        # Benachrichtigungen direkt an den Desktop: gehen auch ohne Tray (reines GNOME)
        self.notifier = DesktopNotifier(APP_ID if QIcon.hasThemeIcon(APP_ID) else ICON_LARGE.as_uri(), self)
        self.notifier.activated.connect(self.show_window)
        menu = QMenu()
        self.show_action = menu.addAction(QIcon.fromTheme("window"), "", self.show_window)
        self.toggle = menu.addAction("", self._toggle_running)
        menu.addSeparator()
        self.quit_action = menu.addAction(QIcon.fromTheme("application-exit"), "", app.quit)
        self._menu = menu
        self.icon.setContextMenu(menu)
        self.icon.activated.connect(self._activated)
        bridge.runningChanged.connect(self._update)
        bridge.statsChanged.connect(self._update)
        bridge.notification.connect(self._notify)
        bridge.languageChanged.connect(self._update)
        self._update()
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.icon.show()

    @Slot()
    @Slot(str)
    def show_window(self, token: str = "") -> None:
        if token:  # Wayland: Qt übergibt das Token beim nächsten requestActivate an den Compositor
            os.environ["XDG_ACTIVATION_TOKEN"] = token
        self.window.show()
        self.window.raise_()
        self.window.requestActivate()

    def _activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.window.isVisible() and self.window.isActive():
                self.window.hide()
            else:
                self.show_window()

    def _toggle_running(self) -> None:
        (self.bridge.stopDownloads if self.bridge.running else self.bridge.startDownloads)()

    def _update(self) -> None:
        running = self.bridge.running
        self.show_action.setText(_("Show Window"))
        self.quit_action.setText(_("Quit"))
        self.toggle.setText(_("Stop Downloads") if running else _("Start Downloads"))
        self.toggle.setIcon(QIcon.fromTheme("media-playback-stop" if running else "media-playback-start"))
        tip = APP_NAME
        if running:
            tip += " – " + _("{count} active, {speed}").format(count=self.bridge.activeCount,
                                                              speed=self.bridge.speedText)
        self.icon.setToolTip(tip)

    def _notify(self, level: str, text: str) -> None:
        # Desktop-Benachrichtigung nur, wenn das Fenster nicht im Vordergrund ist
        if self.window.isActive() or level not in ("success", "error", "warning"):
            return
        if self.notifier.notify(level, APP_NAME, text, _("Show Window")):
            return
        icon = {"success": QSystemTrayIcon.MessageIcon.Information, "warning": QSystemTrayIcon.MessageIcon.Warning,
                "error": QSystemTrayIcon.MessageIcon.Critical}[level]
        if self.icon.isVisible():  # ohne Benachrichtigungsdienst über das Tray-Symbol
            self.icon.showMessage(APP_NAME, text, icon, 8000)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    parser = argparse.ArgumentParser(prog="hydradl", description=f"{APP_NAME} {__version__}")
    parser.add_argument("files", nargs="*", help="DLC containers or text files with links")
    parser.add_argument("--debug", action="store_true", help="verbose logging")
    args, qt_args = parser.parse_known_args(argv[1:])
    files = [str(Path(f).resolve()) if not f.startswith(("http://", "https://")) else f for f in args.files]

    _setup_logging(args.debug)
    # vor dem Start von Qt sichern: Qt verbraucht das Token beim ersten Fenster
    startup_token = os.environ.get("XDG_ACTIVATION_TOKEN", "")
    _choose_style()
    settings = load_settings()
    prepare_environment(settings.language)  # vor der QApplication: KDE-Bibliotheken lesen LANGUAGE
    # QtWebEngine (Login-Fenster) muss vor der QApplication geladen werden
    from PySide6.QtCore import QCoreApplication, Qt

    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    try:
        import PySide6.QtWebEngineWidgets  # noqa: F401
    except ImportError:
        log.info("QtWebEngine not installed – no login window for hosters")
    app = QApplication([argv[0], *qt_args])
    app.setApplicationName(APP_ID)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setDesktopFileName(APP_ID)
    app.setQuitOnLastWindowClosed(False)
    if not QIcon.themeName():
        QIcon.setThemeName("breeze")
    desktop = DesktopIntegration(app)  # außerhalb von Plasma: eigene Farben, folgt Hell/Dunkel
    app.setWindowIcon(window_icon(app))
    translations = Translations()
    translations.apply(settings.language)

    if _send_to_running(files, startup_token):
        log.info("Passing %d file(s) to the running instance", len(files))
        return 0
    server = QLocalServer()
    QLocalServer.removeServer(_server_name())
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    if not server.listen(_server_name()):
        log.warning("Single-instance server not available: %s", server.errorString())

    accounts = AccountStore()
    accounts.load()
    bridge = Bridge()
    engine = Engine(settings, accounts, paths.data_dir() / "queue.json", bridge.post_events,
                    settings_path=settings_path())
    bridge.attach(engine)
    engine.start()

    qml = QQmlApplicationEngine()
    qml.rootContext().setContextProperty("hydra", bridge)
    qml.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
    if not qml.rootObjects():
        log.error("Could not load the user interface")
        engine.shutdown()
        return 1
    window = qml.rootObjects()[0]
    tray = Tray(app, bridge, window)
    bridge.showWindowRequested.connect(tray.show_window)

    def change_language(setting: str) -> None:
        translations.apply(setting)
        qml.retranslate()
        bridge.retranslate()

    bridge.languageRequested.connect(change_language)
    app.lastWindowClosed.connect(
        lambda: None if (bridge.settings.get("close_to_tray") and QSystemTrayIcon.isSystemTrayAvailable())
        else app.quit())

    def on_connection() -> None:
        while server.hasPendingConnections():
            sock = server.nextPendingConnection()

            def read(sock=sock) -> None:
                if sock.bytesAvailable() == 0 and sock.state() == QLocalSocket.LocalSocketState.ConnectedState:
                    return
                try:
                    data = json.loads(bytes(sock.readAll()).decode() or "{}")
                except ValueError:
                    data = {}
                incoming = [f for f in data.get("files", []) if isinstance(f, str)]
                if incoming:
                    bridge.importFiles(incoming)
                token = data.get("token")
                tray.show_window(token if isinstance(token, str) else "")

            sock.disconnected.connect(read)
            sock.disconnected.connect(sock.deleteLater)

    server.newConnection.connect(on_connection)

    if files:
        bridge.importFiles(files)

    # SIGTERM/SIGINT (Abmelden, kill, Strg+C) sauber beenden, damit die Warteschlange gespeichert wird
    import signal
    from PySide6.QtCore import QTimer

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *args: app.quit())
    tick = QTimer()
    tick.timeout.connect(lambda: None)  # gibt Python regelmäßig die Kontrolle für Signale
    tick.start(300)

    rc = app.exec()
    engine.shutdown()
    server.close()
    tray.icon.hide()
    tray.notifier.close()
    desktop.close()
    # Oberfläche vor der Brücke abbauen, sonst werten Bindungen ein totes `hydra` aus. Sofort löschen:
    # deleteLater greift ohne laufende Ereignisschleife nicht mehr.
    del window
    delete_now(qml)
    del qml
    del tray
    return rc
