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
        return /^[a-zA-Z0-9_.-]+$/.test(icon) ? PackagedIcons.resolve([icon]) : "";
    }

    // Eleven shows them in the bottom right corner, above the clock, casting the panels' shadow.
    readonly property bool lowered: Theme.eleven
    // Room around the cards for that shadow; the outer margin shrinks by the same amount.
    readonly property int bleed: lowered ? Theme.panelGap - 2 : 0
    readonly property int gutter: lowered ? Theme.panelGap - bleed : Theme.spacing

    visible: notifications.length > 0
    // Anchored to both ends, the surface spans the usable height, so a tall stack never leaves it.
    anchors { top: true; bottom: popups.lowered; right: true }
    margins { top: popups.gutter; right: popups.gutter; bottom: popups.lowered ? popups.gutter : 0 }
    implicitWidth: Theme.menuWidth + 2 * Theme.menuPadding + 2 * bleed
    implicitHeight: Math.min(stack.implicitHeight, screen ? screen.height - 2 * Theme.spacing : stack.implicitHeight)
    // Normal keeps the surface clear of the space the bar reserves.
    exclusionMode: lowered ? ExclusionMode.Normal : ExclusionMode.Ignore
    // The empty part of the tall surface must let clicks through.
    mask: lowered ? inputRegion : null
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
    surfaceFormat.opaque: false
    color: Theme.clear

    Region {
        id: inputRegion
        item: viewport
    }

    Flickable {
        id: viewport
        anchors { left: parent.left; right: parent.right }
        height: popups.lowered ? Math.min(contentHeight, parent.height) : parent.height
        y: popups.lowered ? parent.height - height : 0
        contentHeight: stack.implicitHeight + 2 * popups.bleed
        clip: true
        boundsBehavior: Flickable.StopAtBounds

        Column {
            id: stack
            x: popups.bleed
            y: popups.bleed
            width: viewport.width - 2 * popups.bleed
            spacing: Theme.spacing

            Repeater {
                model: popups.notifications
                delegate: Rectangle {
                    id: card
                    objectName: "notificationCard"
                    required property var modelData
                    width: stack.width
                    implicitHeight: content.implicitHeight + 2 * Theme.menuPadding
                    radius: Theme.panelRadius
                    color: Theme.panelBackground
                    border.width: Theme.borderWidth
                    border.color: Theme.accent
                    Accessible.name: I18n.t("notifications.title")

                    PanelShadow { cast: popups.lowered }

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
