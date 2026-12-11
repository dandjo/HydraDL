# HydraDL

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshot-dark.png">
  <img src="docs/screenshot-light.png" alt="HydraDL: downloads view with a running download, multi-hosters, an error message and automatic extraction">
</picture>

Download manager for KDE Plasma and GNOME (Python, PySide6, Kirigami): import DLC containers, check links,
download with premium accounts and extract multipart archives automatically.

HydraDL is meant for files you are allowed to download. Accounts with hosters and multi-hosters are subject to
their terms of use; HydraDL does not solve captchas and does not bypass protection measures.

## Installation (Ubuntu 26.04, KDE Plasma or GNOME)

```sh
sudo apt install python3-pyside6.qtquick python3-pyside6.qtquickcontrols2 python3-pyside6.qtwidgets \
    python3-pyside6.qtnetwork python3-pyside6.qtwebenginecore python3-pyside6.qtwebenginewidgets \
    python3-httpx python3-keyring python3-jeepney python3-cryptography 7zip \
    qml6-module-org-kde-kirigami qml6-module-org-kde-desktop qml6-module-qtquick-dialogs \
    kf6-breeze-icon-theme qt6-wayland
./install.sh          # launcher in the application menu + .dlc association (user profile only)
```

On KDE Plasma the KDE/Qt packages of the last two lines are usually installed already. On GNOME they pull in
a few KDE libraries, but no Plasma. `install.sh` checks the packages and names missing ones.

PySide6 must come from the Ubuntu packages (matching the system Qt), otherwise Kirigami does not load.
Without installing: `python3 -P -m hydradl [file.dlc …]` in the project folder.

## Usage

1. **Add an account:** *Accounts → Add Account…*, choose the service. For DDownload a browser window then
   opens for the login; sign in once (the login is protected by a Cloudflare captcha), and HydraDL takes over
   the session and stores it in the keyring (KWallet or GNOME Keyring).
2. **Open a DLC** (Ctrl+O, double-click in the file manager or drop it onto the window). The links go to the
   **Link Collector** and are checked. Beforehand, enter the address of a DLC decryption service once under
   *Settings → DLC decryption service*.
   More convenient with *Settings → Import new DLC files from a folder automatically*: HydraDL then imports
   every `.dlc` file that lands in the chosen folder (default: the browser's download folder) while it is
   running, exactly once. Older files are left alone; no file is moved or deleted.
3. **Start all.** Finished archives (`.zip`+`.z01…`, `.zip.001`, `.7z.001`, `.partN.rar`, `.rar`+`.r00…`) are
   extracted automatically with 7z; passwords come from the container, the package (right-click → Edit
   Package) and the global password list in the settings.

Selecting entries works as in a file manager: click, Ctrl+click and Shift+click, the arrow keys (with Shift to
extend), Ctrl+A for all. **Del** removes the selected entries; in the downloads list after a confirmation
(Enter confirms), which can also delete finished files.

Column widths: drag the separator in the column header; the widths are remembered
(`~/.config/hydradl/ui.json`), menu ⋮ → *Reset column widths* restores the defaults.

### Hosters and multi-hosters

Premium or API only, no captchas and no free downloads.

| Service | Type | Account fields |
|---|---|---|
| DDownload | hoster | user name (display only), optional API key; sign-in in a browser window |
| Rapidgator | hoster | email, password, 2FA code if needed (first sign-in only) |
| 1fichier | hoster | API key (1fichier.com → My account → Parameters → API key) |
| Nitroflare | hoster | email, premium key (members area) |
| Real-Debrid | multi-hoster | API token (real-debrid.com/apitoken) |
| AllDebrid | multi-hoster | API key (alldebrid.com/apikeys) |
| Premiumize | multi-hoster | API key (premiumize.me → Account) |
| HTTP | direct | – |

Route per link: your own premium account with the hoster first, otherwise a multi-hoster that supports the
hoster (the list is fetched per account and cached), otherwise a free account. If a multi-hoster fails for a
hoster, HydraDL tries the next one. The hoster column then shows e.g. "rapidgator.net via Real-Debrid".

### Language

Settings → *Language*: *Automatic* uses the system language if available, otherwise English.
Available: English, Čeština, Deutsch, Español, Français, Hrvatski, Italiano, Magyar, Nederlands, Polski,
Português (Portugal), Slovenčina, Slovenščina. Switching takes effect immediately, including the texts of Qt
and Kirigami (dialog buttons, sidebar); number and date formats follow the system settings for a matching
language. New language: add its code to `LANGUAGES` in `hydradl/i18n.py`, then `update`, `export`,
translate, `fill`, `release` (see below).

### GNOME

HydraDL stays a Qt/Kirigami application and looks like KDE on GNOME too, but fits in:

- **Light/dark:** Outside Plasma, HydraDL follows the desktop setting (also when it changes while running)
  with its own Adwaita-style color schemes (`hydradl/ui/colors/`) and Breeze icons. The setting comes from
  the XDG portal (Qt's GTK3 theme always reports light on GNOME). On Plasma, the Plasma color scheme applies
  as before.
- **Keyboard shortcuts** (Alt+letter) are underlined only while Alt is held, as in GTK.
- **Window frame:** With `qt6-wayland`, Qt draws an Adwaita-style frame on GNOME by itself.
- **Notifications** go straight to the desktop (`org.freedesktop.Notifications`), so they work without a
  tray. Clicking one brings the window to the front.
- **Tray:** Plain GNOME has none. Then *Keep running in the system tray* is greyed out, and closing the
  window quits HydraDL. Ubuntu ships the AppIndicators extension (package `gnome-shell-ubuntu-extensions`);
  with it the tray icon works as on Plasma. If you enable the extension after HydraDL has started, the icon
  appears after restarting HydraDL (Qt checks only once whether a tray exists).
- **Credentials** are stored in GNOME Keyring (via python-keyring).

## Structure

| Path | Contents |
|---|---|
| `hydradl/core/engine.py` | engine in its own thread (asyncio): queue, link check, route choice, downloads, retries, extraction |
| `hydradl/core/http.py` | HTTP transfer with resume, rate limiting, safe file names |
| `hydradl/core/dlc.py` | DLC decryption (external service, AES-128-CBC) |
| `hydradl/core/watch.py` | watched folder: import new `.dlc` files automatically |
| `hydradl/core/extract.py` | multipart detection and 7z calls with password search and progress |
| `hydradl/hosters/` | hoster plugins (`ddownload.py`, `rapidgator.py`, `onefichier.py`, `nitroflare.py`, `direct.py`) and multi-hosters (`realdebrid.py`, `alldebrid.py`, `premiumize.py`) |
| `hydradl/i18n.py` | translation: `_()` / `N_()`, language choice, Qt translators |
| `hydradl/translations/` | `hydradl_<language>.ts` (source, Qt Linguist) and `.qm` (loaded) |
| `hydradl/ui/` | Qt models, bridge to QML, login window, QML user interface |
| `hydradl/ui/desktop.py`, `colors/` | colors and icons outside Plasma (follows the desktop's light/dark setting) |
| `hydradl/ui/notify.py` | desktop notifications over D-Bus (jeepney), without a tray |
| `hydradl/ui/icons/` | logo: `hydradl.svg` (48 px and up), `hydradl-small.svg` (simplified for 16–32 px) |

Data: `~/.config/hydradl/` (settings, accounts without secrets), `~/.local/share/hydradl/queue.json` (queue),
`~/.local/state/hydradl/hydradl.log` (log).

## Maintaining translations

Source texts are English: in QML `qsTr("…")`, in Python `_("… {name}").format(name=…)` (no f-string inside
`_()`), class attributes with `N_("…")`. Tools from `qt6-l10n-tools`:

```sh
python3 tools/translations.py update            # take new/changed texts into all .ts files
python3 tools/translations.py export de de.json  # open texts as JSON for translating
python3 tools/translations.py fill de de.json    # enter translations (or use Qt Linguist)
python3 tools/translations.py release           # build .qm files
python3 tools/translations.py status            # progress per language
```

`tests/test_i18n.py` checks that every catalog is complete and that the placeholders (`{name}`, `%1`) match
the English text.

## Tests

```sh
QT_QPA_PLATFORM=offscreen python3 -m pytest -q
QT_QPA_PLATFORM=offscreen python3 tests/ui_screenshot.py /tmp/shots de   # screenshots with demo data
python3 tools/readme_screenshots.py   # regenerate the images at the top of this README (docs/, needs python3-pil)
```

## Limitations

- No captcha support, hence no free downloads from hosters.
- DLC import needs internet access and a DLC decryption service whose address is set in the settings;
  HydraDL does not ship an address. Without it, DLC files cannot be imported.
- The hoster and multi-hoster plugins are tested against recreated API responses; only real accounts confirm
  the flow in practice (DDownload is confirmed with a real account).
- Translations other than German have not been reviewed by native speakers.
- Qt before 6.12 sends window icons on Wayland with mishandled alpha (QTBUG-152458): edges look light in the
  dock. HydraDL compensates for this in the window icon (`window_icon()` in `hydradl/ui/app.py`); with
  Qt 6.12 the compensation is skipped automatically.

## License

HydraDL is free software under the GNU General Public License, version 3 or (at your option) any later
version (GPL-3.0-or-later). This also covers the logo and the translations. Full text: [LICENSE](LICENSE).
