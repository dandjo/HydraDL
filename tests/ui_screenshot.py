"""Startet die Oberfläche offscreen mit Beispieldaten und speichert Screenshots.

Aufruf:  QT_QPA_PLATFORM=offscreen python3 tests/ui_screenshot.py <ausgabeordner> [sprache, z. B. de]
             [gnome-light|gnome-dark|breeze-light|breeze-dark]
Der dritte Wert zeigt die Farben, die HydraDL außerhalb von KDE Plasma nutzt (hydradl/ui/desktop.py), oder die
Plasma-Farbschemata Breeze Hell/Dunkel. Fenstergröße über HYDRADL_SHOT_SIZE (Standard 1400x800).
README-Bilder in docs/:  LC_ALL=en_US.UTF-8 QT_SCALE_FACTOR=2 HYDRADL_SHOT_SIZE=1280x540 … en breeze-light|breeze-dark
Nutzt ein temporäres XDG-Profil, das echte Profil bleibt unberührt. Kontoprüfungen und Entpacken sind
abgeschaltet, es gibt also keinen Netzverkehr.
"""

import json
import os
import sys
import tempfile
import time
from pathlib import Path

out = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/hydradl-shots")
language = sys.argv[2] if len(sys.argv) > 2 else "en"
desktop_mode = sys.argv[3] if len(sys.argv) > 3 else ""
WIDTH, HEIGHT = (int(v) for v in os.environ.get("HYDRADL_SHOT_SIZE", "1400x800").split("x"))
out.mkdir(parents=True, exist_ok=True)
profile = Path(tempfile.mkdtemp(prefix="hydradl-profile-"))
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
    os.environ[var] = str(profile / var.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hydradl import paths  # noqa: E402

now = time.time()
MiB = 1024 * 1024
RG = "https://rapidgator.net/file/"
# Beispielmeldungen als Quelltext + Werte; übersetzt werden sie erst, wenn die Sprache geladen ist
MESSAGES = {
    "l3": ("AllDebrid is preparing the link", {}),
    "l5": ("File not found (HTTP {code})", {"code": 404}),
    "l11": ("File no longer exists", {}),
    "l12": ("Will be downloaded via {service}", {"service": "AllDebrid"}),
    "p4": ("Extracting {name}", {"name": "fotoarchiv.part1.rar"}),
    "rapidgator.net": ("Rapidgator: email address or password is wrong", {}),
}
queue = {
    "version": 1, "meta": {"running": False},
    "packages": [
        {"name": "Urlaubsvideos 2026", "id": "p1", "stage": "queue", "passwords": ["geheim"],
         "folder": str(profile / "dl" / "Urlaubsvideos 2026"), "extract_state": "none", "source": "urlaub.dlc",
         "links": [
             {"url": "https://ddownload.com/abc1", "id": "l1", "name": "urlaub.part1.rar", "size": 1000 * MiB,
              "hoster": "ddownload.com", "state": "finished", "downloaded": 1000 * MiB},
             {"url": "https://ddownload.com/abc2", "id": "l2", "name": "urlaub.part2.rar", "size": 1000 * MiB,
              "hoster": "ddownload.com", "state": "downloading", "downloaded": 420 * MiB},
             {"url": RG + "a" * 32, "id": "l3", "name": "urlaub.part3.rar", "size": 1000 * MiB,
              "hoster": "rapidgator.net", "via": "AllDebrid", "state": "waiting", "retry_at": now + 9},
             {"url": "https://ddownload.com/abc4", "id": "l4", "name": "urlaub.part4.rar", "size": 312 * MiB,
              "hoster": "ddownload.com", "state": "queued"},
             {"url": "https://ddownload.com/abc5", "id": "l5", "name": "urlaub.part5.rar", "size": 312 * MiB,
              "hoster": "ddownload.com", "state": "failed"},
         ]},
        {"name": "Fotoarchiv 2025", "id": "p4", "stage": "queue", "extract_state": "running", "extract_progress": 0.63,
         "folder": str(profile / "dl" / "Fotoarchiv 2025"),
         "links": [
             {"url": RG + "b" * 32, "id": "l8", "name": "fotoarchiv.part1.rar", "size": 2000 * MiB,
              "hoster": "rapidgator.net", "via": "Real-Debrid", "state": "finished", "downloaded": 2000 * MiB},
             {"url": "https://1fichier.com/?abcde12345", "id": "l9", "name": "fotoarchiv.part2.rar",
              "size": 1500 * MiB, "hoster": "1fichier.com", "state": "finished", "downloaded": 1500 * MiB},
         ]},
        {"name": "Projektdateien", "id": "p2", "stage": "queue", "extract_state": "done",
         "folder": str(profile / "dl" / "Projektdateien"),
         "links": [{"url": "https://example.org/projekt.zip", "id": "l6", "name": "projekt.zip", "size": 40 * MiB,
                    "hoster": "http", "state": "finished", "downloaded": 40 * MiB}]},
        {"name": "Dokumente", "id": "p3", "stage": "collector", "links": [
            {"url": "https://ddownload.com/x1", "id": "l10", "name": "dokumente.zip", "size": 80 * MiB,
             "hoster": "ddownload.com", "state": "online"},
            {"url": "https://nitroflare.com/view/ABC", "id": "l11", "name": "dokumente.z01", "size": 100 * MiB,
             "hoster": "nitroflare.com", "state": "offline"},
            {"url": "https://katfile.com/xyz", "id": "l12", "name": "dokumente.z02", "size": 100 * MiB,
             "hoster": "katfile.com", "state": "unknown"}]},
    ],
}
paths.data_dir().mkdir(parents=True, exist_ok=True)
(paths.data_dir() / "queue.json").write_text(json.dumps(queue))

from PySide6.QtCore import QMetaObject, QObject, Q_ARG, QTimer, QUrl  # noqa: E402
from PySide6.QtQml import QQmlApplicationEngine  # noqa: E402
from PySide6.QtQuick import QQuickItem  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from hydradl.core import engine as enginemod  # noqa: E402
from hydradl.core.accounts import AccountStore  # noqa: E402
from hydradl.core.engine import Engine  # noqa: E402
from hydradl.core.model import LinkState  # noqa: E402
from hydradl.core.settings import Settings  # noqa: E402
from hydradl.ui import app as appmod  # noqa: E402
from hydradl.ui.bridge import Bridge  # noqa: E402
from hydradl.i18n import Translations, _, prepare_environment  # noqa: E402


def message(key: str) -> str:
    text, values = MESSAGES.get(key, ("", {}))
    return _(text).format(**values) if text else ""


store = AccountStore(profile / "accounts.json", use_keyring=False)
for hoster, fields, state in (
        ("ddownload.com", {"username": "ich@example.org"},
         dict(valid=True, premium=True, expires=now + 40 * 86400, traffic_left=180 * 1024 ** 3)),
        ("real-debrid.com", {"username": "rdnutzer"}, dict(valid=True, premium=True, expires=now + 12 * 86400)),
        ("rapidgator.net", {"username": "ich@example.org"},
         dict(valid=False)),
        ("1fichier.com", {"username": "ich@example.org"}, dict(valid=True, premium=True, enabled=False))):
    acc = store.add(hoster, fields, {"x": "y"})
    for key, value in state.items():
        setattr(acc, key, value)
    acc.checked_at = now - 300


async def _no_check(*args, **kwargs) -> None:
    return None


def _load_as_written(path):
    """Wie load_packages, aber laufende/wartende Zustände und Entpackfortschritt so wie im Beispiel."""
    packages, meta = _load_packages(path)
    raw = {p["id"]: p for p in queue["packages"]}
    for pkg in packages:
        pkg.extract_progress = raw[pkg.id].get("extract_progress", 0.0)
        pkg.extract_message = message(pkg.id)
        for link, src in zip(pkg.links, raw[pkg.id]["links"]):
            link.state, link.message = LinkState(src["state"]), message(link.id)
            if link.state == LinkState.DOWNLOADING:
                link.speed = 12.4 * MiB
    return packages, meta


_load_packages = enginemod.load_packages
enginemod.load_packages = _load_as_written


appmod._choose_style()
prepare_environment(language)
app = QApplication(sys.argv[:1])
if desktop_mode:
    from hydradl.ui.desktop import DesktopIntegration

    dark = desktop_mode.endswith("dark")
    desktop = DesktopIntegration(app, desktop="GNOME", dark=dark)  # Symbole, Alt-Kürzel, Farbschema
    if desktop_mode.startswith("breeze"):
        from hydradl.ui.desktop import SCHEME_PROPERTY, palette_from_scheme

        scheme = Path("/usr/share/color-schemes") / ("BreezeDark.colors" if dark else "BreezeLight.colors")
        app.setProperty(SCHEME_PROPERTY, str(scheme))
        app.setPalette(palette_from_scheme(scheme))
translations = Translations()
translations.apply(language)
for acc in store.all():
    acc.message = message(acc.hoster) or acc.message
bridge = Bridge()
settings = Settings(download_dir=str(profile / "dl"), dlc_watch_dir=str(profile / "Downloads"), language=language)
engine = Engine(settings, store, paths.data_dir() / "queue.json", bridge.post_events)
engine._check_accounts = _no_check  # keine echten Kontoprüfungen
engine._queue_extract = lambda pkg: None  # Beispiel-Entpacken bleibt stehen
_real_stats = engine._stats


def _demo_stats():
    """Statusleiste wie bei laufenden Downloads; die Engine selbst startet nichts (kein Netzverkehr)."""
    active = sum(link.state == LinkState.DOWNLOADING for pkg in engine.packages for link in pkg.links)
    return {**_real_stats(), "active": active, "running": True}


engine._stats = _demo_stats
bridge.attach(engine)
engine.start()
QTimer.singleShot(500, lambda: bridge.post_events([("running", True)]))
qml = QQmlApplicationEngine()
warnings = []
qml.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
qml.rootContext().setContextProperty("hydra", bridge)
qml.load(QUrl.fromLocalFile(str(appmod.QML_DIR / "Main.qml")))
if not qml.rootObjects():
    print("QML LOAD FAILED", *warnings, sep="\n")
    sys.exit(1)
win = qml.rootObjects()[0]
win.setProperty("width", WIDTH)
win.setProperty("height", HEIGHT)


def change_language(setting: str) -> None:  # wie in hydradl/ui/app.py
    translations.apply(setting)
    qml.retranslate()
    bridge.retranslate()


bridge.languageRequested.connect(change_language)
switch_to = "de" if language == "en" else "en"


def page(name):
    def do():
        QMetaObject.invokeMethod(win, "showPage", Q_ARG("QVariant", name))

        def expand():
            for item in win.findChildren(QQuickItem):
                if item.metaObject().indexOfMethod("expandAll()") >= 0 and item.isVisible():
                    QMetaObject.invokeMethod(item, "expandAll")
        QTimer.singleShot(300, expand)
    return do


def call(method, *args):
    return lambda: QMetaObject.invokeMethod(win, method, *[Q_ARG("QVariant", a) for a in args])


def popup(object_name, method="open"):
    def do():
        obj = win.findChild(QObject, object_name)
        if obj is None:
            warnings.append(f"Objekt {object_name} nicht gefunden")
        else:
            QMetaObject.invokeMethod(obj, method)
    return do


def close_popups():
    for name in ("addLinksDialog", "packageDialog", "addAccountDialog"):
        obj = win.findChild(QObject, name)
        if obj is not None and obj.property("visible"):
            QMetaObject.invokeMethod(obj, "close")


def narrow(wide=False):
    win.setProperty("width", WIDTH if wide else 900)
    win.setProperty("height", HEIGHT if wide else 640)


# (Dateiname, Aktion vor dem Bild)
steps = [
    ("downloads", page("downloads")),
    ("collector", page("collector")),
    ("accounts", page("accounts")),
    ("account-dialog", popup("addAccountDialog")),
    ("account-dialog-rapidgator", lambda: win.findChild(QObject, "accountServiceBox").setProperty(
        "currentIndex", [t["name"] for t in bridge.accountTypes].index("rapidgator.net"))),
    ("settings", lambda: (close_popups(), page("settings")())),
    ("links-dialog", call("openAddLinks", "https://ddownload.com/abc\nhttps://rg.to/file/xyz")),
    ("package-dialog", lambda: (close_popups(), call("editPackage", "p4")())),
    ("downloads-narrow", lambda: (close_popups(), narrow(), page("downloads")())),
    ("downloads-collapsed", lambda: win.findChild(QObject, "globalDrawer").setProperty("collapsed", True)),  # wie „Close Sidebar“
    # Sprachwechsel zur Laufzeit über die Einstellungen
    (f"switched-{switch_to}-settings",
     lambda: (win.findChild(QObject, "globalDrawer").setProperty("collapsed", False), narrow(wide=True),
              bridge.saveSettings({"language": switch_to}), page("settings")())),
    (f"switched-{switch_to}-downloads", page("downloads")),
]
step = {"i": 0}


def shoot() -> None:
    i = step["i"]
    if i > 0:
        win.grabWindow().save(str(out / f"{steps[i - 1][0]}.png"))
    if i < len(steps):
        steps[i][1]()
        step["i"] += 1
        QTimer.singleShot(900, shoot)
    else:
        engine.shutdown()
        print("WARNINGS:", *warnings, sep="\n  ") if warnings else print("keine QML-Warnungen")
        app.quit()


def teardown() -> None:
    global qml
    win.close()
    del qml


QTimer.singleShot(1200, shoot)
app.exec()
teardown()
