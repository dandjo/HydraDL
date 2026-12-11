import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

Kirigami.Page {
    id: page

    title: qsTr("Downloads")
    padding: 0
    property var menuIds: []

    actions: [
        Kirigami.Action {
            text: hydra.running ? qsTr("Stop") : qsTr("Start")
            icon.name: hydra.running ? "media-playback-stop" : "media-playback-start"
            displayHint: Kirigami.DisplayHint.KeepVisible
            onTriggered: hydra.running ? hydra.stopDownloads() : hydra.startDownloads()
        },
        Kirigami.Action {
            text: qsTr("Open Container…")
            icon.name: "document-open"
            onTriggered: applicationWindow().openImportDialog()
        },
        Kirigami.Action {
            text: qsTr("Add Links…")
            icon.name: "list-add"
            onTriggered: applicationWindow().openAddLinks("")
        },
        Kirigami.Action {
            text: qsTr("Download Folder")
            icon.name: "folder-open"
            displayHint: Kirigami.DisplayHint.AlwaysHide
            onTriggered: hydra.openDownloadDir()
        },
        Kirigami.Action {
            text: qsTr("Expand All")
            icon.name: "expand"
            displayHint: Kirigami.DisplayHint.AlwaysHide
            onTriggered: view.expandAll()
        },
        Kirigami.Action {
            text: qsTr("Collapse All")
            icon.name: "collapse"
            displayHint: Kirigami.DisplayHint.AlwaysHide
            onTriggered: view.collapseAll()
        },
        Kirigami.Action {
            text: qsTr("Reset Column Widths")
            icon.name: "edit-reset"
            displayHint: Kirigami.DisplayHint.AlwaysHide
            onTriggered: view.resetColumns()
        }
    ]

    PackageView {
        id: view
        anchors.fill: parent
        visible: hydra.downloads.packageCount > 0
        treeModel: hydra.downloads
        stateKey: "queue"
        // size, hoster, progress, speed, remaining time, status
        fixedWidths: [Kirigami.Units.gridUnit * 6, Kirigami.Units.gridUnit * 11, Kirigami.Units.gridUnit * 9,
                      Kirigami.Units.gridUnit * 6, Kirigami.Units.gridUnit * 5, Kirigami.Units.gridUnit * 16]
        onMenuRequested: ids => {
            page.menuIds = ids
            if (ids.length)
                contextMenu.popup()
        }
        onRemoveRequested: ids => applicationWindow().confirmRemove("queue", ids, view.listItem)
        onItemActivated: (itemId, kind) => {
            if (kind === "package")
                applicationWindow().editPackage(itemId)
        }
    }

    Kirigami.PlaceholderMessage {
        anchors.centerIn: parent
        width: parent.width - Kirigami.Units.gridUnit * 4
        visible: hydra.downloads.packageCount === 0
        icon.name: "download"
        text: qsTr("No downloads")
        explanation: qsTr("Open a DLC container or drop it here. Checked links go to the link collector first.")
        helpfulAction: Kirigami.Action {
            text: qsTr("Open Container…")
            icon.name: "document-open"
            onTriggered: applicationWindow().openImportDialog()
        }
    }

    QQC2.Menu {
        id: contextMenu
        readonly property string firstPackage: hydra.downloads.packageIdsFor(page.menuIds)[0] ?? ""
        // Qt hands out the focus only when the menu has closed: actions that open a dialog run
        // afterwards via later(), so the dialog keeps the focus; otherwise the list gets it back
        property var afterClose: null
        function later(action) {
            afterClose = action
            close()
        }
        onClosed: {
            view.listItem.forceActiveFocus()
            const action = afterClose
            afterClose = null
            if (action)
                action()
        }

        QQC2.MenuItem {
            text: qsTr("Start")
            icon.name: "media-playback-start"
            onTriggered: hydra.resumeItems(page.menuIds)
        }
        QQC2.MenuItem {
            text: qsTr("Pause")
            icon.name: "media-playback-pause"
            onTriggered: hydra.pauseItems(page.menuIds)
        }
        QQC2.MenuItem {
            text: qsTr("Retry")
            icon.name: "view-refresh"
            onTriggered: hydra.retryItems("queue", page.menuIds)
        }
        QQC2.MenuSeparator {}
        QQC2.MenuItem {
            text: qsTr("Extract Now")
            icon.name: "archive-extract"
            enabled: contextMenu.firstPackage !== ""
            onTriggered: hydra.downloads.packageIdsFor(page.menuIds).forEach(id => hydra.extractPackage(id))
        }
        QQC2.MenuItem {
            text: qsTr("Edit Package (Name, Passwords)…")
            icon.name: "document-edit"
            enabled: contextMenu.firstPackage !== ""
            onTriggered: contextMenu.later(() => applicationWindow().editPackage(contextMenu.firstPackage))
        }
        QQC2.MenuItem {
            text: qsTr("Open Folder")
            icon.name: "folder-open"
            enabled: contextMenu.firstPackage !== ""
            onTriggered: hydra.openFolder(contextMenu.firstPackage)
        }
        QQC2.MenuSeparator {}
        QQC2.MenuItem {
            // the shortcut is shown in the menu; it only applies while the menu is open,
            // otherwise the list handles Delete itself (PackageView)
            action: QQC2.Action {
                text: qsTr("Remove…")
                icon.name: "edit-delete"
                shortcut: StandardKey.Delete
                enabled: contextMenu.visible
                onTriggered: contextMenu.later(() => applicationWindow().confirmRemove("queue", page.menuIds,
                                                                                       view.listItem))
            }
        }
    }

    footer: QQC2.ToolBar {
        position: QQC2.ToolBar.Footer
        leftPadding: Kirigami.Units.largeSpacing
        rightPadding: Kirigami.Units.largeSpacing
        RowLayout {
            anchors.fill: parent
            spacing: Kirigami.Units.largeSpacing
            RowLayout {
                spacing: Kirigami.Units.smallSpacing
                Kirigami.Icon {
                    source: hydra.running ? "media-playback-start" : "media-playback-stop"
                    Layout.preferredWidth: Kirigami.Units.iconSizes.small
                    Layout.preferredHeight: Kirigami.Units.iconSizes.small
                }
                QQC2.Label {
                    text: hydra.running ? qsTr("Running") : qsTr("Stopped")
                }
            }
            Kirigami.Separator { Layout.fillHeight: true }
            QQC2.Label { text: qsTr("%1 active · %2 queued").arg(hydra.activeCount).arg(hydra.queuedCount) }
            Item { Layout.fillWidth: true }
            QQC2.Label {
                text: hydra.speedText
                font.bold: true
                font.features: { "tnum": 1 }
            }
        }
    }
}
