import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

Kirigami.ScrollablePage {
    id: page

    title: qsTr("Accounts")

    actions: [
        Kirigami.Action {
            text: qsTr("Add Account…")
            icon.name: "list-add-user"
            displayHint: Kirigami.DisplayHint.KeepVisible
            onTriggered: addDialog.open()
        },
        Kirigami.Action {
            text: qsTr("Check All")
            icon.name: "view-refresh"
            enabled: hydra.accounts.count > 0
            onTriggered: hydra.checkAccounts()
        }
    ]

    header: Kirigami.InlineMessage {
        visible: !hydra.keyringAvailable
        type: Kirigami.MessageType.Warning
        position: Kirigami.InlineMessage.Position.Header
        text: qsTr("No keyring such as KWallet or GNOME Keyring available – credentials are stored in ~/.config/hydradl and only protected by file permissions.")
    }

    ListView {
        id: list
        model: hydra.accounts

        Kirigami.PlaceholderMessage {
            anchors.centerIn: parent
            width: parent.width - Kirigami.Units.gridUnit * 4
            visible: list.count === 0
            icon.name: "im-user"
            text: qsTr("No accounts")
            explanation: qsTr("HydraDL only downloads with premium accounts, either directly at the hoster or through a multi-hoster. Supported: %1.")
                         .arg(hydra.hosterNames.join(", "))
            helpfulAction: Kirigami.Action {
                text: qsTr("Add Account…")
                icon.name: "list-add-user"
                onTriggered: addDialog.open()
            }
        }

        delegate: QQC2.ItemDelegate {
            id: row
            required property int index
            required property string accountId
            required property string title
            required property string label
            required property bool accountEnabled
            required property bool valid
            required property bool premium
            required property bool multiHoster
            required property string statusText
            required property string detailText
            required property bool canLogin

            width: ListView.view.width
            hoverEnabled: false
            down: false
            topPadding: Kirigami.Units.largeSpacing
            bottomPadding: Kirigami.Units.largeSpacing
            leftPadding: Kirigami.Units.largeSpacing
            rightPadding: Kirigami.Units.largeSpacing

            contentItem: RowLayout {
                spacing: Kirigami.Units.largeSpacing
                Kirigami.Icon {
                    source: !row.accountEnabled ? "dialog-cancel-symbolic" : !row.valid ? "dialog-error"
                            : row.premium ? "starred-symbolic" : "im-user-symbolic"
                    Layout.preferredWidth: Kirigami.Units.iconSizes.medium
                    Layout.preferredHeight: Kirigami.Units.iconSizes.medium
                    Layout.alignment: Qt.AlignVCenter
                    opacity: row.accountEnabled ? 1 : 0.6
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: Kirigami.Units.smallSpacing / 2
                    opacity: row.accountEnabled ? 1 : 0.6
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 0
                        QQC2.Label {
                            text: row.title
                            font.bold: true
                        }
                        QQC2.Label {
                            visible: row.label.length > 0
                            text: " – " + row.label
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                        }
                        Item { Layout.fillWidth: !row.label.length }
                    }
                    QQC2.Label {
                        text: row.statusText
                        color: !row.accountEnabled ? Kirigami.Theme.textColor
                               : !row.valid ? Kirigami.Theme.negativeTextColor
                               : row.premium ? Kirigami.Theme.positiveTextColor : Kirigami.Theme.textColor
                        Layout.fillWidth: true
                        elide: Text.ElideRight
                    }
                    QQC2.Label {
                        text: row.multiHoster ? [qsTr("Multi-hoster"), row.detailText].filter(s => s).join(" · ")
                                              : row.detailText
                        visible: text.length > 0
                        opacity: 0.7
                        font: Kirigami.Theme.smallFont
                        Layout.fillWidth: true
                        elide: Text.ElideRight
                    }
                }
                QQC2.Button {
                    visible: row.canLogin
                    text: qsTr("Sign In…")
                    icon.name: "dialog-password"
                    highlighted: !row.valid
                    Layout.alignment: Qt.AlignVCenter
                    onClicked: hydra.loginAccount(row.accountId)
                    QQC2.ToolTip.text: qsTr("Sign in in a browser window; HydraDL then takes over the session")
                    QQC2.ToolTip.visible: hovered
                    QQC2.ToolTip.delay: Kirigami.Units.toolTipDelay
                }
                QQC2.Switch {
                    checked: row.accountEnabled
                    Layout.alignment: Qt.AlignVCenter
                    onToggled: hydra.setAccountEnabled(row.accountId, checked)
                    QQC2.ToolTip.text: qsTr("Use this account")
                    QQC2.ToolTip.visible: hovered
                    QQC2.ToolTip.delay: Kirigami.Units.toolTipDelay
                }
                QQC2.ToolButton {
                    icon.name: "edit-delete"
                    display: QQC2.AbstractButton.IconOnly
                    text: qsTr("Remove Account")
                    Layout.alignment: Qt.AlignVCenter
                    onClicked: {
                        removePrompt.accountId = row.accountId
                        removePrompt.open()
                    }
                    QQC2.ToolTip.text: text
                    QQC2.ToolTip.visible: hovered
                    QQC2.ToolTip.delay: Kirigami.Units.toolTipDelay
                }
            }

            Kirigami.Separator {
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.bottom: parent.bottom
                visible: row.index < list.count - 1
            }
        }
    }

    Kirigami.PromptDialog {
        id: removePrompt
        property string accountId: ""
        title: qsTr("Remove Account")
        subtitle: qsTr("Remove the account and its stored credentials?")
        standardButtons: QQC2.Dialog.Ok | QQC2.Dialog.Cancel
        onAccepted: hydra.removeAccount(accountId)
    }

    Kirigami.Dialog {
        id: addDialog
        objectName: "addAccountDialog"
        title: qsTr("Add Account")
        padding: Kirigami.Units.largeSpacing * 2
        // der Dialog richtet sich nach dem Formular; alle Felder gleich breit
        readonly property int fieldWidth: Kirigami.Units.gridUnit * 18
        standardButtons: QQC2.Dialog.Ok | QQC2.Dialog.Cancel

        readonly property var type: hydra.accountTypes[hosterBox.currentIndex] ?? ({name: "", fields: []})
        // Feste Zahl von Eingabefeldern, die je nach Dienst ein- und ausgeblendet werden: Ein Repeater
        // mit wechselndem Modell löscht seine Felder, und FormLayout behält dann Verweise auf gelöschte
        // Elemente (Fehlermeldungen beim Dienst- oder Sprachwechsel).
        readonly property int maxFields: hydra.accountTypes.reduce((n, t) => Math.max(n, t.fields.length), 0)
        readonly property string typeName: type.name

        function clearFields() {
            for (let i = 0; i < fieldRepeater.count; ++i)
                fieldRepeater.itemAt(i).text = ""
        }

        onOpened: clearFields()
        onTypeNameChanged: clearFields()
        onAccepted: {
            const values = {}
            type.fields.forEach((field, i) => values[field.key] = fieldRepeater.itemAt(i).text)
            hydra.addAccount(type.name, values)
        }

        Kirigami.FormLayout {
            QQC2.ComboBox {
                id: hosterBox
                objectName: "accountServiceBox"
                Kirigami.FormData.label: qsTr("Service:")
                model: hydra.accountTypes.map(t => t.title)
                Layout.preferredWidth: addDialog.fieldWidth
            }
            QQC2.Label {
                Layout.preferredWidth: addDialog.fieldWidth
                Layout.bottomMargin: Kirigami.Units.smallSpacing
                wrapMode: Text.Wrap
                visible: text.length > 0
                opacity: 0.7
                font: Kirigami.Theme.smallFont
                text: addDialog.type.hint ?? ""
            }
            Repeater {
                id: fieldRepeater
                model: addDialog.maxFields
                delegate: QQC2.TextField {
                    required property int index
                    readonly property var field: addDialog.type.fields[index] ?? null
                    visible: field !== null
                    Kirigami.FormData.label: field ? qsTr("%1:").arg(field.label) : ""
                    Layout.preferredWidth: addDialog.fieldWidth
                    echoMode: field?.secret ? TextInput.Password : TextInput.Normal
                }
            }
        }
    }
}
