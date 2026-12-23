import QtQuick
import QtQuick.Controls

// Takes its place at all times, so the layout does not move when it starts.
BusyIndicator {
    property bool busy

    implicitWidth: 16
    implicitHeight: 16
    running: busy && Window.visibility !== Window.Hidden
}
