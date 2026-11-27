import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import QtQuick.Dialogs
import org.kde.kirigami as Kirigami

Kirigami.ScrollablePage {
    id: page

    title: qsTr("Settings")
    property bool dirty: false
    // gleiche Breite für Auswahllisten bzw. Zahlenfelder, damit die Spalte ruhig wirkt
    readonly property int choiceWidth: Kirigami.Units.gridUnit * 13
    readonly property int numberWidth: Kirigami.Units.gridUnit * 7

    function load() {
        const s = hydra.settings
        language.currentIndex = Math.max(0, hydra.languages.findIndex(l => l.code === s.language))
        downloadDir.text = s.download_dir
        packageSubfolder.checked = s.package_subfolder
        parallel.value = s.max_parallel_downloads
        retries.value = s.max_retries
        speedLimit.value = s.speed_limit_kib
        fileExists.currentIndex = Math.max(0, fileExists.keys.indexOf(s.file_exists_action))
        autostartImport.checked = s.autostart_after_import
        dlcService.text = s.dlc_service_url
        dlcWatch.checked = s.dlc_watch
        dlcWatchDir.text = s.dlc_watch_dir
        resumeOnStart.checked = s.resume_on_start
        closeToTray.checked = s.close_to_tray
        autoExtract.checked = s.auto_extract
        extractSubfolder.checked = s.extract_subfolder
        overwrite.currentIndex = Math.max(0, overwrite.keys.indexOf(s.extract_overwrite))
        afterExtract.currentIndex = Math.max(0, afterExtract.keys.indexOf(s.after_extract))
        passwords.text = (s.passwords || []).join("\n")
        dirty = false
    }
    function save() {
        hydra.saveSettings({
            language: hydra.languages[language.currentIndex].code,
            download_dir: downloadDir.text,
            package_subfolder: packageSubfolder.checked,
            max_parallel_downloads: parallel.value,
            max_retries: retries.value,
            speed_limit_kib: speedLimit.value,
            file_exists_action: fileExists.keys[fileExists.currentIndex],
            autostart_after_import: autostartImport.checked,
            dlc_service_url: dlcService.text.trim(),
            dlc_watch: dlcWatch.checked,
            dlc_watch_dir: dlcWatchDir.text,
            resume_on_start: resumeOnStart.checked,
            close_to_tray: closeToTray.checked,
            auto_extract: autoExtract.checked,
            extract_subfolder: extractSubfolder.checked,
            extract_overwrite: overwrite.keys[overwrite.currentIndex],
            after_extract: afterExtract.keys[afterExtract.currentIndex],
            passwordsText: passwords.text
        })
        dirty = false
        applicationWindow().showPassiveNotification(qsTr("Settings saved"))
    }

    Component.onCompleted: load()
    onVisibleChanged: if (visible && !dirty) load()
    Connections {
        target: hydra
        // nach dem Sprachwechsel sind die Listen neu aufgebaut
        function onLanguageChanged() { if (!page.dirty) page.load() }
    }

    actions: [
        Kirigami.Action {
            text: qsTr("Save")
            icon.name: "document-save"
            enabled: page.dirty
            displayHint: Kirigami.DisplayHint.KeepVisible
            onTriggered: page.save()
        },
        Kirigami.Action {
            text: qsTr("Discard")
            icon.name: "edit-undo"
            enabled: page.dirty
            onTriggered: page.load()
        }
    ]

    Kirigami.FormLayout {
        Kirigami.Separator {
            Kirigami.FormData.isSection: true
            Kirigami.FormData.label: qsTr("General")
        }
        QQC2.ComboBox {
            id: language
            Kirigami.FormData.label: qsTr("Language:")
            Layout.preferredWidth: page.choiceWidth
            model: hydra.languages
            textRole: "name"
            onActivated: page.dirty = true
        }
        QQC2.CheckBox {
            id: resumeOnStart
            text: qsTr("Resume interrupted downloads when HydraDL starts")
            onToggled: page.dirty = true
        }
        QQC2.CheckBox {
            id: closeToTray
            enabled: hydra.trayAvailable
            text: qsTr("Keep running in the system tray when the window is closed")
            onToggled: page.dirty = true
        }
        QQC2.Label {
            visible: !hydra.trayAvailable
            Layout.fillWidth: true
            Layout.maximumWidth: Kirigami.Units.gridUnit * 30
            wrapMode: Text.WordWrap
            font: Kirigami.Theme.smallFont
            color: Kirigami.Theme.disabledTextColor
            text: qsTr("This desktop has no system tray, so closing the window quits HydraDL. On GNOME, the AppIndicator extension adds a system tray.")
        }

        Kirigami.Separator {
            Kirigami.FormData.isSection: true
            Kirigami.FormData.label: qsTr("Downloads")
        }
        RowLayout {
            Kirigami.FormData.label: qsTr("Download folder:")
            Layout.fillWidth: true
            spacing: Kirigami.Units.smallSpacing
            QQC2.TextField {
                id: downloadDir
                Layout.minimumWidth: Kirigami.Units.gridUnit * 18
                Layout.fillWidth: true
                onTextEdited: page.dirty = true
            }
            QQC2.Button {
                icon.name: "document-open-folder"
                display: QQC2.AbstractButton.IconOnly
                text: qsTr("Choose Folder")
                onClicked: folderDialog.openFor(downloadDir)
                QQC2.ToolTip.text: text
                QQC2.ToolTip.visible: hovered
                QQC2.ToolTip.delay: Kirigami.Units.toolTipDelay
            }
        }
        QQC2.CheckBox {
            id: packageSubfolder
            text: qsTr("Create a subfolder for each package")
            onToggled: page.dirty = true
        }
        QQC2.SpinBox {
            id: parallel
            Kirigami.FormData.label: qsTr("Simultaneous downloads:")
            Layout.preferredWidth: page.numberWidth
            from: 1; to: 20
            editable: true
            onValueModified: page.dirty = true
        }
        QQC2.SpinBox {
            id: retries
            Kirigami.FormData.label: qsTr("Retries on errors:")
            Layout.preferredWidth: page.numberWidth
            from: 0; to: 50
            editable: true
            onValueModified: page.dirty = true
        }
        RowLayout {
            Kirigami.FormData.label: qsTr("Speed limit:")
            spacing: Kirigami.Units.smallSpacing
            QQC2.SpinBox {
                id: speedLimit
                Layout.preferredWidth: page.numberWidth
                from: 0; to: 10000000
                stepSize: 512
                editable: true
                onValueModified: page.dirty = true
            }
            QQC2.Label { text: speedLimit.value === 0 ? qsTr("KiB/s (0 = unlimited)") : qsTr("KiB/s") }
        }
        QQC2.ComboBox {
            id: fileExists
            Kirigami.FormData.label: qsTr("If the file already exists:")
            Layout.preferredWidth: page.choiceWidth
            readonly property var keys: ["skip", "overwrite", "rename"]
            model: [qsTr("Skip"), qsTr("Overwrite"), qsTr("Rename")]
            onActivated: page.dirty = true
        }
        QQC2.CheckBox {
            id: autostartImport
            text: qsTr("Start imported containers right away (skip the link collector)")
            onToggled: page.dirty = true
        }
        QQC2.TextField {
            id: dlcService
            Kirigami.FormData.label: qsTr("DLC decryption service:")
            Layout.minimumWidth: Kirigami.Units.gridUnit * 18
            Layout.fillWidth: true
            placeholderText: "https://…"
            inputMethodHints: Qt.ImhUrlCharactersOnly | Qt.ImhNoAutoUppercase
            onTextEdited: page.dirty = true
        }
        QQC2.Label {
            Layout.fillWidth: true
            Layout.maximumWidth: Kirigami.Units.gridUnit * 30
            wrapMode: Text.WordWrap
            font: Kirigami.Theme.smallFont
            color: Kirigami.Theme.disabledTextColor
            text: qsTr("Address of the service that decrypts DLC containers. HydraDL does not include one; without it, DLC files cannot be imported.")
        }
        QQC2.CheckBox {
            id: dlcWatch
            text: qsTr("Import new DLC files from a folder automatically")
            onToggled: page.dirty = true
        }
        RowLayout {
            Kirigami.FormData.label: qsTr("Watched folder:")
            Layout.fillWidth: true
            enabled: dlcWatch.checked
            spacing: Kirigami.Units.smallSpacing
            QQC2.TextField {
                id: dlcWatchDir
                Layout.minimumWidth: Kirigami.Units.gridUnit * 18
                Layout.fillWidth: true
                onTextEdited: page.dirty = true
            }
            QQC2.Button {
                icon.name: "document-open-folder"
                display: QQC2.AbstractButton.IconOnly
                text: qsTr("Choose Folder")
                onClicked: folderDialog.openFor(dlcWatchDir)
                QQC2.ToolTip.text: text
                QQC2.ToolTip.visible: hovered
                QQC2.ToolTip.delay: Kirigami.Units.toolTipDelay
            }
        }
        QQC2.Label {
            Layout.fillWidth: true
            Layout.maximumWidth: Kirigami.Units.gridUnit * 30
            wrapMode: Text.WordWrap
            font: Kirigami.Theme.smallFont
            color: Kirigami.Theme.disabledTextColor
            text: qsTr("For example the browser's download folder: DLC files saved there while HydraDL is running are imported once. The files stay where they are.")
        }

        Kirigami.Separator {
            Kirigami.FormData.isSection: true
            Kirigami.FormData.label: qsTr("Extraction")
        }
        QQC2.CheckBox {
            id: autoExtract
            text: qsTr("Extract archives automatically after the download")
            onToggled: page.dirty = true
        }
        QQC2.CheckBox {
            id: extractSubfolder
            text: qsTr("Extract each archive into its own subfolder")
            onToggled: page.dirty = true
        }
        QQC2.ComboBox {
            id: overwrite
            Kirigami.FormData.label: qsTr("Existing files:")
            Layout.preferredWidth: page.choiceWidth
            readonly property var keys: ["overwrite", "skip", "rename"]
            model: [qsTr("Overwrite"), qsTr("Skip"), qsTr("Rename")]
            onActivated: page.dirty = true
        }
        QQC2.ComboBox {
            id: afterExtract
            Kirigami.FormData.label: qsTr("Archive parts afterwards:")
            Layout.preferredWidth: page.choiceWidth
            readonly property var keys: ["keep", "trash", "delete"]
            model: [qsTr("Keep"), qsTr("Move to trash"), qsTr("Delete permanently")]
            onActivated: page.dirty = true
        }
        QQC2.TextArea {
            id: passwords
            Kirigami.FormData.label: qsTr("Password list:")
            Layout.fillWidth: true
            Layout.minimumWidth: Kirigami.Units.gridUnit * 18
            // Höhe direkt setzen: FormLayout richtet sich nach implicitHeight
            implicitHeight: Kirigami.Units.gridUnit * 6
            wrapMode: TextEdit.NoWrap
            placeholderText: qsTr("One password per line – tried in addition to the package passwords")
            onTextChanged: if (activeFocus) page.dirty = true
        }

        Kirigami.Separator {
            Kirigami.FormData.isSection: true
            Kirigami.FormData.label: qsTr("About")
        }
        QQC2.Label {
            Kirigami.FormData.label: qsTr("Version:")
            text: `HydraDL ${hydra.version}`
        }
    }

    FolderDialog {
        id: folderDialog
        property QQC2.TextField target: downloadDir  // Feld, das den gewählten Ordner bekommt
        function openFor(field) {
            target = field
            currentFolder = hydra.pathToUrl(field.text)
            open()
        }
        onAccepted: {
            target.text = hydra.urlToPath(selectedFolder)
            page.dirty = true
        }
    }
}
