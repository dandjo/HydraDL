"""Translations: source texts are English, catalogs are Qt .qm files in hydradl/translations.

In code:   _("Text {name}").format(name=…)   translates immediately (lupdate context "").
           N_("Text")                       only marks; translated later with _(value).
No f-string inside _(): lupdate does not find it and at runtime there would be no match.
Without QCoreApplication (tests, engine without GUI) the English text stays as is.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

try:
    from PySide6.QtCore import QCoreApplication
except ImportError:  # pragma: no cover - PySide6 missing
    QCoreApplication = None  # type: ignore[assignment,misc]

log = logging.getLogger(__name__)

# Language code -> name in the language itself (order = display in the settings:
# English as default first, then alphabetical by native name)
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
# Locale for numbers and dates where Qt would otherwise pick another variant (pt -> Brazil)
_LOCALES = {"pt": "pt_PT"}
# Fallback when Qt itself ships no catalog for the language
_QT_FALLBACK = {"pt": "pt_BR"}
AUTO = "auto"
DEFAULT = "en"
TRANSLATIONS_DIR = Path(__file__).resolve().parent / "translations"
# Library catalogs under <prefix>/share/locale/<language>/LC_MESSAGES
_KDE_CATALOGS = ("libkirigami6_qt", "kwidgetsaddons6_qt")
_QT_CATALOGS = ("qtbase", "qtdeclarative")


def _(text: str) -> str:
    """Translate English text into the active language."""
    if QCoreApplication is None or not text:
        return text
    return QCoreApplication.translate("", text)


def N_(text: str) -> str:  # noqa: N802 - conventional spelling
    """Mark text for lupdate only (e.g. class attributes); translation happens at display time."""
    return text


def system_languages() -> list[str]:
    """Preferred system languages as codes (e.g. ["de", "en"])."""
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
    """Resolve the setting ("auto" or code) to an offered language."""
    if setting and setting != AUTO:
        return setting if setting in LANGUAGES else DEFAULT
    for code in system_languages():
        if code in LANGUAGES:
            return code
    return DEFAULT


def prepare_environment(setting: str | None) -> str:
    """Call before creating the QApplication: KDE libraries (gettext) follow LANGUAGE."""
    code = resolve(setting)
    old = os.environ.get("LANGUAGE", "")
    rest = [x for x in old.split(":") if x and x.split("_")[0] != code]
    os.environ["LANGUAGE"] = ":".join([code, *rest]) if code != "en" else ":".join(["en_US", *rest])
    return code


class Translations:
    """Holds the installed QTranslator objects and swaps them on language change."""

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
            files.append(own)  # for English only the plural forms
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
