import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import QtQuick.Dialogs
import org.kde.kirigami as Kirigami

Kirigami.Dialog {
    id: dialog

    property string packageId: ""
    property bool inQueue: false
    property string origFolder: ""
    // gets the focus back after closing (e.g. the list, so Delete and the arrow keys keep working)
    property Item returnFocus: null

    function load(id) {
        const info = hydra.packageInfo(id)
        packageId = id
        inQueue = info.stage === "queue"
        nameField.text = info.name ?? ""
        passwords.text = info.passwordsText ?? ""
        folderField.text = info.effectiveFolder ?? ""
        origFolder = folderField.text
        comment.text = info.comment ?? ""
        extractInfo.text = info.extract_message ?? ""
    }

    title: qsTr("Edit Package")
    preferredWidth: Kirigami.Units.gridUnit * 32
    padding: Kirigami.Units.largeSpacing * 2
    standardButtons: QQC2.Dialog.Save | QQC2.Dialog.Cancel

    onClosed: {
        if (returnFocus)
            returnFocus.forceActiveFocus()
        returnFocus = null
    }
    onAccepted: hydra.updatePackage(packageId, {
        name: nameField.text,
        passwordsText: passwords.text,
        folder: folderField.text !== origFolder ? folderField.text : "",
        comment: comment.text
    })

    Kirigami.FormLayout {
        QQC2.TextField {
            id: nameField
            Kirigami.FormData.label: qsTr("Name:")
            Layout.fillWidth: true
            Layout.minimumWidth: Kirigami.Units.gridUnit * 20
        }
        RowLayout {
            Kirigami.FormData.label: qsTr("Target folder:")
            Layout.fillWidth: true
            spacing: Kirigami.Units.smallSpacing
            QQC2.TextField {
                id: folderField
                Layout.fillWidth: true
            }
            QQC2.Button {
                icon.name: "document-open-folder"
                display: QQC2.AbstractButton.IconOnly
                text: qsTr("Choose Folder")
                onClicked: folderDialog.open()
                QQC2.ToolTip.text: text
                QQC2.ToolTip.visible: hovered
                QQC2.ToolTip.delay: Kirigami.Units.toolTipDelay
            }
        }
        QQC2.TextArea {
            id: passwords
            Kirigami.FormData.label: qsTr("Passwords:")
            Layout.fillWidth: true
            // set the height directly: FormLayout goes by implicitHeight
            implicitHeight: Kirigami.Units.gridUnit * 5
            wrapMode: TextEdit.NoWrap
            placeholderText: qsTr("one per line")
        }
        QQC2.Label {
            id: extractInfo
            visible: text.length > 0
            Kirigami.FormData.label: qsTr("Extraction:")
            Layout.fillWidth: true
            wrapMode: Text.Wrap
        }
        QQC2.TextField {
            id: comment
            Kirigami.FormData.label: qsTr("Comment:")
            Layout.fillWidth: true
        }
    }

    FolderDialog {
        id: folderDialog
        currentFolder: hydra.pathToUrl(folderField.text)
        onAccepted: folderField.text = hydra.urlToPath(selectedFolder)
    }
}
