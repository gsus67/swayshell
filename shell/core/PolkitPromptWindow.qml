pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.core
import qs.ui

// Overlay window of the native polkit agent. While it is open it owns the
// keyboard exclusively and sits in the overlay layer: it never ends up under
// other windows and a click outside does not close nor blur it. Only the
// buttons and Esc finish the request.
Scope {
    id: overlay

    property var flow: null
    property string focusedOutput: ""
    readonly property bool open: flow !== null

    signal cancelled()

    // The agent runs in a process of its own and takes the look and language of the shell from here.
    ResolvedLook { live: true }

    readonly property var targetScreen: {
        const screens = Quickshell.screens;
        if (screens.length === 0)
            return null;
        return screens.find(item => item.name === overlay.focusedOutput) || screens[0];
    }

    Loader {
        id: windowLoader
        active: overlay.open

        sourceComponent: Component {
            PanelWindow {
                id: win

                screen: overlay.targetScreen
                visible: overlay.open
                // The window owns the Timer, so the call is dropped with it.
                property Timer focusLater: Timer {
                    interval: 0
                    onTriggered: prompt.focusInput()
                }
                onVisibleChanged: if (visible) focusLater.start()
                anchors { top: true; bottom: true; left: true; right: true }
                exclusionMode: ExclusionMode.Ignore
                WlrLayershell.layer: WlrLayer.Overlay
                WlrLayershell.keyboardFocus: visible ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None
                surfaceFormat.opaque: false
                color: Theme.clear

                FocusScope {
                    id: rootItem
                    anchors.fill: parent
                    focus: true
                    Component.onCompleted: forceActiveFocus()

                    // Belt and braces: while the request waits the field is
                    // disabled, so Esc is also caught here and never stuck.
                    Keys.onEscapePressed: event => {
                        prompt.cancel();
                        event.accepted = true;
                    }

                    Rectangle {
                        anchors.fill: parent
                        color: Qt.rgba(0, 0, 0, 0.35)

                        // Swallow the press and keep the prompt focused: the
                        // request must survive clicks outside its frame.
                        MouseArea {
                            anchors.fill: parent
                            onPressed: mouse => {
                                mouse.accepted = true;
                                rootItem.forceActiveFocus();
                                prompt.focusInput();
                            }
                        }
                    }

                    PolkitPrompt {
                        id: prompt

                        anchors.centerIn: parent
                        width: Theme.lockBoxWidth
                        focus: true
                        flow: overlay.flow
                        onCancelled: overlay.cancelled()
                    }
                }
            }
        }
    }
}
