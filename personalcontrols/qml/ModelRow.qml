import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

RowLayout {
    id: row

    property var info: ({})
    property bool busy
    property bool canAct
    readonly property bool loaded: info.loaded === true

    signal loadRequested(string name)
    signal unloadRequested(string name)

    spacing: 8

    Dot {
        objectName: "modelDot"
        filled: row.loaded
        colour: "#f67400"
    }

    ColumnLayout {
        Layout.fillWidth: true
        spacing: 0

        Label {
            Layout.fillWidth: true
            text: row.info.name || ""
            textFormat: Text.PlainText
            elide: Text.ElideMiddle  // the tag is at the end
            font.pixelSize: 13

            FullText {}
        }
        Label {
            objectName: "modelDetail"
            Layout.fillWidth: true
            text: row.info.detail || ""
            textFormat: Text.PlainText
            elide: Text.ElideMiddle  // the time is at the end
            // Plain amber is hard to read at this size. ColorUtils would mix the hues too and give green.
            color: row.info.warn ? Qt.tint("#f67400", Qt.alpha(Kirigami.Theme.textColor, 0.3))
                                 : Kirigami.Theme.disabledTextColor
            font.pixelSize: 11

            FullText {}
        }
    }

    SmallButton {
        subject: row.info
        enabled: row.canAct
        text: row.busy ? (row.loaded ? "Unloading…" : "Loading…") : (row.loaded ? "Unload" : "Load")
        onClickedFor: model => {
            if (model.loaded)
                row.unloadRequested(model.name);
            else
                row.loadRequested(model.name);
        }
    }
}
