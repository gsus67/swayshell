pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import Quickshell
import Quickshell.Wayland
import qs.ui

Scope {
    id: overlay

    property bool open: false
    property var screen: null
    property var firewall: defaultFirewall

    signal closed()

    function openOn(targetScreen: var): void {
        if (targetScreen)
            screen = targetScreen;
        open = true;
        if (firewall)
            firewall.refresh();
    }

    function close(): void {
        if (open) {
            open = false;
            closed();
        }
    }

    FirewallService {
        id: defaultFirewall
    }

    Loader {
        id: windowLoader
        active: overlay.open

        sourceComponent: Component {
            PanelWindow {
                id: win

                screen: overlay.screen
                // Oculta la superficie mientras la terminal pide la clave (sudo), sin
                // cerrar el estado: al terminar (onExited -> refresh) reaparece con datos nuevos.
                visible: overlay.open && !(overlay.firewall && overlay.firewall.terminalRunning)
                anchors { top: true; bottom: true; left: true; right: true }
                exclusionMode: ExclusionMode.Ignore
                WlrLayershell.layer: WlrLayer.Overlay
                WlrLayershell.keyboardFocus: visible && !(overlay.firewall && overlay.firewall.busy)
                    ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.None
                surfaceFormat.opaque: false
                color: Theme.clear

                FocusScope {
                    id: rootItem
                    anchors.fill: parent
                    focus: true
                    Component.onCompleted: forceActiveFocus()
                    Keys.onEscapePressed: event => {
                        if (firewallView.confirming)
                            firewallView.cancelConfirmation();
                        else
                            overlay.close();
                        event.accepted = true;
                    }

                    MouseArea {
                        anchors.fill: parent
                        onClicked: {
                            if (overlay.firewall && overlay.firewall.terminalRunning)
                                return;
                            overlay.close();
                        }
                    }

                    Rectangle {
                        id: frame
                        anchors.centerIn: parent
                        width: Math.min(parent.width - 4 * Theme.spacing, 760)
                        height: Math.min(parent.height - 4 * Theme.spacing,
                                         firewallView.implicitHeight + 2 * Theme.spacing)
                        color: Theme.panelBackground
                        radius: Theme.panelRadius
                        border.width: Theme.borderWidth
                        border.color: Theme.accent
                        clip: true

                        MouseArea {
                            anchors.fill: parent
                        }

                        StableFlickable {
                            id: scroller
                            anchors.fill: parent
                            anchors.margins: Theme.spacing
                            clip: true
                            contentWidth: width
                            contentHeight: firewallView.implicitHeight
                            boundsBehavior: Flickable.StopAtBounds

                            ScrollBar.vertical: ThemedScrollBar { id: scrollBar }

                            FirewallView {
                                id: firewallView
                                width: scroller.width - scrollBar.gutterWidth
                                firewall: overlay.firewall
                                // Ligado a la ventana (no al marco) para no crear un ciclo con implicitHeight.
                                // En pantallas bajas (720p) la lista de actividad no ocupa media ventana.
                                activityMaxHeight: Math.min(320, Math.max(120, rootItem.height * 0.4))
                                onConfirmingChanged: if (confirming) scroller.contentY = 0
                                onCloseRequested: overlay.close()
                            }
                        }
                    }
                }
            }
        }
    }
}
