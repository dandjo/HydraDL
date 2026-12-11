import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

Kirigami.Page {
    id: page

    title: qsTr("Link Collector")
    padding: 0
    property var menuIds: []

    actions: [
        Kirigami.Action {
            text: qsTr("Start All")
            icon.name: "media-playback-start"
            enabled: hydra.collector.packageCount > 0
            displayHint: Kirigami.DisplayHint.KeepVisible
            onTriggered: {
                hydra.confirmAll(true)
                applicationWindow().showPage("downloads")
            }
        },
        Kirigami.Action {
            text: qsTr("Move All to Downloads")
            icon.name: "go-next"
            enabled: hydra.collector.packageCount > 0
            onTriggered: hydra.confirmAll(false)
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
            text: qsTr("Remove Offline Links")
            icon.name: "edit-clear"
            displayHint: Kirigami.DisplayHint.AlwaysHide
            onTriggered: hydra.removeOffline()
        },
        Kirigami.Action {
            text: qsTr("Reset Column Widths")
            icon.name: "edit-reset"
            displayHint: Kirigami.DisplayHint.AlwaysHide
            onTriggered: view.resetColumns()
        },
        Kirigami.Action {
            text: qsTr("Remove All")
            icon.name: "edit-clear-all"
            displayHint: Kirigami.DisplayHint.AlwaysHide
            enabled: hydra.collector.packageCount > 0
            onTriggered: applicationWindow().confirmRemove("collector", hydra.collector.packageIds())
        }
    ]

    PackageView {
        id: view
        anchors.fill: parent
        visible: hydra.collector.packageCount > 0
        treeModel: hydra.collector
        stateKey: "collector"
        // size, hoster, status
        fixedWidths: [Kirigami.Units.gridUnit * 6, Kirigami.Units.gridUnit * 11, Kirigami.Units.gridUnit * 18]
        onMenuRequested: ids => {
            page.menuIds = ids
            if (ids.length)
                contextMenu.popup()
        }
        onRemoveRequested: ids => hydra.removeItems("collector", ids, false)
        onItemActivated: (itemId, kind) => {
            if (kind === "package")
                applicationWindow().editPackage(itemId)
        }
    }

    Kirigami.PlaceholderMessage {
        anchors.centerIn: parent
        width: parent.width - Kirigami.Units.gridUnit * 4
        visible: hydra.collector.packageCount === 0
        icon.name: "view-list-details"
        text: qsTr("The link collector is empty")
        explanation: qsTr("Open a DLC container, drop it into the window or paste links (Ctrl+Shift+V).")
        helpfulAction: Kirigami.Action {
            text: qsTr("Open Container…")
            icon.name: "document-open"
            onTriggered: applicationWindow().openImportDialog()
        }
    }

    QQC2.Menu {
        id: contextMenu
        readonly property string firstPackage: hydra.collector.packageIdsFor(page.menuIds)[0] ?? ""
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
            onTriggered: hydra.confirmItems(page.menuIds, true)
        }
        QQC2.MenuItem {
            text: qsTr("Move to Downloads")
            icon.name: "go-next"
            onTriggered: hydra.confirmItems(page.menuIds, false)
        }
        QQC2.MenuItem {
            text: qsTr("Check Again")
            icon.name: "view-refresh"
            onTriggered: hydra.retryItems("collector", page.menuIds)
        }
        QQC2.MenuSeparator {}
        QQC2.MenuItem {
            text: qsTr("Edit Package (Name, Passwords, Folder)…")
            icon.name: "document-edit"
            enabled: contextMenu.firstPackage !== ""
            onTriggered: contextMenu.later(() => applicationWindow().editPackage(contextMenu.firstPackage))
        }
        QQC2.MenuSeparator {}
        QQC2.MenuItem {
            // the shortcut is shown in the menu; it only applies while the menu is open,
            // otherwise the list handles Delete itself (PackageView)
            action: QQC2.Action {
                text: qsTr("Remove")
                icon.name: "edit-delete"
                shortcut: StandardKey.Delete
                enabled: contextMenu.visible
                onTriggered: contextMenu.later(() => hydra.removeItems("collector", page.menuIds, false))
            }
        }
    }
}
