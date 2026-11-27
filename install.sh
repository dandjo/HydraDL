#!/usr/bin/env bash
# Installs HydraDL for the current user (without sudo):
#   ~/.local/bin/hydradl                      launcher script (points to this repository)
#   ~/.local/share/applications/hydradl.desktop
#   ~/.local/share/mime/packages/hydradl-dlc.xml  (.dlc → HydraDL)
# Uninstall: ./install.sh --uninstall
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
    # only refresh an existing icon cache; without a cache, desktops read the folders directly
    if [[ -f "$ICONS/icon-theme.cache" ]] && command -v gtk-update-icon-cache >/dev/null; then
        gtk-update-icon-cache -f -t "$ICONS" >/dev/null 2>&1 || true
    fi
    command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 >/dev/null 2>&1 || true  # KDE Plasma only
}

if [[ "${1:-}" == "--uninstall" ]]; then
    rm -f "$BIN" "$DESKTOP" "$MIME" "$ICONS/scalable/apps/hydradl.svg"
    for s in "${ICON_SIZES[@]}"; do rm -f "$ICONS/$s/apps/hydradl.svg"; done
    # remove the .dlc association with HydraDL (otherwise it points to the deleted desktop file)
    MIMEAPPS="${XDG_CONFIG_HOME:-$HOME/.config}/mimeapps.list"
    if [[ -f "$MIMEAPPS" ]]; then
        sed -i '/^application\/x-dlc-container=hydradl\.desktop;\?$/d' "$MIMEAPPS"
    fi
    refresh
    echo "HydraDL launcher removed (settings in ~/.config/hydradl are kept)."
    exit 0
fi

missing=()
python3 -c "import PySide6.QtQuick" 2>/dev/null || missing+=(python3-pyside6.qtquick python3-pyside6.qtquickcontrols2 python3-pyside6.qtwidgets python3-pyside6.qtnetwork)
python3 -c "import httpx" 2>/dev/null || missing+=(python3-httpx)
python3 -c "import keyring" 2>/dev/null || missing+=(python3-keyring)
python3 -c "import cryptography" 2>/dev/null || missing+=(python3-cryptography)
python3 -c "import jeepney" 2>/dev/null || missing+=(python3-jeepney)  # desktop notifications
command -v 7z >/dev/null || missing+=(7zip)
# Kirigami, KDE controls and Breeze icons: always present on KDE Plasma, usually not on GNOME
qt_path() { python3 -c "from PySide6.QtCore import QLibraryInfo as L; print(L.path(L.LibraryPath.$1))" 2>/dev/null; }
QML_DIR="$(qt_path QmlImportsPath)"
PLUGIN_DIR="$(qt_path PluginsPath)"
# QML modules the UI imports (folder → package)
for entry in org/kde/kirigami:qml6-module-org-kde-kirigami org/kde/desktop:qml6-module-org-kde-desktop \
             QtQuick/Dialogs:qml6-module-qtquick-dialogs QtQuick/Layouts:qml6-module-qtquick-layouts \
             QtQuick/Controls:qml6-module-qtquick-controls Qt/labs/qmlmodels:qml6-module-qt-labs-qmlmodels; do
    [[ -n "$QML_DIR" && -f "$QML_DIR/${entry%%:*}/qmldir" ]] || missing+=("${entry#*:}")
done
[[ -f /usr/share/icons/breeze/index.theme ]] || missing+=(kf6-breeze-icon-theme)
if (( ${#missing[@]} )); then
    echo "Missing packages: sudo apt install ${missing[*]}" >&2
    exit 1
fi

# Notes for GNOME (not fatal)
if [[ ":${XDG_CURRENT_DESKTOP:-}:" == *:GNOME:* ]]; then
    if [[ ! -f "$PLUGIN_DIR/wayland-decoration-client/libadwaita.so" ]]; then
        echo "Recommended: sudo apt install qt6-wayland  (GNOME-style window frame)" >&2
    fi
    if command -v gnome-extensions >/dev/null && ! gnome-extensions list --enabled 2>/dev/null | grep -qi appindicator; then
        echo "Note: Without the AppIndicator extension there is no tray icon under GNOME" \
             "(Ubuntu: package gnome-shell-ubuntu-extensions). Notifications still work." >&2
    fi
fi

mkdir -p "$(dirname "$BIN")" "$(dirname "$DESKTOP")" "$(dirname "$MIME")"
# -P: keep the current directory out of sys.path (starting from download folders is otherwise risky)
cat > "$BIN" <<EOF
#!/bin/sh
PYTHONPATH="$REPO\${PYTHONPATH:+:\$PYTHONPATH}" exec python3 -P -m hydradl "\$@"
EOF
chmod +x "$BIN"
sed "s|^Exec=hydradl|Exec=$BIN|" "$REPO/packaging/hydradl.desktop" > "$DESKTOP"
cp "$REPO/packaging/hydradl-dlc.xml" "$MIME"
# Logo: detailed scalable version, simplified one for 16–32 px
install -Dm644 "$REPO/hydradl/ui/icons/hydradl.svg" "$ICONS/scalable/apps/hydradl.svg"
for s in "${ICON_SIZES[@]}"; do
    install -Dm644 "$REPO/hydradl/ui/icons/hydradl-small.svg" "$ICONS/$s/apps/hydradl.svg"
done
refresh
xdg-mime default hydradl.desktop application/x-dlc-container 2>/dev/null || true
echo "HydraDL installed: in the application menu as \"HydraDL\", or run 'hydradl file.dlc'."
