import QtQuick

Rectangle {
    property bool filled
    property color colour

    implicitWidth: 9
    implicitHeight: 9
    radius: width / 2
    color: filled ? colour : "transparent"
    border.width: filled ? 0 : 1.5
    border.color: "#9aa0a5"
    border.pixelAligned: false  // it would make 2 px of 1.5
}
