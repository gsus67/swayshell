pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.ui

PanelWindow {
    id: popups
    required property var notifications

    // Only local files and theme icon names may reach an image loader.
    function iconSource(icon: string): string {
        if (!icon || icon.split("/").indexOf("..") !== -1)
            return "";
        if (icon.startsWith("/") && !icon.startsWith("//"))
            return "file://" + icon;
        if (icon.startsWith("file:///") && !icon.startsWith("file:////"))
            return icon;
        return /^[a-zA-Z0-9_.-]+$/.test(icon) ? Quickshell.iconPath(icon, true) : "";
    }

    visible: notifications.length > 0
    anchors { top: true; right: true }
    margins { top: Theme.spacing; right: Theme.spacing }
    implicitWidth: Theme.menuWidth + 2 * Theme.menuPadding
    implicitHeight: Math.min(stack.implicitHeight, screen ? screen.height - 2 * Theme.spacing : stack.implicitHeight)
    exclusionMode: ExclusionMode.Ignore
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
    surfaceFormat.opaque: false
    color: Theme.clear

    Flickable {
        anchors.fill: parent
        contentHeight: stack.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds

        Column {
            id: stack
            width: parent.width
            spacing: Theme.spacing

            Repeater {
                model: popups.notifications
                delegate: Rectangle {
                    id: card
                    required property var modelData
                    width: stack.width
                    implicitHeight: content.implicitHeight + 2 * Theme.menuPadding
                    radius: Theme.panelRadius
                    color: Theme.panelBackground
                    border.width: Theme.borderWidth
                    border.color: Theme.accent
                    Accessible.name: I18n.t("notifications.title")

                    MouseArea {
                        anchors.fill: parent
                        onClicked: card.modelData.dismiss()
                    }

                    Column {
                        id: content
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.menuPadding }
                        spacing: Theme.spacing

                        Row {
                            width: parent.width
                            spacing: Theme.spacing
                            IconImage {
                                id: appIcon
                                width: Theme.rowHeight
                                height: width
                                source: popups.iconSource(card.modelData.appIcon)
                                visible: status === Image.Ready
                                fillMode: Image.PreserveAspectFit
                            }
                            Text {
                                width: parent.width - (appIcon.visible ? appIcon.width + parent.spacing : 0)
                                text: card.modelData.summary || I18n.t("notifications.title")
                                textFormat: Text.PlainText
                                wrapMode: Text.Wrap
                                maximumLineCount: 3
                                elide: Text.ElideRight
                                color: Theme.text
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.bodyFontSize
                                font.bold: true
                            }
                        }
                        Text {
                            width: parent.width
                            text: card.modelData.body
                            textFormat: Text.PlainText
                            visible: text !== ""
                            wrapMode: Text.Wrap
                            maximumLineCount: 6
                            elide: Text.ElideRight
                            color: Theme.text
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.bodyFontSize
                        }
                        Flow {
                            width: parent.width
                            spacing: Theme.spacing
                            Repeater {
                                model: card.modelData.actions
                                delegate: IconButton {
                                    required property var modelData
                                    width: Math.min(implicitWidth, content.width)
                                    elideLabel: true
                                    label: modelData.text
                                    onClicked: {
                                        // Resident actions stay tracked until explicitly closed.
                                        const notification = card.modelData;
                                        const resident = notification.resident;
                                        modelData.invoke();
                                        if (resident)
                                            notification.dismiss();
                                    }
                                }
                            }
                            IconButton {
                                label: I18n.t("notifications.close")
                                onClicked: card.modelData.dismiss()
                            }
                        }
                    }
                }
            }
        }
    }
}
