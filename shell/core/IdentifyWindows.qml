pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.core

// Un número grande en cada pantalla durante unos segundos: el del cuadro de esa pantalla en el
// panel. No lee nada, no toma el teclado ni el ratón y no existe mientras no se pide.
Scope {
    id: identify

    // Los monitores tal como los numera el panel (la posición en la lista, desde 1).
    property var outputs: []
    property bool open: false

    signal finished()

    Timer {
        interval: 3000
        running: identify.open
        onTriggered: identify.finished()
    }

    Variants {
        model: identify.open ? Quickshell.screens : []

        PanelWindow {
            id: badge
            required property var modelData
            readonly property int number: identify.outputs.findIndex(output => output.name === modelData.name) + 1

            screen: modelData
            visible: number > 0
            implicitWidth: Math.round(Theme.fieldWidth * 1.2)
            implicitHeight: implicitWidth
            exclusionMode: ExclusionMode.Ignore
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
            mask: Region {}
            color: Theme.clear

            Rectangle {
                anchors.fill: parent
                color: Theme.panelBackground
                radius: Theme.panelRadius
                border.width: Theme.borderWidth
                border.color: Theme.accent

                Text {
                    anchors.fill: parent
                    text: String(badge.number)
                    textFormat: Text.PlainText
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    color: Theme.accent
                    font.family: Theme.fontFamily
                    font.pixelSize: Math.round(parent.height * 0.6)
                    font.bold: true
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }
            }
        }
    }
}
