# HydraDL

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshot-dark.png">
  <img src="docs/screenshot-light.png" alt="HydraDL: Downloads-Ansicht mit laufendem Download, Multi-Hostern, Fehlermeldung und automatischem Entpacken">
</picture>

Download-Manager für KDE Plasma und GNOME (Python, PySide6, Kirigami): DLC-Container importieren,
Links prüfen, mit Premium-Konten herunterladen und Multipart-Archive automatisch entpacken.

HydraDL ist für Dateien gedacht, die du herunterladen darfst. Für Konten bei Hostern und Multi-Hostern
gelten deren Nutzungsbedingungen; HydraDL löst keine Captchas und umgeht keine Schutzmaßnahmen.

## Installation (Ubuntu 26.04, KDE Plasma oder GNOME)

```sh
sudo apt install python3-pyside6.qtquick python3-pyside6.qtquickcontrols2 python3-pyside6.qtwidgets \
    python3-pyside6.qtnetwork python3-pyside6.qtwebenginecore python3-pyside6.qtwebenginewidgets \
    python3-httpx python3-keyring python3-jeepney python3-cryptography 7zip \
    qml6-module-org-kde-kirigami qml6-module-org-kde-desktop qml6-module-qtquick-dialogs \
    kf6-breeze-icon-theme qt6-wayland
./install.sh          # Starter im Anwendungsmenü + .dlc-Zuordnung (nur im Benutzerprofil)
```

Unter KDE Plasma sind die KDE/Qt-Pakete der letzten zwei Zeilen meist schon da. Unter GNOME ziehen sie
einige KDE-Bibliotheken nach, aber kein Plasma. `install.sh` prüft die Pakete und nennt fehlende.

PySide6 muss aus den Ubuntu-Paketen kommen (passend zum System-Qt), sonst lädt Kirigami nicht.
Ohne Installation: `python3 -P -m hydradl [datei.dlc …]` im Projektordner.

## Bedienung

1. **Konto anlegen:** *Accounts → Add account* (deutsch: *Konten → Konto hinzufügen*), Dienst wählen.
   Bei DDownload öffnet sich danach das Login im Browserfenster; einmal anmelden (der Login ist durch
   ein Cloudflare-Captcha geschützt), HydraDL übernimmt die Sitzung und speichert sie im Schlüsselbund
   (KWallet bzw. GNOME-Schlüsselbund).
2. **DLC öffnen** (Strg+O, Doppelklick im Dateimanager oder ins Fenster ziehen). Die Links landen im
   **Linksammler** und werden geprüft. Vorher einmal unter *Settings → DLC decryption service*
   (deutsch: *Einstellungen → DLC-Entschlüsselungsdienst*) die Adresse eines solchen Dienstes eintragen.
   Bequemer mit *Settings → Import new DLC files from a folder automatically* (deutsch: *Neue DLC-Dateien
   automatisch aus einem Ordner importieren*): Dann übernimmt HydraDL jede `.dlc`-Datei, die im gewählten
   Ordner (vorgegeben: Downloadordner des Browsers) landet, während es läuft, genau einmal. Ältere
   Dateien bleiben außen vor, keine Datei wird verschoben oder gelöscht.
3. **Alle starten.** Fertige Archive (`.zip`+`.z01…`, `.zip.001`, `.7z.001`, `.partN.rar`, `.rar`+`.r00…`)
   werden automatisch mit 7z entpackt; Passwörter kommen aus dem Container, dem Paket
   (Rechtsklick → Paket bearbeiten) und der globalen Passwortliste in den Einstellungen.

Spaltenbreiten: Trennlinie im Spaltenkopf ziehen; die Breiten werden gemerkt
(`~/.config/hydradl/ui.json`), Menü ⋮ → *Reset column widths* stellt den Standard wieder her.

### Hoster und Multi-Hoster

Nur Premium bzw. API, keine Captchas und keine Free-Downloads.

| Dienst | Art | Kontofelder |
|---|---|---|
| DDownload | Hoster | Benutzername (nur Anzeige), optional API-Key; Anmeldung im Browserfenster |
| Rapidgator | Hoster | E-Mail, Passwort, ggf. 2FA-Code (nur beim ersten Anmelden) |
| 1fichier | Hoster | API-Key (1fichier.com → Mein Konto → Parameter → API-Key) |
| Nitroflare | Hoster | E-Mail, Premium-Key (Mitgliederbereich) |
| Real-Debrid | Multi-Hoster | API-Token (real-debrid.com/apitoken) |
| AllDebrid | Multi-Hoster | API-Key (alldebrid.com/apikeys) |
| Premiumize | Multi-Hoster | API-Key (premiumize.me → Account) |
| HTTP | direkt | – |

Wegewahl je Link: eigenes Premium-Konto beim Hoster zuerst, sonst ein Multi-Hoster, der den Hoster
unterstützt (Liste wird je Konto abgefragt und zwischengespeichert), sonst ein Free-Konto. Fällt ein
Multi-Hoster für einen Hoster aus, versucht HydraDL den nächsten. Die Hoster-Spalte zeigt dann z. B.
„rapidgator.net via Real-Debrid“.

### Sprache

Einstellungen → *Language*: *Automatic* nimmt die Systemsprache, falls angeboten, sonst Englisch.
Angeboten: English, Čeština, Deutsch, Español, Français, Hrvatski, Italiano, Magyar, Nederlands,
Polski, Português (Portugal), Slovenčina, Slovenščina. Der Wechsel wirkt sofort, auch für die Texte von
Qt und Kirigami (Dialogknöpfe, Seitenleiste); Zahlen- und Datumsformate folgen bei passender Sprache den
Systemeinstellungen. Neue Sprache: Kürzel in `LANGUAGES` in `hydradl/i18n.py` eintragen, dann
`update`, `export`, übersetzen, `fill`, `release` (siehe unten).

### GNOME

HydraDL bleibt eine Qt/Kirigami-Anwendung und sieht auch unter GNOME nach KDE aus, fügt sich aber ein:

- **Hell/Dunkel:** Außerhalb von Plasma folgt HydraDL der Einstellung des Desktops (auch beim Umschalten
  im laufenden Betrieb) mit eigenen Farbschemata im Adwaita-Stil (`hydradl/ui/colors/`) und Breeze-Symbolen.
  Die Einstellung kommt vom XDG-Portal (Qts GTK3-Thema meldet unter GNOME immer hell). Unter Plasma gilt
  wie bisher das Plasma-Farbschema.
- **Tastenkürzel** (Alt+Buchstabe) sind wie in GTK nur bei gedrückter Alt-Taste unterstrichen.
- **Fensterrahmen:** Mit `qt6-wayland` zeichnet Qt unter GNOME von selbst einen Rahmen im Adwaita-Stil.
- **Benachrichtigungen** gehen direkt an den Desktop (`org.freedesktop.Notifications`), also auch ohne
  Tray. Ein Klick darauf holt das Fenster nach vorn.
- **Tray:** Reines GNOME hat keinen. Dann ist *Im Tray weiterlaufen* ausgegraut, und das Schließen des
  Fensters beendet HydraDL. Ubuntu bringt die Erweiterung AppIndicators mit (Paket
  `gnome-shell-ubuntu-extensions`); damit gibt es das Tray-Symbol wie unter Plasma. Wer die Erweiterung
  erst nach dem Start von HydraDL einschaltet, sieht das Symbol nach einem Neustart von HydraDL (Qt prüft
  nur einmal, ob es einen Tray gibt).
- **Zugangsdaten** liegen im GNOME-Schlüsselbund (über python-keyring).

## Aufbau

| Pfad | Inhalt |
|---|---|
| `hydradl/core/engine.py` | Engine im eigenen Thread (asyncio): Warteschlange, Linkprüfung, Wegewahl, Downloads, Wiederholungen, Entpacken |
| `hydradl/core/http.py` | HTTP-Transfer mit Resume, Ratenbegrenzung, sicheren Dateinamen |
| `hydradl/core/dlc.py` | DLC-Entschlüsselung (externer Dienst, AES-128-CBC) |
| `hydradl/core/watch.py` | Beobachteter Ordner: neue `.dlc`-Dateien automatisch importieren |
| `hydradl/core/extract.py` | Multipart-Erkennung und 7z-Aufruf mit Passwortsuche und Fortschritt |
| `hydradl/hosters/` | Hoster-Plugins (`ddownload.py`, `rapidgator.py`, `onefichier.py`, `nitroflare.py`, `direct.py`) und Multi-Hoster (`realdebrid.py`, `alldebrid.py`, `premiumize.py`) |
| `hydradl/i18n.py` | Übersetzung: `_()` / `N_()`, Sprachwahl, Qt-Übersetzer |
| `hydradl/translations/` | `hydradl_<sprache>.ts` (Quelle, Qt Linguist) und `.qm` (geladen) |
| `hydradl/ui/` | Qt-Modelle, Brücke zu QML, Login-Fenster, QML-Oberfläche |
| `hydradl/ui/desktop.py`, `colors/` | Farben und Symbole außerhalb von Plasma (folgt Hell/Dunkel des Desktops) |
| `hydradl/ui/notify.py` | Desktop-Benachrichtigungen über D-Bus (jeepney), ohne Tray |
| `hydradl/ui/icons/` | Logo: `hydradl.svg` (ab 48 px), `hydradl-small.svg` (vereinfacht für 16–32 px) |

Daten: `~/.config/hydradl/` (Einstellungen, Konten ohne Geheimnisse), `~/.local/share/hydradl/queue.json`
(Warteschlange), `~/.local/state/hydradl/hydradl.log` (Log).

## Übersetzungen pflegen

Quelltexte sind Englisch: in QML `qsTr("…")`, in Python `_("… {name}").format(name=…)` (kein f-String
in `_()`), Klassenattribute mit `N_("…")`. Werkzeuge aus `qt6-l10n-tools`:

```sh
python3 tools/translations.py update            # neue/geänderte Texte in alle .ts übernehmen
python3 tools/translations.py export de de.json  # offene Texte als JSON zum Übersetzen
python3 tools/translations.py fill de de.json    # Übersetzungen eintragen (oder Qt Linguist nutzen)
python3 tools/translations.py release           # .qm erzeugen
python3 tools/translations.py status            # Stand je Sprache
```

`tests/test_i18n.py` prüft, dass jeder Katalog vollständig ist und die Platzhalter (`{name}`, `%1`)
zum englischen Text passen.

## Tests

```sh
QT_QPA_PLATFORM=offscreen python3 -m pytest -q
QT_QPA_PLATFORM=offscreen python3 tests/ui_screenshot.py /tmp/shots de   # Screenshots mit Beispieldaten
python3 tools/readme_screenshots.py   # Bilder oben in der README neu erzeugen (docs/, braucht python3-pil)
```

## Grenzen

- Keine Captcha-Unterstützung, daher keine Free-Downloads bei Hostern.
- DLC-Import braucht Internet und einen DLC-Entschlüsselungsdienst, dessen Adresse in den Einstellungen steht;
  HydraDL bringt keine Adresse mit. Ohne Eintrag lassen sich DLC-Dateien nicht importieren.
- Die Hoster- und Multi-Hoster-Plugins sind gegen nachgebaute API-Antworten getestet; echte Konten
  bestätigen erst den Ablauf im Betrieb (DDownload ist mit echtem Konto bestätigt).
- Übersetzungen außer Deutsch stammen ohne Prüfung durch Muttersprachler.
- Qt vor 6.12 sendet Fenstersymbole unter Wayland mit falsch behandeltem Alpha (QTBUG-152458): Kanten
  wirken im Dock hell. HydraDL gleicht das beim Fenstersymbol aus (`window_icon()` in
  `hydradl/ui/app.py`); mit Qt 6.12 entfällt der Ausgleich von selbst.

## Lizenz

HydraDL ist freie Software unter der GNU General Public License, Version 3 oder (nach Wahl) jeder
späteren Version (GPL-3.0-or-later). Das gilt auch für Logo und Übersetzungen. Wortlaut: [LICENSE](LICENSE).
