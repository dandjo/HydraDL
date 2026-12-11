import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

Kirigami.PromptDialog {
    id: dialog

    property string stage: "queue"
    property var itemIds: []
    property bool offerDelete: false
    // gets the focus back after closing (e.g. the list, so Delete and the arrow keys keep working)
    property Item returnFocus: null

    title: qsTr("Remove")
    subtitle: qsTr("Remove the %n selected entries from the list?", "", itemIds.length)
    standardButtons: QQC2.Dialog.Ok | QQC2.Dialog.Cancel
    onOpened: deleteFiles.checked = false
    onAccepted: hydra.removeItems(stage, itemIds, offerDelete && deleteFiles.checked)
    onClosed: {
        if (returnFocus)
            returnFocus.forceActiveFocus()
        returnFocus = null
    }

    // Enter confirms like the default button of a message box; on a focused Cancel button it cancels
    Shortcut {
        sequences: ["Return", "Enter"]
        enabled: dialog.opened
        onActivated: {
            const cancel = dialog.standardButton(QQC2.Dialog.Cancel)
            if (cancel && cancel.activeFocus)
                dialog.reject()
            else
                dialog.accept()
        }
    }

    QQC2.CheckBox {
        id: deleteFiles
        visible: dialog.offerDelete
        text: qsTr("Also delete finished files from the disk")
    }
}
