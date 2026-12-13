pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import Quickshell
import Quickshell.Wayland
import qs.core as Core
import qs.ui

Scope {
    id: overlay

    property bool open: false
    property var screen: null
    required property var speedTest
    property string title: ""
    property string ifname: ""

    signal closed()

    function close() {
        if (speedTest && speedTest.running)
            speedTest.cancel();
        if (open) {
            open = false;
            closed();
        }
    }

    Loader {
        id: windowLoader
        active: overlay.open

        sourceComponent: Component {
            PanelWindow {
                id: win

                screen: overlay.screen
                visible: overlay.open
                anchors { top: true; bottom: true; left: true; right: true }
                exclusionMode: ExclusionMode.Ignore
                WlrLayershell.layer: WlrLayer.Overlay
                WlrLayershell.keyboardFocus: visible ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None
                surfaceFormat.opaque: false
                color: Core.Theme.clear

                FocusScope {
                    id: rootItem
                    anchors.fill: parent
                    focus: true
                    Component.onCompleted: forceActiveFocus()
                    Keys.onEscapePressed: event => {
                        overlay.close();
                        event.accepted = true;
                    }

                    MouseArea {
                        anchors.fill: parent
                        onClicked: overlay.close()
                    }

                    Rectangle {
                        id: frame
                        anchors.centerIn: parent
                        width: Math.min(parent.width - 4 * Core.Theme.spacing, 920)
                        height: Math.min(parent.height - 4 * Core.Theme.spacing,
                                         speedView.implicitHeight + 2 * Core.Theme.spacing)
                        color: Core.Theme.panelBackground
                        radius: Core.Theme.panelRadius
                        border.width: Core.Theme.borderWidth
                        border.color: Core.Theme.accent
                        clip: true

                        MouseArea {
                            anchors.fill: parent
                        }

                        Flickable {
                            id: scroller
                            anchors.fill: parent
                            anchors.margins: Core.Theme.spacing
                            clip: true
                            contentWidth: width
                            contentHeight: speedView.implicitHeight
                            boundsBehavior: Flickable.StopAtBounds

                            ScrollBar.vertical: ThemedScrollBar { id: scrollBar }

                            Core.SpeedTestView {
                                id: speedView
                                width: scroller.width - scrollBar.gutterWidth
                                speedTest: overlay.speedTest
                                title: overlay.title
                                ifname: overlay.ifname
                                onCloseRequested: overlay.close()
                            }
                        }
                    }
                }
            }
        }
    }
}
