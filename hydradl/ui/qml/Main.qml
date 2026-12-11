import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import QtQuick.Dialogs
import org.kde.kirigami as Kirigami

Kirigami.ApplicationWindow {
    id: root

    title: "HydraDL"
    width: Kirigami.Units.gridUnit * 70
    height: Kirigami.Units.gridUnit * 42
    minimumWidth: Kirigami.Units.gridUnit * 36
    minimumHeight: Kirigami.Units.gridUnit * 22

    property string currentPage: "downloads"

    function showPage(name) {
        if (name === currentPage && pageStack.depth > 0)
            return
        currentPage = name
        const page = {downloads: downloadsPage, collector: collectorPage, accounts: accountsPage,
                      settings: settingsPage}[name]
        pageStack.clear()
        pageStack.push(page)
    }
    function openImportDialog() { importDialog.open() }
    function openAddLinks(text) {
        addLinksDialog.linksText = text ?? ""
        addLinksDialog.open()
    }
    function editPackage(packageId) {
        packageDialog.load(packageId)
        packageDialog.returnFocus = root.activeFocusItem
        packageDialog.open()
    }
    // focusItem: gets the focus back after the dialog (default: what has it now)
    function confirmRemove(stage, ids, focusItem) {
        if (!ids || ids.length === 0)
            return
        removeDialog.stage = stage
        removeDialog.itemIds = ids
        removeDialog.offerDelete = hydra.hasFinished(stage, ids)
        removeDialog.returnFocus = focusItem ?? root.activeFocusItem
        removeDialog.open()
    }
    function pasteLinks() {
        openAddLinks(hydra.clipboardText())
    }

    onClosing: close => {
        if (hydra.settings.close_to_tray) {
            close.accepted = false
            root.hide()
        }
    }

    globalDrawer: Kirigami.GlobalDrawer {
        id: drawer
        objectName: "globalDrawer"
        isMenu: false
        modal: false
        collapsible: true
        collapsed: !root.wideScreen
        showHeaderWhenCollapsed: true
        title: "HydraDL"
        // Custom header: Kirigami's default header has no padding, so the logo sticks to the window edge.
        // Logo centered above the items' icons, title flush with their labels. Dimensions as in the
        // KDE style: padding mediumSpacing + smallSpacing, icon smallMedium, then largeSpacing up to the text.
        // Collapsed, the bar is as wide as an item with an icon, and the logo stays in place.
        header: Item {
            id: drawerHeader
            readonly property real itemPadding: Kirigami.Units.mediumSpacing + Kirigami.Units.smallSpacing
            readonly property real iconCenter: itemPadding + Kirigami.Units.iconSizes.smallMedium / 2
            readonly property real textX: itemPadding + Kirigami.Units.iconSizes.smallMedium + Kirigami.Units.largeSpacing

            implicitWidth: drawer.collapsed ? 2 * iconCenter
                                            : textX + drawerTitle.implicitWidth + Kirigami.Units.largeSpacing
            implicitHeight: Kirigami.Units.mediumSpacing + Math.max(drawerLogo.height, drawerTitle.implicitHeight)

            Kirigami.Icon {
                id: drawerLogo
                source: hydra.logoUrl
                width: Kirigami.Units.iconSizes.medium
                height: width
                x: drawerHeader.iconCenter - width / 2
                y: Kirigami.Units.mediumSpacing
            }
            Kirigami.Heading {
                id: drawerTitle
                text: drawer.title
                visible: !drawer.collapsed
                elide: Text.ElideRight
                x: drawerHeader.textX
                width: Math.max(0, drawerHeader.width - x - Kirigami.Units.smallSpacing)
                anchors.verticalCenter: drawerLogo.verticalCenter
            }
        }
        actions: [
            Kirigami.Action {
                text: qsTr("Downloads")
                icon.name: "download"
                checkable: true
                checked: root.currentPage === "downloads"
                onTriggered: root.showPage("downloads")
            },
            Kirigami.Action {
                text: hydra.collector.linkCount > 0 ? qsTr("Link Collector (%1)").arg(hydra.collector.linkCount)
                                                    : qsTr("Link Collector")
                icon.name: "view-list-details"
                checkable: true
                checked: root.currentPage === "collector"
                onTriggered: root.showPage("collector")
            },
            Kirigami.Action {
                text: qsTr("Accounts")
                icon.name: "im-user"
                checkable: true
                checked: root.currentPage === "accounts"
                onTriggered: root.showPage("accounts")
            },
            Kirigami.Action {
                text: qsTr("Settings")
                icon.name: "settings-configure"
                checkable: true
                checked: root.currentPage === "settings"
                onTriggered: root.showPage("settings")
            }
        ]
    }

    pageStack.initialPage: downloadsPage
    pageStack.globalToolBar.style: Kirigami.ApplicationHeaderStyle.ToolBar
    pageStack.columnView.columnResizeMode: Kirigami.ColumnView.SingleColumn

    DownloadsPage { id: downloadsPage; visible: false }
    CollectorPage { id: collectorPage; visible: false }
    AccountsPage { id: accountsPage; visible: false }
    SettingsPage { id: settingsPage; visible: false }

    AddLinksDialog { id: addLinksDialog; objectName: "addLinksDialog" }
    PackageDialog { id: packageDialog; objectName: "packageDialog" }
    RemoveDialog { id: removeDialog }

    FileDialog {
        id: importDialog
        title: qsTr("Open Container or Link List")
        fileMode: FileDialog.OpenFiles
        nameFilters: [qsTr("DLC containers (*.dlc)"), qsTr("Link lists (*.txt)"), qsTr("All files (*)")]
        onAccepted: {
            hydra.importFiles(selectedFiles)
            root.showPage("collector")
        }
    }

    Shortcut {
        sequences: [StandardKey.Open]
        onActivated: root.openImportDialog()
    }
    Shortcut {
        sequence: "Ctrl+Shift+V"
        onActivated: root.pasteLinks()
    }

    Connections {
        target: hydra
        function onNotification(level, text) {
            root.showPassiveNotification(text, level === "error" ? "long" : "short")
        }
    }

    // drag files (.dlc) or text with links into the window
    DropArea {
        parent: root.contentItem
        anchors.fill: parent
        keys: ["text/uri-list", "text/plain"]
        onEntered: drag => drag.accept(Qt.CopyAction)
        onDropped: drop => {
            if (drop.hasUrls) {
                const files = drop.urls.filter(u => u.toString().startsWith("file:"))
                const web = drop.urls.filter(u => !u.toString().startsWith("file:"))
                if (files.length) {
                    hydra.importFiles(files)
                    root.showPage("collector")
                }
                if (web.length)
                    hydra.addLinks(web.join("\n"), "")
            } else if (drop.hasText) {
                hydra.addLinks(drop.text, "")
            }
            drop.accept(Qt.CopyAction)
        }
        Rectangle {
            anchors.fill: parent
            visible: parent.containsDrag
            color: Qt.alpha(Kirigami.Theme.highlightColor, 0.15)
            border.color: Kirigami.Theme.highlightColor
            border.width: 2
            Kirigami.Heading {
                anchors.centerIn: parent
                text: qsTr("Drop to add")
            }
        }
    }
}
