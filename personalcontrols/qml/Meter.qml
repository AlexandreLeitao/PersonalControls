import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

ColumnLayout {
    id: meter

    property string label
    property string valueText
    property real value  // from 0 to 1
    property color colour: "#3daee9"

    spacing: 4

    RowLayout {
        spacing: 8

        Label {
            Layout.fillWidth: true
            text: meter.label
            color: Kirigami.Theme.disabledTextColor
            font.pixelSize: 12
        }
        Label {
            text: meter.valueText
            font.pixelSize: 12
        }
    }

    Rectangle {
        Layout.fillWidth: true
        implicitHeight: 6
        radius: 3
        color: Kirigami.ColorUtils.linearInterpolation(Kirigami.Theme.backgroundColor, Kirigami.Theme.textColor, 0.13)

        Rectangle {
            width: parent.width * Math.min(meter.value, 1)
            height: parent.height
            radius: 3
            color: meter.colour
        }
    }
}
