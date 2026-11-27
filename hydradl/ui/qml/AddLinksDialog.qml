import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

Kirigami.Dialog {
    id: dialog

    property alias linksText: links.text

    title: qsTr("Add Links")
    preferredWidth: Kirigami.Units.gridUnit * 34
    padding: Kirigami.Units.largeSpacing * 2
    standardButtons: QQC2.Dialog.Ok | QQC2.Dialog.Cancel

    onOpened: links.forceActiveFocus()
    onAccepted: {
        hydra.addLinks(links.text, packageName.text)
        links.text = ""
        packageName.text = ""
        applicationWindow().showPage("collector")
    }

    ColumnLayout {
        spacing: Kirigami.Units.largeSpacing

        RowLayout {
            Layout.fillWidth: true
            spacing: Kirigami.Units.largeSpacing
            QQC2.Label {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                text: qsTr("Paste text containing links – every http(s) address in it is added.")
            }
            QQC2.Button {
                text: qsTr("Paste from Clipboard")
                icon.name: "edit-paste"
                onClicked: links.text = (links.text ? links.text + "\n" : "") + hydra.clipboardText()
            }
        }
        QQC2.ScrollView {
            Layout.fillWidth: true
            Layout.preferredHeight: Kirigami.Units.gridUnit * 12
            QQC2.TextArea {
                id: links
                wrapMode: TextEdit.WrapAnywhere
                placeholderText: "https://…"
            }
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: Kirigami.Units.largeSpacing
            QQC2.Label {
                text: qsTr("Package name:")
            }
            QQC2.TextField {
                id: packageName
                Layout.fillWidth: true
                placeholderText: qsTr("automatic, from the file names")
            }
        }
    }
}
