import QtQuick
import Quickshell
import Quickshell.I3
import Quickshell.Io
import Quickshell.Wayland
import qs.core

ShellRoot {
    IpcHandler {
        target: "smoke"

        function ready(): bool {
            return externalProbe.status === Loader.Ready && workspaceLabels.count > 0
        }

        function open(): void {
            backdrop.visible = true;
        }

        function close(): void {
            backdrop.visible = false;
        }

        function isOpen(): bool {
            return popup.visible;
        }
    }

    PanelWindow {
        id: bar

        anchors {
            top: true
            left: true
            right: true
        }
        margins {
            top: 8
            left: 12
            right: 12
        }
        implicitHeight: 42
        color: "transparent"

        Rectangle {
            anchors.fill: parent
            radius: Theme.radius
            color: Theme.base

            Row {
                anchors.left: parent.left
                anchors.leftMargin: 12
                anchors.verticalCenter: parent.verticalCenter
                spacing: 8

                Repeater {
                    id: workspaceLabels
                    model: I3.workspaces

                    delegate: Text {
                        required property I3Workspace modelData

                        text: {
                            // Controles C0/C1, separadores de línea y controles bidireccionales.
                            const name = modelData.name.replace(/[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069]/g, "");
                            return Array.from(name).slice(0, 16).join("");
                        }
                        textFormat: Text.PlainText
                        color: modelData.focused ? Theme.accent : Theme.text
                        font.bold: modelData.focused
                        elide: Text.ElideRight
                        width: Math.min(implicitWidth, 110)
                    }
                }
            }

            Loader {
                id: externalProbe
                anchors.centerIn: parent
                source: "ExternalProbe.qml"
            }

            Rectangle {
                anchors.right: parent.right
                anchors.rightMargin: 8
                anchors.verticalCenter: parent.verticalCenter
                width: openLabel.implicitWidth + 24
                height: 30
                radius: Theme.radius
                color: Theme.surface

                Text {
                    id: openLabel
                    anchors.centerIn: parent
                    text: "Abrir prueba"
                    textFormat: Text.PlainText
                    color: Theme.text
                }

                TapHandler {
                    onTapped: backdrop.visible = true
                }
            }
        }
    }

    PanelWindow {
        id: backdrop

        screen: bar.screen
        anchors {
            top: true
            bottom: true
            left: true
            right: true
        }
        exclusionMode: ExclusionMode.Ignore
        WlrLayershell.layer: WlrLayer.Overlay
        WlrLayershell.keyboardFocus: visible ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None
        color: "transparent"
        visible: false

        MouseArea {
            anchors.fill: parent
            focus: true
            // Sway entrega el teclado a la superficie overlay.
            Keys.forwardTo: [entry]
            Keys.onEscapePressed: backdrop.visible = false
            onPressed: backdrop.visible = false
        }

        PopupWindow {
            id: popup

            anchor.window: backdrop
            anchor.rect.x: Math.max(0, backdrop.width - implicitWidth - 12)
            anchor.rect.y: 56
            implicitWidth: 270
            implicitHeight: 54
            visible: backdrop.visible
            color: "transparent"

            onVisibleChanged: {
                if (visible)
                    entry.forceActiveFocus();
                else if (backdrop.visible)
                    backdrop.visible = false;
            }

            Rectangle {
                anchors.fill: parent
                radius: Theme.radius
                color: Theme.base

                Rectangle {
                    anchors.fill: entry
                    anchors.margins: -4
                    radius: 6
                    color: Theme.surface
                }

                Text {
                    anchors.left: entry.left
                    anchors.verticalCenter: entry.verticalCenter
                    visible: entry.text.length === 0
                    text: "Escribe aquí"
                    textFormat: Text.PlainText
                    color: Theme.text
                    opacity: 0.7
                }

                TextInput {
                    id: entry
                    anchors.fill: parent
                    anchors.margins: 12
                    focus: true
                    cursorVisible: activeFocus
                    verticalAlignment: TextInput.AlignVCenter
                    selectByMouse: true
                    clip: true
                    maximumLength: 128
                    color: Theme.text
                    Keys.onEscapePressed: backdrop.visible = false
                }
            }
        }
    }
}
