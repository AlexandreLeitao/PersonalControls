import QtQuick
import QtQuick.Controls
import org.kde.kirigami as Kirigami

// Goes inside a label: shows its full text while the label is cut and under the pointer.
Item {
    id: fullText

    readonly property Label label: parent as Label

    anchors.fill: parent

    HoverHandler {
        id: hover
    }
    // The attached ToolTip would take "&" and "<b>" in the text for markup.
    ToolTip {
        id: tooltip
        objectName: "fullText"
        x: 0
        width: fullText.width
        visible: fullText.label.truncated && hover.hovered
        contentItem: Label {
            text: fullText.label.text
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: tooltip.Kirigami.Theme.textColor  // its own would be the window's
            font: fullText.label.font
        }
    }
}
