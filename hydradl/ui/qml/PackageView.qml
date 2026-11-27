// Baumansicht Pakete → Links mit Spaltenkopf, Mehrfachauswahl und Kontextmenü.
import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import Qt.labs.qmlmodels
import org.kde.kirigami as Kirigami

ColumnLayout {
    id: view

    required property var treeModel
    // Schlüssel zum Speichern der Spaltenbreiten (z. B. "queue", "collector")
    property string stateKey: ""
    // Standardbreiten der Spalten ab Spalte 1; Spalte 0 (Name) bekommt den Rest
    property var fixedWidths: []
    readonly property int rowHeight: Math.round(Kirigami.Units.gridUnit * 1.7)
    // Innenabstand links/rechts – gleich für Spaltenkopf und Zellen, damit Text bündig steht
    readonly property int cellPadding: Kirigami.Units.largeSpacing
    // Platz für „100 %“ neben dem Fortschrittsbalken
    readonly property int percentWidth: Math.ceil(percentMetrics.advanceWidth)
    // Mindestbreite je Spalte, damit die Überschrift ganz sichtbar bleibt
    property var minWidths: []
    property string savedWidths: ""

    signal menuRequested(var itemIds)
    signal itemActivated(string itemId, string kind)

    spacing: 0

    function selectedIds() {
        return view.treeModel.idsForIndexes(selection.selectedIndexes)
    }
    function selectRow(row) {
        selection.select(tree.index(row, 0), ItemSelectionModel.ClearAndSelect | ItemSelectionModel.Rows)
        selection.setCurrentIndex(tree.index(row, 0), ItemSelectionModel.NoUpdate)
    }
    function isRowSelected(row) {
        return selection.isSelected(tree.index(row, 0))
    }
    function showMenuAt(row) {
        if (!isRowSelected(row))
            selectRow(row)
        view.menuRequested(selectedIds())
    }
    function selectAll() {
        for (let r = 0; r < tree.rows; ++r)
            selection.select(tree.index(r, 0), ItemSelectionModel.Select | ItemSelectionModel.Rows)
    }
    function expandAll() { tree.expandRecursively() }
    function collapseAll() { tree.collapseRecursively() }

    function computeMinWidths() {
        const out = []
        const count = view.treeModel.columnCount()
        for (let c = 0; c < count; ++c) {
            headerMetrics.text = view.treeModel.headerData(c, Qt.Horizontal) ?? ""
            const textWidth = Math.ceil(headerMetrics.advanceWidth) + view.cellPadding * 2 + Kirigami.Units.smallSpacing
            out.push(c === 0 ? Math.max(textWidth, Kirigami.Units.gridUnit * 10) : textWidth)
        }
        view.minWidths = out
        tree.forceLayout()
    }
    function widthOf(column) {
        const min = view.minWidths[column] ?? Kirigami.Units.gridUnit * 4
        const explicit = tree.explicitColumnWidth(column)
        if (explicit > 0)
            return Math.max(explicit, min)
        if (column === 0) {
            let used = 0
            for (let c = 1; c < tree.columns; ++c)
                used += widthOf(c)
            return Math.max(min, tree.width - used)
        }
        return Math.max(view.fixedWidths[column - 1] ?? Kirigami.Units.gridUnit * 6, min)
    }
    // vom Nutzer gezogene Breiten merken (verzögert speichern)
    function noteExplicitWidths() {
        const widths = []
        for (let c = 0; c < tree.columns; ++c)
            widths.push(Math.round(tree.explicitColumnWidth(c)))
        const text = JSON.stringify(widths)
        if (text !== view.savedWidths) {
            view.savedWidths = text
            saveTimer.restart()
        }
    }
    function resetColumns() {
        tree.clearColumnWidths()
        view.savedWidths = ""
        if (view.stateKey)
            hydra.saveColumnWidths(view.stateKey, [])
        tree.forceLayout()
    }

    TextMetrics {
        id: headerMetrics
        font: Kirigami.Theme.defaultFont
    }
    TextMetrics {
        id: percentMetrics
        font: Kirigami.Theme.defaultFont
        text: "100 %"
    }
    Timer {
        id: saveTimer
        interval: 800
        onTriggered: if (view.stateKey) hydra.saveColumnWidths(view.stateKey, JSON.parse(view.savedWidths || "[]"))
    }
    Component.onCompleted: {
        computeMinWidths()
        if (view.stateKey) {
            const saved = hydra.columnWidths(view.stateKey)
            for (let c = 0; c < saved.length; ++c)
                if (saved[c] > 0)
                    tree.setColumnWidth(c, saved[c])
            view.savedWidths = JSON.stringify(saved)
        }
    }
    Connections {
        target: Kirigami.Theme
        function onDefaultFontChanged() { view.computeMinWidths() }
    }
    Connections {
        target: hydra
        // andere Sprache: Überschriften sind anders lang
        function onLanguageChanged() { view.computeMinWidths() }
    }

    QQC2.HorizontalHeaderView {
        id: header
        Layout.fillWidth: true
        syncView: tree
        clip: true
        resizableColumns: true
        QQC2.ToolTip.visible: headerHover.hovered
        QQC2.ToolTip.delay: Kirigami.Units.toolTipDelay * 3
        QQC2.ToolTip.text: qsTr("Drag the divider in the column header to change the column width")
        HoverHandler { id: headerHover }

        // eigener Kopf: Text bündig wie der Spalteninhalt (der Stil zentriert immer)
        delegate: Rectangle {
            id: headerCell
            required property var model
            required property int column

            Kirigami.Theme.colorSet: Kirigami.Theme.Window
            Kirigami.Theme.inherit: false
            color: Kirigami.Theme.backgroundColor
            implicitWidth: headerLabel.implicitWidth + view.cellPadding * 2
            implicitHeight: Math.max(Kirigami.Units.gridUnit * 1.5,
                                     headerLabel.implicitHeight + Kirigami.Units.smallSpacing * 2)

            QQC2.Label {
                id: headerLabel
                anchors.fill: parent
                anchors.leftMargin: view.cellPadding
                anchors.rightMargin: view.cellPadding
                verticalAlignment: Text.AlignVCenter
                horizontalAlignment: view.treeModel.isRightAligned(headerCell.column) ? Text.AlignRight : Text.AlignLeft
                elide: Text.ElideRight
                text: headerCell.model.display ?? ""
            }
            Kirigami.Separator {
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.bottom: parent.bottom
                anchors.topMargin: Kirigami.Units.smallSpacing
                anchors.bottomMargin: Kirigami.Units.smallSpacing
                visible: headerCell.column < header.columns - 1
            }
            Kirigami.Separator {
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.bottom: parent.bottom
            }
        }
    }

    QQC2.ScrollView {
        Layout.fillWidth: true
        Layout.fillHeight: true
        QQC2.ScrollBar.horizontal.policy: QQC2.ScrollBar.AsNeeded

        TreeView {
            id: tree
            objectName: "packageTree_" + view.stateKey
            model: view.treeModel
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            selectionBehavior: TableView.SelectRows
            selectionMode: TableView.ExtendedSelection
            keyNavigationEnabled: true
            pointerNavigationEnabled: true
            alternatingRows: true
            focus: true
            selectionModel: ItemSelectionModel {
                id: selection
            }

            columnWidthProvider: function (column) {
                if (column === 0)
                    Qt.callLater(view.noteExplicitWidths)
                return view.widthOf(column)
            }
            onWidthChanged: Qt.callLater(forceLayout)
            rowHeightProvider: () => view.rowHeight

            Keys.onPressed: event => {
                if (event.key === Qt.Key_Delete) {
                    view.menuRequested(view.selectedIds())
                    event.accepted = true
                } else if (event.key === Qt.Key_A && (event.modifiers & Qt.ControlModifier)) {
                    view.selectAll()
                    event.accepted = true
                }
            }

            delegate: DelegateChooser {
                role: "columnKey"

                DelegateChoice {
                    roleValue: "name"
                    delegate: QQC2.TreeViewDelegate {
                        id: nameCell
                        // `model` deklariert der TreeViewDelegate des Stils bereits selbst
                        readonly property string iconName: model.iconName ?? ""
                        readonly property string label: model.display ?? ""
                        readonly property string toolTip: model.toolTip ?? ""
                        readonly property string kind: model.kind ?? ""
                        readonly property string itemId: model.itemId ?? ""

                        implicitHeight: view.rowHeight
                        rightPadding: view.cellPadding
                        highlighted: selected
                        font.bold: kind === "package"
                        background: Rectangle {
                            color: nameCell.selected ? Kirigami.Theme.highlightColor
                                   : (nameCell.row % 2 ? Kirigami.Theme.alternateBackgroundColor
                                                       : Kirigami.Theme.backgroundColor)
                        }
                        contentItem: RowLayout {
                            spacing: Kirigami.Units.smallSpacing
                            Kirigami.Icon {
                                source: nameCell.iconName
                                Layout.preferredWidth: Kirigami.Units.iconSizes.small
                                Layout.preferredHeight: Kirigami.Units.iconSizes.small
                                selected: nameCell.selected
                            }
                            QQC2.Label {
                                Layout.fillWidth: true
                                text: nameCell.label
                                elide: Text.ElideMiddle
                                font.bold: nameCell.kind === "package"
                                color: nameCell.selected ? Kirigami.Theme.highlightedTextColor : Kirigami.Theme.textColor
                            }
                        }
                        QQC2.ToolTip.visible: hovered && toolTip.length > 0
                        QQC2.ToolTip.delay: Kirigami.Units.toolTipDelay
                        QQC2.ToolTip.text: toolTip
                        TapHandler {
                            acceptedButtons: Qt.RightButton
                            onTapped: view.showMenuAt(nameCell.row)
                        }
                        onDoubleClicked: view.itemActivated(itemId, kind)
                    }
                }

                DelegateChoice {
                    roleValue: "progress"
                    delegate: Cell {
                        id: progressCell
                        required property real progress
                        // Balken und Prozentzahl nebeneinander: Text auf dem Balken ist schlecht lesbar
                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: view.cellPadding
                            anchors.rightMargin: view.cellPadding
                            spacing: Kirigami.Units.largeSpacing
                            visible: progressCell.progress >= 0
                            QQC2.ProgressBar {
                                // der Stil zieht oben/unten Innenabstand ab: volle Zeilenhöhe geben
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                Layout.topMargin: Kirigami.Units.smallSpacing
                                Layout.bottomMargin: Kirigami.Units.smallSpacing
                                value: Math.max(0, progressCell.progress)
                            }
                            QQC2.Label {
                                Layout.preferredWidth: view.percentWidth
                                horizontalAlignment: Text.AlignRight
                                text: progressCell.display
                                color: progressCell.textColor
                                font.features: { "tnum": 1 }
                            }
                        }
                    }
                }

                DelegateChoice {
                    roleValue: "status"
                    delegate: Cell {
                        id: statusCell
                        required property string itemState
                        QQC2.Label {
                            anchors.fill: parent
                            anchors.leftMargin: view.cellPadding
                            anchors.rightMargin: view.cellPadding
                            verticalAlignment: Text.AlignVCenter
                            elide: Text.ElideRight
                            text: statusCell.display
                            color: statusCell.selected ? Kirigami.Theme.highlightedTextColor
                                   : ["failed", "offline", "password"].includes(statusCell.itemState)
                                     ? Kirigami.Theme.negativeTextColor
                                   : ["finished", "skipped", "online", "done"].includes(statusCell.itemState)
                                     ? Kirigami.Theme.positiveTextColor
                                   : statusCell.itemState === "waiting" ? Kirigami.Theme.neutralTextColor
                                   : Kirigami.Theme.textColor
                        }
                    }
                }

                DelegateChoice {
                    delegate: Cell {
                        id: textCell
                        required property string columnKey
                        readonly property bool numeric: ["size", "speed", "eta"].includes(columnKey)
                        QQC2.Label {
                            anchors.fill: parent
                            anchors.leftMargin: view.cellPadding
                            anchors.rightMargin: view.cellPadding
                            verticalAlignment: Text.AlignVCenter
                            horizontalAlignment: textCell.numeric ? Text.AlignRight : Text.AlignLeft
                            elide: Text.ElideRight
                            text: textCell.display
                            color: textCell.textColor
                            font.features: textCell.numeric ? { "tnum": 1 } : {}
                        }
                    }
                }
            }
        }
    }

    // Grundzelle: Hintergrund mit Auswahl/Zebra und Rechtsklick
    component Cell: Rectangle {
        id: cell
        required property string display
        required property string toolTip
        required property bool selected
        required property bool current
        required property int row
        readonly property color textColor: selected ? Kirigami.Theme.highlightedTextColor : Kirigami.Theme.textColor

        implicitHeight: view.rowHeight
        color: selected ? Kirigami.Theme.highlightColor
               : (row % 2 ? Kirigami.Theme.alternateBackgroundColor : Kirigami.Theme.backgroundColor)

        HoverHandler { id: hover }
        QQC2.ToolTip.visible: hover.hovered && toolTip.length > 0
        QQC2.ToolTip.delay: Kirigami.Units.toolTipDelay
        QQC2.ToolTip.text: toolTip
        TapHandler {
            acceptedButtons: Qt.RightButton
            onTapped: view.showMenuAt(cell.row)
        }
    }
}
