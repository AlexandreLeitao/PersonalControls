import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.layershell as LayerShell

Window {
    id: root

    property string corner
    property string screenName

    signal opening  // the last moment to choose the screen

    // Every part of the view can be missing: it is {} before the first reading, and has no host in a light one.
    readonly property QtObject source: typeof backend === "undefined" ? null : backend
    readonly property var view: source ? source.view : ({})
    readonly property var host: view.host || ({})
    readonly property var projects: view.projects || []
    readonly property var ollama: view.ollama || ({})
    readonly property var models: ollama.models || []
    readonly property var gaming: view.gaming || ({})
    readonly property var errors: view.errors || ({})
    readonly property var busy: view.busy || []

    readonly property int border: 1
    // Wayland does not tell how much of the screen the panel leaves. While every monitor is gone the screen is 0 high,
    // and a layer-shell window without a height would end the app.
    readonly property int heightLimit: Math.max(200, Screen.height - 80)
    readonly property real contentHeight: content.implicitHeight + 2 * border

    // Every way to open the window comes through here.
    function open() {
        if (visible)
            return;
        opening();
        visible = true;
    }

    function isBusy(key) {
        return busy.indexOf(key) !== -1;
    }

    function isFree(key) {
        return !isBusy(key) && !isBusy("gaming");
    }

    width: 400
    height: Math.min(Math.ceil(contentHeight), heightLimit)
    visible: false
    title: "PersonalControls"
    color: "transparent"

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

    onVisibleChanged: {
        // Layouts wait for the next frame, and wrapped text for another, so the window would open with an old height.
        for (let pass = 0; visible && pass < 3; pass++)
            content.ensurePolished();
        source?.setWindowOpen(visible);
    }

    Shortcut {
        sequence: "Esc"
        onActivated: root.visible = false
    }

    component Section: ColumnLayout {
        Layout.fillWidth: true
        Layout.leftMargin: 14
        Layout.rightMargin: 14
        Layout.topMargin: 12
        Layout.bottomMargin: 12
        spacing: 0
    }

    component Line: Kirigami.Separator {
        Layout.fillWidth: true
    }

    component Header: Label {
        Layout.fillWidth: true
        textFormat: Text.PlainText
        elide: Text.ElideRight
        color: Kirigami.Theme.disabledTextColor
        font.pixelSize: 11
        font.letterSpacing: 0.66
        font.capitalization: Font.AllUppercase
    }

    component HeaderRow: RowLayout {
        Layout.fillWidth: true
        Layout.bottomMargin: 8
        spacing: 6
    }

    component Note: Label {
        Layout.fillWidth: true
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: Kirigami.Theme.disabledTextColor
        font.pixelSize: 11
    }

    component ErrorNote: Note {
        id: errorNote

        Layout.topMargin: 8
        visible: text !== ""
        maximumLineCount: 4
        elide: Text.ElideRight
        color: Kirigami.Theme.negativeTextColor

        HoverHandler {
            id: hover
        }
        // The attached ToolTip would take "&" and "<b>" in the error for markup.
        ToolTip {
            id: tooltip
            objectName: "fullError"
            x: 0
            width: errorNote.width
            visible: errorNote.truncated && hover.hovered
            contentItem: Label {
                text: errorNote.text
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: tooltip.Kirigami.Theme.textColor  // its own would be the window's
                font: errorNote.font
            }
        }
    }

    component BigButton: AbstractButton {
        id: bigButton

        property color colour
        property color textColour

        implicitHeight: 35
        opacity: enabled ? 1 : 0.5
        contentItem: Label {
            text: bigButton.text
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            color: bigButton.textColour
            font.pixelSize: 13
            font.weight: Font.Bold
        }
        background: Rectangle {
            radius: Kirigami.Units.cornerRadius
            color: bigButton.down ? Qt.darker(bigButton.colour, 1.15)
                                  : bigButton.hovered ? Qt.lighter(bigButton.colour, 1.1) : bigButton.colour
            border.width: bigButton.visualFocus ? 2 : 0
            border.color: Kirigami.Theme.textColor
        }
    }

    Rectangle {
        anchors.fill: parent
        radius: 10
        color: Kirigami.Theme.backgroundColor
        border.width: root.border
        border.color: Kirigami.ColorUtils.linearInterpolation(Kirigami.Theme.backgroundColor, Kirigami.Theme.textColor,
                                                              Kirigami.Theme.frameContrast)
    }

    ScrollView {
        id: scroll
        objectName: "contentScroll"

        x: root.border
        y: root.border
        width: root.width - 2 * root.border
        height: root.height - 2 * root.border
        contentWidth: availableWidth
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        // A window that is still growing would otherwise show the bar for a moment and push its content aside.
        ScrollBar.vertical.policy: root.contentHeight > root.heightLimit ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff

        ColumnLayout {
            id: content

            width: scroll.availableWidth
            spacing: 0

            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 39
                topLeftRadius: 9
                topRightRadius: 9
                color: Kirigami.Theme.backgroundColor
                Kirigami.Theme.colorSet: Kirigami.Theme.Header
                Kirigami.Theme.inherit: false

                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 14
                    anchors.rightMargin: 14

                    Label {
                        Layout.fillWidth: true
                        text: "PersonalControls"
                        font.pixelSize: 13
                        font.weight: Font.Bold
                    }
                    Label {
                        id: pill
                        objectName: "pill"

                        readonly property color colour: ({amber: "#f67400", green: "#27ae60"})[root.view.trayState] ?? "#9aa0a5"

                        visible: text !== ""
                        text: root.view.pill || ""
                        leftPadding: 9
                        rightPadding: 9
                        topPadding: 2
                        bottomPadding: 2
                        color: Qt.tint(colour, Qt.alpha(Kirigami.Theme.textColor, 0.3))
                        font.pixelSize: 11
                        font.weight: Font.Medium
                        background: Rectangle {
                            radius: height / 2
                            color: Qt.alpha(pill.colour, 0.18)
                        }
                    }
                }
            }
            Line {}

            Section {
                Header {
                    Layout.bottomMargin: 8
                    text: "This PC"
                }
                GridLayout {
                    columns: 2
                    columnSpacing: 16
                    rowSpacing: 10
                    uniformCellWidths: true

                    Meter {
                        objectName: "cpuMeter"
                        label: "CPU"
                        value: root.host.cpu || 0
                        valueText: root.host.cpuText || ""
                    }
                    Meter {
                        objectName: "ramMeter"
                        label: "RAM"
                        value: root.host.ram || 0
                        valueText: root.host.ramText || ""
                    }
                    Meter {
                        objectName: "gpuMeter"
                        label: "GPU"
                        value: root.host.gpu || 0
                        valueText: root.host.gpuText || ""
                    }
                    Meter {
                        objectName: "vramMeter"
                        label: "Video memory"
                        value: root.host.vram || 0
                        valueText: root.host.vramText || ""
                        colour: root.host.vramHot ? "#f67400" : "#3daee9"
                    }
                }
            }
            Line {}

            Section {
                visible: banner.text !== ""

                Label {
                    id: banner
                    objectName: "banner"
                    Layout.fillWidth: true
                    visible: text !== ""
                    text: root.gaming.banner || ""
                    wrapMode: Text.Wrap
                    leftPadding: 10
                    rightPadding: 10
                    topPadding: 8
                    bottomPadding: 8
                    font.pixelSize: 12
                    background: Rectangle {
                        radius: 6
                        color: Qt.alpha("#3daee9", 0.12)
                        border.color: Qt.alpha("#3daee9", 0.35)
                    }
                }
            }
            Line {
                visible: banner.text !== ""
            }

            Section {
                Header {
                    Layout.bottomMargin: 8
                    visible: root.projects.length === 0
                    text: "Docker"
                }
                RowLayout {
                    visible: root.view.dockerActive === false
                    spacing: 6

                    Label {
                        Layout.fillWidth: true
                        text: "The Docker engine is not running."
                        elide: Text.ElideRight
                        font.pixelSize: 13
                    }
                    Spinner {
                        objectName: "dockerSpinner"
                        busy: root.isBusy("docker")
                    }
                    SmallButton {
                        objectName: "startDockerButton"
                        enabled: root.isFree("docker")
                        text: "Start Docker"
                        onClicked: root.source?.startDocker()
                    }
                }
                Repeater {
                    // The array itself as the model would rebuild every row on each refresh.
                    model: root.projects.length

                    ColumnLayout {
                        id: block

                        required property int index
                        readonly property var project: root.projects[index] || ({})
                        readonly property var containers: project.containers || []
                        readonly property bool controllable: project.controllable === true
                        readonly property bool running: project.anyRunning === true

                        Layout.topMargin: index > 0 ? 12 : 0
                        spacing: 0

                        HeaderRow {
                            Header {
                                text: `Docker · ${block.project.label || ""}`
                            }
                            Spinner {
                                objectName: "projectSpinner"
                                busy: root.isBusy(block.project.busyKey)
                            }
                            SmallButton {
                                visible: block.controllable && block.running
                                subject: block.project
                                enabled: root.isFree(block.project.busyKey)
                                text: "Stop all"
                                onClickedFor: project => root.source?.projectAction(project.name, "stop")
                            }
                            SmallButton {
                                visible: block.controllable && block.running
                                subject: block.project
                                enabled: root.isFree(block.project.busyKey)
                                text: "Restart"
                                onClickedFor: project => root.source?.projectAction(project.name, "restart")
                            }
                            SmallButton {
                                visible: block.controllable && !block.running
                                subject: block.project
                                enabled: root.isFree(block.project.busyKey)
                                text: "Start all"
                                onClickedFor: project => root.source?.projectAction(project.name, "start")
                            }
                        }
                        Repeater {
                            model: block.containers.length

                            ContainerRow {
                                required property int index

                                objectName: "containerRow"
                                Layout.preferredHeight: 34
                                container: block.containers[index] || ({})
                                busy: root.isBusy(container.busyKey)
                                canAct: root.isFree(container.busyKey)
                                onActionRequested: (name, action) => root.source?.containerAction(name, action)
                            }
                        }
                    }
                }
                ErrorNote {
                    objectName: "dockerError"
                    text: root.errors.docker || ""
                }
            }
            Line {}

            Section {
                HeaderRow {
                    Header {
                        text: root.ollama.header || "Ollama"
                    }
                    Spinner {
                        objectName: "ollamaSpinner"
                        busy: root.isBusy("ollama")
                    }
                    SmallButton {
                        enabled: root.ollama.anyLoaded === true && root.isFree("ollama")
                        text: "Unload all"
                        onClicked: root.source?.unloadAll()
                    }
                }
                RowLayout {
                    visible: root.ollama.reachable === false
                    spacing: 8

                    Dot {}
                    Label {
                        objectName: "ollamaStatus"
                        text: "Not running"
                        color: Kirigami.Theme.disabledTextColor
                        font.pixelSize: 13
                    }
                }
                Item {
                    Layout.fillWidth: true
                    implicitHeight: modelList.height
                    // Without the second condition an empty list would keep its old height in the layout.
                    visible: root.ollama.reachable === true && root.models.length > 0

                    ListView {
                        id: modelList
                        objectName: "modelList"

                        width: parent.width + 14  // the scroll bar goes in the margin
                        height: Math.min(count, 4) * 44
                        model: root.models.length  // as for the projects
                        clip: true
                        boundsBehavior: Flickable.StopAtBounds
                        ScrollBar.vertical: ScrollBar {
                            width: 12
                        }
                        delegate: ModelRow {
                            required property int index

                            width: modelList.width - 14
                            height: 44
                            info: root.models[index] || ({})
                            busy: root.isBusy(info.busyKey)
                            canAct: root.isFree(info.busyKey)
                            onLoadRequested: name => root.source?.loadModel(name)
                            onUnloadRequested: name => root.source?.unloadModel(name)
                        }
                    }
                }
                Note {
                    objectName: "moreLabel"
                    Layout.topMargin: 6
                    visible: text !== ""
                    text: root.ollama.moreText || ""
                    horizontalAlignment: Text.AlignHCenter
                }
                ErrorNote {
                    objectName: "ollamaError"
                    text: root.errors.ollama || ""
                }
            }
            Line {}

            Section {
                RowLayout {
                    spacing: 8

                    Item {
                        Layout.fillWidth: true
                        implicitHeight: gamingButton.implicitHeight

                        BigButton {
                            id: gamingButton
                            objectName: "gamingButton"
                            anchors.fill: parent
                            visible: !root.gaming.active
                            enabled: root.gaming.canEnter === true && root.isFree("gaming")
                            text: "Gaming mode"
                            colour: "#3daee9"
                            textColour: "#0b1a22"
                            onClicked: root.source?.enterGaming()
                        }
                        BigButton {
                            objectName: "backToWorkButton"
                            anchors.fill: parent
                            visible: root.gaming.active === true
                            enabled: root.isFree("gaming")
                            text: "Back to work"
                            colour: "#27ae60"
                            textColour: "#07180d"
                            onClicked: root.source?.leaveGaming()
                        }
                        Spinner {
                            objectName: "footerSpinner"
                            anchors.left: parent.left
                            anchors.leftMargin: 12
                            anchors.verticalCenter: parent.verticalCenter
                            busy: root.isBusy("gaming")
                        }
                    }
                    SmallButton {
                        Layout.preferredHeight: gamingButton.implicitHeight
                        visible: !root.gaming.active
                        enabled: root.isFree("gaming")
                        text: "Open WebUI"
                        onClicked: root.source?.openWebUi()
                    }
                }
                Note {
                    objectName: "footerNote"
                    Layout.topMargin: 8
                    text: root.gaming.active ? root.gaming.restoreNote || ""
                                             : "Gaming mode unloads every model and stops every container."
                }
                ErrorNote {
                    objectName: "gamingError"
                    text: root.errors.gaming || ""
                }
            }
        }
    }
}
