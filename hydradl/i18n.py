"""Übersetzungen: Quelltexte sind Englisch, Kataloge liegen als Qt-.qm in hydradl/translations.

Im Code:   _("Text {name}").format(name=…)   übersetzt sofort (lupdate-Kontext "").
           N_("Text")                       markiert nur; übersetzt wird später mit _(wert).
Kein f-String innerhalb von _(): lupdate findet ihn nicht und zur Laufzeit gäbe es keinen Treffer.
Ohne QCoreApplication (Tests, Engine ohne GUI) bleibt der englische Text stehen.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

try:
    from PySide6.QtCore import QCoreApplication
except ImportError:  # pragma: no cover - PySide6 fehlt
    QCoreApplication = None  # type: ignore[assignment,misc]

log = logging.getLogger(__name__)

# Sprachcode -> Name in der Sprache selbst (Reihenfolge = Anzeige in den Einstellungen:
# Englisch als Standard zuerst, dann alphabetisch nach Eigenname)
LANGUAGES: dict[str, str] = {
    "en": "English",
    "cs": "Čeština",
    "de": "Deutsch",
    "es": "Español",
    "fr": "Français",
    "hr": "Hrvatski",
    "it": "Italiano",
    "hu": "Magyar",
    "nl": "Nederlands",
    "pl": "Polski",
    "pt": "Português",
    "sk": "Slovenčina",
    "sl": "Slovenščina",
}
# Gebietsschema für Zahlen und Datum, wo Qt sonst eine andere Variante wählt (pt -> Brasilien)
_LOCALES = {"pt": "pt_PT"}
# Ersatz, wenn Qt selbst keinen Katalog für die Sprache mitbringt
_QT_FALLBACK = {"pt": "pt_BR"}
AUTO = "auto"
DEFAULT = "en"
TRANSLATIONS_DIR = Path(__file__).resolve().parent / "translations"
# Kataloge der Bibliotheken unter <prefix>/share/locale/<sprache>/LC_MESSAGES
_KDE_CATALOGS = ("libkirigami6_qt", "kwidgetsaddons6_qt")
_QT_CATALOGS = ("qtbase", "qtdeclarative")


def _(text: str) -> str:
    """Englischen Text in die aktive Sprache übersetzen."""
    if QCoreApplication is None or not text:
        return text
    return QCoreApplication.translate("", text)


def N_(text: str) -> str:  # noqa: N802 - übliche Schreibweise
    """Text nur für lupdate markieren (z. B. Klassenattribute); übersetzt wird bei der Anzeige."""
    return text


def system_languages() -> list[str]:
    """Bevorzugte Sprachen des Systems als Kürzel (z. B. ["de", "en"])."""
    try:
        from PySide6.QtCore import QLocale

        names = QLocale.system().uiLanguages()
    except ImportError:  # pragma: no cover
        names = []
    if not names:
        names = [v for v in (os.environ.get("LANGUAGE", "").split(":") + [os.environ.get("LC_ALL", ""),
                                                                           os.environ.get("LC_MESSAGES", ""),
                                                                           os.environ.get("LANG", "")]) if v]
    out = []
    for name in names:
        code = name.replace("_", "-").split("-")[0].split(".")[0].lower()
        if code and code not in out:
            out.append(code)
    return out


def resolve(setting: str | None) -> str:
    """Einstellung ("auto" oder Kürzel) in eine angebotene Sprache auflösen."""
    if setting and setting != AUTO:
        return setting if setting in LANGUAGES else DEFAULT
    for code in system_languages():
        if code in LANGUAGES:
            return code
    return DEFAULT


def prepare_environment(setting: str | None) -> str:
    """Vor dem Anlegen der QApplication aufrufen: KDE-Bibliotheken (gettext) folgen LANGUAGE."""
    code = resolve(setting)
    old = os.environ.get("LANGUAGE", "")
    rest = [x for x in old.split(":") if x and x.split("_")[0] != code]
    os.environ["LANGUAGE"] = ":".join([code, *rest]) if code != "en" else ":".join(["en_US", *rest])
    return code


class Translations:
    """Hält die installierten QTranslator-Objekte und tauscht sie beim Sprachwechsel aus."""

    def __init__(self) -> None:
        self.language = ""
        self._translators: list = []

    def apply(self, setting: str | None) -> str:
        from PySide6.QtCore import QLibraryInfo, QLocale, QStandardPaths, QTranslator

        code = resolve(setting)
        app = QCoreApplication.instance()
        for tr in self._translators:
            app.removeTranslator(tr)
        self._translators.clear()

        system = QLocale.system()
        locale = system if system.name().split("_")[0] == code else QLocale(_LOCALES.get(code, code))
        QLocale.setDefault(locale)

        files: list[Path] = []
        own = TRANSLATIONS_DIR / f"hydradl_{code}.qm"
        if own.exists():
            files.append(own)  # bei Englisch nur die Pluralformen
        if code != "en":
            qt_dir = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath))
            for name in _QT_CATALOGS:
                path = qt_dir / f"{name}_{code}.qm"
                if not path.exists() and code in _QT_FALLBACK:
                    path = qt_dir / f"{name}_{_QT_FALLBACK[code]}.qm"
                files.append(path)
            for name in _KDE_CATALOGS:
                found = QStandardPaths.locate(QStandardPaths.StandardLocation.GenericDataLocation,
                                              f"locale/{code}/LC_MESSAGES/{name}.qm")
                if found:
                    files.append(Path(found))
        for path in files:
            tr = QTranslator(app)
            if path.exists() and tr.load(str(path)):
                app.installTranslator(tr)
                self._translators.append(tr)
            else:
                log.debug("Translation catalogue not loadable: %s", path)
        self.language = code
        log.info("Language: %s (%d catalogues)", code, len(self._translators))
        return code
