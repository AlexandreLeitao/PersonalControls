import QtQuick
import QtQuick.Controls
import org.kde.kirigami as Kirigami
import org.kde.layershell as LayerShell

Window {
    id: root

    property string corner
    property string screenName

    width: 400
    height: 300
    visible: false
    title: "PersonalControls"
    color: Kirigami.Theme.backgroundColor

    LayerShell.Window.scope: "personalcontrols"
    LayerShell.Window.layer: LayerShell.Window.LayerTop
    LayerShell.Window.keyboardInteractivity: LayerShell.Window.KeyboardInteractivityOnDemand
    LayerShell.Window.exclusionZone: 0
    LayerShell.Window.margins.left: 8
    LayerShell.Window.margins.top: 8
    LayerShell.Window.margins.right: 8
    LayerShell.Window.margins.bottom: 8
    LayerShell.Window.anchors: (corner.startsWith("top") ? LayerShell.Window.AnchorTop : LayerShell.Window.AnchorBottom)
        | (corner.endsWith("left") ? LayerShell.Window.AnchorLeft : LayerShell.Window.AnchorRight)

    Shortcut {
        sequence: "Esc"
        onActivated: root.visible = false
    }

    Label {
        anchors.centerIn: parent
        text: "PersonalControls"
    }
}
