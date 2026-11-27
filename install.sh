#!/usr/bin/env bash
# Installiert HydraDL für den aktuellen Benutzer (ohne sudo):
#   ~/.local/bin/hydradl                      Startskript (zeigt auf dieses Repository)
#   ~/.local/share/applications/hydradl.desktop
#   ~/.local/share/mime/packages/hydradl-dlc.xml  (.dlc → HydraDL)
# Deinstallieren: ./install.sh --uninstall
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN="$HOME/.local/bin/hydradl"
DESKTOP="$HOME/.local/share/applications/hydradl.desktop"
MIME="$HOME/.local/share/mime/packages/hydradl-dlc.xml"
ICONS="$HOME/.local/share/icons/hicolor"
ICON_SIZES=(16x16 22x22 24x24 32x32)

refresh() {
    update-mime-database "$HOME/.local/share/mime" >/dev/null 2>&1 || true
    update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true
    # nur einen vorhandenen Symbol-Cache auffrischen; ohne Cache lesen Desktops die Ordner direkt
    if [[ -f "$ICONS/icon-theme.cache" ]] && command -v gtk-update-icon-cache >/dev/null; then
        gtk-update-icon-cache -f -t "$ICONS" >/dev/null 2>&1 || true
    fi
    command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 >/dev/null 2>&1 || true  # nur KDE Plasma
}

if [[ "${1:-}" == "--uninstall" ]]; then
    rm -f "$BIN" "$DESKTOP" "$MIME" "$ICONS/scalable/apps/hydradl.svg"
    for s in "${ICON_SIZES[@]}"; do rm -f "$ICONS/$s/apps/hydradl.svg"; done
    # .dlc-Zuordnung zu HydraDL entfernen (sonst zeigt sie auf die gelöschte Desktop-Datei)
    MIMEAPPS="${XDG_CONFIG_HOME:-$HOME/.config}/mimeapps.list"
    if [[ -f "$MIMEAPPS" ]]; then
        sed -i '/^application\/x-dlc-container=hydradl\.desktop;\?$/d' "$MIMEAPPS"
    fi
    refresh
    echo "HydraDL-Starter entfernt (Einstellungen in ~/.config/hydradl bleiben erhalten)."
    exit 0
fi

missing=()
python3 -c "import PySide6.QtQuick" 2>/dev/null || missing+=(python3-pyside6.qtquick python3-pyside6.qtquickcontrols2 python3-pyside6.qtwidgets python3-pyside6.qtnetwork)
python3 -c "import httpx" 2>/dev/null || missing+=(python3-httpx)
python3 -c "import keyring" 2>/dev/null || missing+=(python3-keyring)
python3 -c "import cryptography" 2>/dev/null || missing+=(python3-cryptography)
python3 -c "import jeepney" 2>/dev/null || missing+=(python3-jeepney)  # Desktop-Benachrichtigungen
command -v 7z >/dev/null || missing+=(7zip)
# Kirigami, KDE-Bedienelemente und Breeze-Symbole: unter KDE Plasma immer da, unter GNOME meist nicht
qt_path() { python3 -c "from PySide6.QtCore import QLibraryInfo as L; print(L.path(L.LibraryPath.$1))" 2>/dev/null; }
QML_DIR="$(qt_path QmlImportsPath)"
PLUGIN_DIR="$(qt_path PluginsPath)"
# QML-Module, die die Oberfläche importiert (Ordner → Paket)
for entry in org/kde/kirigami:qml6-module-org-kde-kirigami org/kde/desktop:qml6-module-org-kde-desktop \
             QtQuick/Dialogs:qml6-module-qtquick-dialogs QtQuick/Layouts:qml6-module-qtquick-layouts \
             QtQuick/Controls:qml6-module-qtquick-controls Qt/labs/qmlmodels:qml6-module-qt-labs-qmlmodels; do
    [[ -n "$QML_DIR" && -f "$QML_DIR/${entry%%:*}/qmldir" ]] || missing+=("${entry#*:}")
done
[[ -f /usr/share/icons/breeze/index.theme ]] || missing+=(kf6-breeze-icon-theme)
if (( ${#missing[@]} )); then
    echo "Fehlende Pakete: sudo apt install ${missing[*]}" >&2
    exit 1
fi

# Hinweise für GNOME (kein Abbruch)
if [[ ":${XDG_CURRENT_DESKTOP:-}:" == *:GNOME:* ]]; then
    if [[ ! -f "$PLUGIN_DIR/wayland-decoration-client/libadwaita.so" ]]; then
        echo "Empfohlen: sudo apt install qt6-wayland  (Fensterrahmen im GNOME-Stil)" >&2
    fi
    if command -v gnome-extensions >/dev/null && ! gnome-extensions list --enabled 2>/dev/null | grep -qi appindicator; then
        echo "Hinweis: Ohne AppIndicator-Erweiterung gibt es unter GNOME kein Tray-Symbol" \
             "(Ubuntu: Paket gnome-shell-ubuntu-extensions). Benachrichtigungen gehen trotzdem." >&2
    fi
fi

mkdir -p "$(dirname "$BIN")" "$(dirname "$DESKTOP")" "$(dirname "$MIME")"
# -P: aktuelles Verzeichnis nicht in sys.path (Start aus Download-Ordnern ist sonst riskant)
cat > "$BIN" <<EOF
#!/bin/sh
PYTHONPATH="$REPO\${PYTHONPATH:+:\$PYTHONPATH}" exec python3 -P -m hydradl "\$@"
EOF
chmod +x "$BIN"
sed "s|^Exec=hydradl|Exec=$BIN|" "$REPO/packaging/hydradl.desktop" > "$DESKTOP"
cp "$REPO/packaging/hydradl-dlc.xml" "$MIME"
# Logo: detaillierte Fassung skalierbar, vereinfachte für 16–32 px
install -Dm644 "$REPO/hydradl/ui/icons/hydradl.svg" "$ICONS/scalable/apps/hydradl.svg"
for s in "${ICON_SIZES[@]}"; do
    install -Dm644 "$REPO/hydradl/ui/icons/hydradl-small.svg" "$ICONS/$s/apps/hydradl.svg"
done
refresh
xdg-mime default hydradl.desktop application/x-dlc-container 2>/dev/null || true
echo "HydraDL installiert: im Anwendungsmenü als „HydraDL“, oder 'hydradl datei.dlc'."
