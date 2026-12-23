import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

RowLayout {
    id: row

    property var container: ({})
    property bool busy
    property bool canAct
    readonly property bool running: container.running === true
    readonly property bool canStop: container.canStop === true

    signal actionRequested(string name, string action)

    spacing: 8

    component Amount: Label {
        Layout.preferredWidth: 56
        horizontalAlignment: Text.AlignRight
        font.pixelSize: 12
    }

    component IconButton: SmallButton {
        property string name

        Layout.preferredWidth: 26
        Layout.preferredHeight: 26
        Accessible.name: name
        ToolTip.text: name
        ToolTip.visible: hovered
        ToolTip.delay: Kirigami.Units.toolTipDelay
    }

    Item {
        implicitWidth: dot.implicitWidth
        implicitHeight: dot.implicitHeight

        Dot {
            id: dot
            objectName: "containerDot"
            visible: !row.busy
            filled: row.running
            colour: "#27ae60"
        }
        Spinner {
            objectName: "containerSpinner"
            anchors.centerIn: parent
            busy: row.busy
        }
    }

    Label {
        Layout.fillWidth: true
        text: row.container.name || ""
        textFormat: Text.PlainText
        elide: Text.ElideMiddle
        color: row.running ? Kirigami.Theme.textColor : Kirigami.Theme.disabledTextColor
        font.pixelSize: 13

        FullText {}
    }
    Amount {
        visible: row.running
        text: row.container.cpuText || ""
    }
    Amount {
        text: row.container.memText || ""
        color: row.running ? Kirigami.Theme.textColor : Kirigami.Theme.disabledTextColor
    }

    IconButton {
        visible: row.canStop
        subject: row.container
        enabled: row.canAct
        text: "■"
        name: "Stop"
        onClickedFor: container => row.actionRequested(container.name, "stop")
    }
    IconButton {
        visible: row.canStop
        subject: row.container
        enabled: row.canAct
        text: "↻"
        name: "Restart"
        onClickedFor: container => row.actionRequested(container.name, "restart")
    }
    IconButton {
        visible: !row.canStop
        subject: row.container
        enabled: row.canAct
        text: "▶"
        name: "Start"
        onClickedFor: container => row.actionRequested(container.name, "start")
    }
}
