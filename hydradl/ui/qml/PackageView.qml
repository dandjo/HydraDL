// Tree view packages → links with column header, multi-selection and context menu.
// Selection as in a file manager: click selects a row, Ctrl+click toggles, Shift+click selects a range,
// arrow keys move the selection (with Shift they extend it), Delete asks to remove the selected rows.
import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import Qt.labs.qmlmodels
import org.kde.kirigami as Kirigami

ColumnLayout {
    id: view

    required property var treeModel
    // key for storing the column widths (e.g. "queue", "collector")
    property string stateKey: ""
    // default column widths from column 1 on; column 0 (name) gets the rest
    property var fixedWidths: []
    readonly property int rowHeight: Math.round(Kirigami.Units.gridUnit * 1.7)
    // left/right padding – same for column header and cells so text lines up
    readonly property int cellPadding: Kirigami.Units.largeSpacing
    // room for "100 %" next to the progress bar
    readonly property int percentWidth: Math.ceil(percentMetrics.advanceWidth)
    // minimum width per column so the heading stays fully visible
    property var minWidths: []
    property string savedWidths: ""
    // start row of a Shift+click range
    property int anchorRow: -1
    // the list itself, e.g. to give it the focus back after a dialog
    readonly property Item listItem: tree

    signal menuRequested(var itemIds)
    signal removeRequested(var itemIds)
    signal itemActivated(string itemId, string kind)

    spacing: 0

    function selectedIds() {
        return view.treeModel.idsForIndexes(selection.selectedIndexes)
    }
    function selectRow(row) {
        selection.select(tree.index(row, 0), ItemSelectionModel.ClearAndSelect | ItemSelectionModel.Rows)
        selection.setCurrentIndex(tree.index(row, 0), ItemSelectionModel.NoUpdate)
        view.anchorRow = row
    }
    // A plain click in TableView only moves the current index and clears the selection;
    // called after that (Qt.callLater), so the click selects like in a file manager.
    // (TableView itself gives the list the focus on every click.)
    function clickRow(row, modifiers) {
        if (row < 0 || row >= tree.rows)
            return
        const index = tree.index(row, 0)
        if (modifiers & Qt.ShiftModifier) {
            const from = view.anchorRow >= 0 && view.anchorRow < tree.rows ? view.anchorRow : row
            if (!(modifiers & Qt.ControlModifier))
                selection.clearSelection()
            for (let r = Math.min(from, row); r <= Math.max(from, row); ++r)
                selection.select(tree.index(r, 0), ItemSelectionModel.Select | ItemSelectionModel.Rows)
            selection.setCurrentIndex(index, ItemSelectionModel.NoUpdate)
        } else if (modifiers & Qt.ControlModifier) {
            selection.select(index, ItemSelectionModel.Toggle | ItemSelectionModel.Rows)
            selection.setCurrentIndex(index, ItemSelectionModel.NoUpdate)
            view.anchorRow = row
        } else {
            selectRow(row)
        }
    }
    // after moving with the keyboard (without Shift) the selection follows the current row
    function selectCurrentRow() {
        if (tree.currentRow >= 0 && !selection.hasSelection)
            selectRow(tree.currentRow)
    }
    function isRowSelected(row) {
        return selection.isSelected(tree.index(row, 0))
    }
    function showMenuAt(row) {
        tree.forceActiveFocus()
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
    // remember widths dragged by the user (save with a delay)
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
        // other language: headings have different lengths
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

        // custom header: text aligned like the column content (the style always centers)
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

            // Delete belongs to the list, not to a shortcut of the window
            Keys.onShortcutOverride: event => event.accepted = event.key === Qt.Key_Delete
            Keys.onPressed: event => {
                if (event.key === Qt.Key_Delete) {
                    const ids = view.selectedIds()
                    if (ids.length)
                        view.removeRequested(ids)
                    event.accepted = true
                } else if (event.key === Qt.Key_A && (event.modifiers & Qt.ControlModifier)) {
                    view.selectAll()
                    event.accepted = true
                } else if ([Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown, Qt.Key_Home, Qt.Key_End]
                           .includes(event.key) && !(event.modifiers & Qt.ShiftModifier)) {
                    Qt.callLater(view.selectCurrentRow)  // TableView moves the current row first
                }
            }

            delegate: DelegateChooser {
                role: "columnKey"

                DelegateChoice {
                    roleValue: "name"
                    delegate: QQC2.TreeViewDelegate {
                        id: nameCell
                        // the style's TreeViewDelegate already declares `model` itself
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
                        TapHandler {
                            acceptedModifiers: Qt.KeyboardModifierMask
                            onTapped: Qt.callLater(view.clickRow, nameCell.row, point.modifiers)
                        }
                        onDoubleClicked: view.itemActivated(itemId, kind)
                    }
                }

                DelegateChoice {
                    roleValue: "progress"
                    delegate: Cell {
                        id: progressCell
                        required property real progress
                        // bar and percentage side by side: text on the bar is hard to read
                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: view.cellPadding
                            anchors.rightMargin: view.cellPadding
                            spacing: Kirigami.Units.largeSpacing
                            visible: progressCell.progress >= 0
                            QQC2.ProgressBar {
                                // the style subtracts padding at top/bottom: give the full row height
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

    // base cell: background with selection/zebra and right-click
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
        TapHandler {
            acceptedModifiers: Qt.KeyboardModifierMask
            onTapped: Qt.callLater(view.clickRow, cell.row, point.modifiers)
        }
    }
}
