"""Übersetzungen: Sprachauflösung, Vollständigkeit der Kataloge, Platzhalter, Umschalten zur Laufzeit."""

import re
import xml.etree.ElementTree as ET

import pytest

from hydradl import i18n
from hydradl.i18n import LANGUAGES, TRANSLATIONS_DIR

PLACEHOLDER = re.compile(r"\{[a-z_]+\}|%[0-9]")


def test_resolve(monkeypatch):
    monkeypatch.setattr(i18n, "system_languages", lambda: ["fr", "de"])
    assert i18n.resolve("auto") == "fr"
    assert i18n.resolve("hr") == "hr"
    assert i18n.resolve("xx") == "en"
    monkeypatch.setattr(i18n, "system_languages", lambda: ["ja", "zh"])
    assert i18n.resolve("auto") == "en"
    assert i18n.resolve(None) == "en"


def test_prepare_environment_puts_language_first(monkeypatch):
    monkeypatch.setenv("LANGUAGE", "de_AT:de:en")
    assert i18n.prepare_environment("pl") == "pl"
    assert i18n.os.environ["LANGUAGE"] == "pl:de_AT:de:en"
    monkeypatch.setenv("LANGUAGE", "de")
    i18n.prepare_environment("en")
    assert i18n.os.environ["LANGUAGE"] == "en_US:de"


@pytest.mark.parametrize("code", [c for c in LANGUAGES if c != "en"])
def test_catalog_complete_and_placeholders_match(code):
    ts = TRANSLATIONS_DIR / f"hydradl_{code}.ts"
    assert ts.exists() and ts.with_suffix(".qm").exists()
    problems = []
    for message in ET.parse(ts).getroot().iter("message"):
        source = message.findtext("source") or ""
        translation = message.find("translation")
        if translation is None or translation.get("type") in ("unfinished", "vanished", "obsolete"):
            problems.append(f"offen: {source!r}")
            continue
        forms = [f.text or "" for f in translation.iter("numerusform")] or [translation.text or ""]
        want = sorted(set(PLACEHOLDER.findall(source)))
        for form in forms:
            if not form.strip() or sorted(set(PLACEHOLDER.findall(form))) != want:
                problems.append(f"{source!r} -> {form!r}")
    assert not problems, "\n".join(problems[:20])


def test_switch_language_at_runtime():
    QtCore = pytest.importorskip("PySide6.QtCore")
    from hydradl.ui import fmt

    app = QtCore.QCoreApplication.instance() or QtCore.QCoreApplication([])
    translations = i18n.Translations()
    try:
        assert translations.apply("de") == "de"
        assert i18n._("Downloading") == "Lädt"
        assert fmt.percent(0.42) == "42 %"
        assert fmt.percent(0.29) == "29 %"
        assert QtCore.QCoreApplication.translate("RemoveDialog", "Remove the %n selected entries from the list?",
                                                 "", 3) == "Die 3 ausgewählten Einträge aus der Liste entfernen?"
        translations.apply("pt")
        assert QtCore.QLocale().name() == "pt_PT"
        assert i18n._("Downloading") != "Downloading"
    finally:
        translations.apply("en")
    assert i18n._("Downloading") == "Downloading"
    assert QtCore.QCoreApplication.translate("RemoveDialog", "Remove the %n selected entries from the list?",
                                             "", 1) == "Remove the selected entry from the list?"
    assert app is not None
