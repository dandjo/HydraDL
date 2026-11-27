import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

Kirigami.PromptDialog {
    id: dialog

    property string stage: "queue"
    property var itemIds: []
    property bool offerDelete: false

    title: qsTr("Remove")
    subtitle: qsTr("Remove the %n selected entries from the list?", "", itemIds.length)
    standardButtons: QQC2.Dialog.Ok | QQC2.Dialog.Cancel
    onOpened: deleteFiles.checked = false
    onAccepted: hydra.removeItems(stage, itemIds, offerDelete && deleteFiles.checked)

    QQC2.CheckBox {
        id: deleteFiles
        visible: dialog.offerDelete
        text: qsTr("Also delete finished files from the disk")
    }
}
