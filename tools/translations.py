#!/usr/bin/env python3
"""Maintain HydraDL translations (Qt Linguist tools, package qt6-l10n-tools).

  python3 tools/translations.py update              pull texts from Python/QML into hydradl/translations/*.ts
  python3 tools/translations.py export de [file]    print untranslated texts as JSON {"english": ""}
  python3 tools/translations.py fill de file.json    enter translations from JSON into hydradl_de.ts
  python3 tools/translations.py release             compile .ts to .qm (HydraDL loads these at runtime)
  python3 tools/translations.py status              state per language

Plural texts (%n) appear in the JSON as a list with one form per plural rule of the language.
The .ts files can also be edited with Qt Linguist.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from hydradl.i18n import LANGUAGES, TRANSLATIONS_DIR  # noqa: E402

QT_BIN_DIRS = ("/usr/lib/qt6/bin", "/usr/lib/x86_64-linux-gnu/qt6/bin", "/usr/lib/aarch64-linux-gnu/qt6/bin")
ALIASES = "tr+=_,QT_TR_NOOP+=N_"


def tool(name: str) -> str:
    for candidate in (shutil.which(name), shutil.which(f"{name}-qt6"), *(f"{d}/{name}" for d in QT_BIN_DIRS)):
        if candidate and Path(candidate).exists():
            return candidate
    sys.exit(f"{name} not found (install package qt6-l10n-tools)")


def ts_path(code: str) -> Path:
    return TRANSLATIONS_DIR / f"hydradl_{code}.ts"


def sources() -> list[str]:
    pkg = ROOT / "hydradl"
    files = sorted(pkg.rglob("*.py")) + sorted(pkg.rglob("*.qml"))
    return [str(f.relative_to(ROOT)) for f in files if "__pycache__" not in f.parts]


def update() -> None:
    TRANSLATIONS_DIR.mkdir(parents=True, exist_ok=True)
    lupdate = tool("lupdate")
    common = [lupdate, "-locations", "none", "-no-obsolete", "-tr-function-alias", ALIASES,
              "-source-language", "en", *sources()]
    for code in LANGUAGES:
        extra = ["-pluralonly"] if code == "en" else []
        subprocess.run([*common, *extra, "-target-language", code, "-ts", str(ts_path(code))], cwd=ROOT,
                       check=True)


def _load(code: str) -> ET.ElementTree:
    path = ts_path(code)
    if not path.exists():
        sys.exit(f"{path} missing - run 'update' first")
    return ET.parse(path)


def _write(tree: ET.ElementTree, code: str) -> None:
    ET.indent(tree, space="    ")
    body = ET.tostring(tree.getroot(), encoding="unicode")
    ts_path(code).write_text('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE TS>\n' + body + "\n",
                             encoding="utf-8")


def _messages(tree: ET.ElementTree):
    for context in tree.getroot().iter("context"):
        for message in context.iter("message"):
            yield message


def export(code: str, target: str | None) -> None:
    out: dict[str, object] = {}
    for message in _messages(_load(code)):
        source = message.findtext("source") or ""
        translation = message.find("translation")
        if translation is None or translation.get("type") not in ("unfinished", None):
            continue
        if message.get("numerus") == "yes":
            forms = [f.text or "" for f in translation.iter("numerusform")]
            if translation.get("type") == "unfinished" or not all(forms):
                out[source] = [""] * max(1, len(forms))
        elif translation.get("type") == "unfinished" or not (translation.text or ""):
            out[source] = ""
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if target:
        Path(target).write_text(text + "\n", encoding="utf-8")
        print(f"{len(out)} untranslated texts written to {target}")
    else:
        print(text)


def fill(code: str, source_file: str) -> None:
    data = json.loads(Path(source_file).read_text(encoding="utf-8"))
    tree = _load(code)
    done = missing = 0
    for message in _messages(tree):
        source = message.findtext("source") or ""
        value = data.get(source)
        if not value:
            continue
        translation = message.find("translation")
        if message.get("numerus") == "yes":
            forms = list(translation.iter("numerusform"))
            values = value if isinstance(value, list) else [value]
            if len(values) != len(forms) or not all(values):
                print(f"[{code}] plural forms do not match ({len(forms)} expected): {source!r}", file=sys.stderr)
                missing += 1
                continue
            for form, text in zip(forms, values):
                form.text = text
        else:
            if isinstance(value, list):
                value = value[0]
            translation.text = value
        translation.attrib.pop("type", None)
        done += 1
    _write(tree, code)
    print(f"[{code}] {done} texts entered" + (f", {missing} skipped" if missing else ""))


def release() -> None:
    lrelease = tool("lrelease")
    for code in LANGUAGES:
        path = ts_path(code)
        if path.exists():
            subprocess.run([lrelease, "-silent", str(path), "-qm", str(path.with_suffix(".qm"))], check=True)


def status() -> None:
    for code in LANGUAGES:
        if not ts_path(code).exists():
            print(f"{code}: no .ts file")
            continue
        total = finished = 0
        for message in _messages(_load(code)):
            total += 1
            translation = message.find("translation")
            finished += translation is not None and translation.get("type") is None
        print(f"{code}: {finished}/{total} translated")


def main(argv: list[str]) -> None:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return
    command, args = argv[0], argv[1:]
    if command == "update":
        update()
    elif command == "export" and args:
        export(args[0], args[1] if len(args) > 1 else None)
    elif command == "fill" and len(args) == 2:
        fill(args[0], args[1])
    elif command == "release":
        release()
    elif command == "status":
        status()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
