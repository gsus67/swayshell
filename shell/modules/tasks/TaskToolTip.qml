pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui
import "../../core/TaskbarModel.js" as TaskbarModel

// Hover notice of a taskbar or dock icon: a card for each of a few windows, or the application's name.
// Anchored as a Wayland popup window so the compositor centres it over the icon in real screen coordinates.
AnchoredPopup {
    id: tooltip
    property int delay: 500
    property var entry: null
    property var taskbar: null
    property string iconSource: ""
    readonly property var allWindows: entry?.windows?.length ? entry.windows
        : entry?.window ? [entry.window] : []
    // Ids with a preview, as text: a tree read that changes none does not rebuild the thumbnails.
    readonly property string previewed: allWindows
        .filter(window => taskbar?.previews?.[window.id] || taskbar?.frames?.[window.id])
        .map(window => window.id).join(" ")
    // With more than five windows, those with a preview go first, so they are not left out.
    readonly property var ordered: {
        if (allWindows.length <= 5) return allWindows;
        const ids = previewed.split(" ");
        const shown = window => ids.includes(String(window.id));
        return allWindows.filter(shown).concat(allWindows.filter(window => !shown(window)));
    }
    // The same windows the notice names.
    readonly property var windows: ordered.slice(0, 5)
    // Their ids, as text: a tree read or a new title gives new objects for the same windows.
    readonly property string windowIds: windows.map(window => String(window.id)).join(" ")
    // One row for each id. Kept in step by hand: a thumbnail built while the notice is shown takes no
    // picture until it is shown again, so those of the windows that stay are never rebuilt.
    readonly property ListModel thumbnails: ListModel {}
    onWindowIdsChanged: syncThumbnails()
    Component.onCompleted: syncThumbnails()
    function syncThumbnails(): void {
        TaskbarModel.syncRows(thumbnails, windowIds ? windowIds.split(" ") : []);
    }
    readonly property int columns: Math.max(1, Math.min(windows.length, 3))
    // The screen of the icon: the cards shrink rather than leave it.
    readonly property real screenWidth: target?.Screen.width ?? 0
    readonly property real screenHeight: target?.Screen.height ?? 0
    readonly property int cardGap: Theme.scaled(8)
    readonly property int cardPadding: Math.max(Theme.scaled(8), Theme.borderWidth + 2)
    readonly property int widestPicture: screenWidth > 0
        ? Math.floor((screenWidth * 0.85 - (columns - 1) * cardGap) / columns) - 2 * cardPadding : 4096
    // Held with the size of the notice: fewer windows would make taller pictures, and it would grow.
    readonly property int pictureHeight: holding ? heldPictureHeight : Math.min(
        Theme.scaled(windows.length === 1 ? 180 : windows.length === 2 ? 144 : 120),
        Math.round(widestPicture / 1.6), screenHeight > 0 ? Math.round(screenHeight * 0.2) : 4096)
    readonly property int maximumTextWidth: 320
    readonly property alias naturalTextWidth: probe.implicitWidth
    readonly property int topPadding: windows.length > 0 ? cardPadding : Math.max(2, Math.round(Theme.spacing / 2))
    readonly property int bottomPadding: topPadding
    readonly property int leftPadding: windows.length > 0 ? cardPadding : Theme.spacing
    readonly property int rightPadding: leftPadding
    readonly property real contentWidth: windows.length > 0 ? Math.max(cards.full.width, holding ? heldWidth : 0)
        : Math.min(naturalTextWidth, maximumTextWidth)
    // From the cards and lines themselves: the column and the grid may not be laid out yet.
    readonly property real fullHeight: {
        let height = 0;
        for (let i = 0; i < contentColumn.children.length; ++i) {
            const child = contentColumn.children[i];
            height += child === cards ? cards.full.height : child.implicitHeight;
        }
        return height;
    }
    readonly property real contentHeight: Math.max(fullHeight, holding ? heldHeight : 0)

    readonly property var notice: TaskbarModel.details(Object.assign({}, entry, {windows: ordered}),
        text => Theme.plainText(text, 512), 5)
    // The cards name their windows: below them, only how many are left out.
    readonly property var lines: windows.length === 0 ? notice.lines
        : notice.hidden > 0 ? [I18n.t("taskbar.more_windows", {count: notice.hidden})] : []
    readonly property string description: lines.join("\n")

    // The pointer is over the icon.
    property bool pointed: false
    // The menu is open, or the icon was pressed.
    property bool suppressed: false
    onSuppressedChanged: if (suppressed && !pointed) release()
    // The notice stays while the pointer goes from the icon to it, to pick a window.
    property bool held: false
    // How long that way may take.
    property int lingerTime: 300
    readonly property Timer linger: Timer {
        interval: tooltip.lingerTime
        onTriggered: tooltip.held = false
    }
    readonly property Timer showDelay: Timer {
        interval: Math.max(1, tooltip.delay)
        onTriggered: {
            if (tooltip.pointed && !tooltip.suppressed && !tooltip.chosen) {
                tooltip.layOut();
                tooltip.held = true;
            }
        }
    }
    // A window was picked: the notice stays closed until the pointer leaves or returns to the icon.
    property bool chosen: false
    // The pointer is over the notice. Apart from the handler so tests can drive it: offscreen, hover is unreliable.
    property bool overNotice: over.hovered
    onOverNoticeChanged: track()
    onPointedChanged: {
        chosen = false;
        if (pointed && typeof taskbar?.refreshTree === "function") taskbar.refreshTree();
        track();
    }
    function track(): void {
        // Closing changes the hover: it must not hold the notice again.
        if (chosen) return;
        if (pointed || (visible && overNotice)) {
            linger.stop();
            if (visible || delay <= 0) {
                showDelay.stop();
                layOut();
                held = true;
            } else if (!showDelay.running) {
                showDelay.restart();
            }
        } else if (visible) {
            showDelay.stop();
            linger.restart();
        } else {
            // Left before the notice was shown: it must not appear afterwards.
            showDelay.stop();
            held = false;
        }
    }
    // Positioners lay out only on screen: the cards are placed before the notice is shown.
    function layOut(): void {
        cards.forceLayout();
        contentColumn.forceLayout();
    }
    function release(): void {
        showDelay.stop();
        linger.stop();
        held = false;
    }
    function pick(windowId: string): void {
        const targetWindow = windows.find(candidate => String(candidate.id) === windowId);
        if (targetWindow) taskbar?.dispatch(targetWindow.id, "focus");
        chosen = true;
        release();
    }
    // A window was closed from the notice: Sway moves the others, and their cards keep their picture.
    property bool holding: false
    // While it is on screen no picture is taken for later: it would be in it.
    property bool counted: false
    function countNotice(shown: bool): void {
        if (shown === counted || typeof taskbar?.notices !== "number") return;
        counted = shown;
        taskbar.notices += shown ? 1 : -1;
    }
    Component.onDestruction: countNotice(false)
    // Meanwhile the notice does not shrink: placed again, it could slip from under the pointer.
    property real heldWidth: 0
    property real heldHeight: 0
    property int heldPictureHeight: 0
    // With no card left the notice goes too: the icon may then stand for another application.
    function closeWindow(windowId: string): void {
        const targetWindow = windows.find(candidate => String(candidate.id) === windowId);
        if (!targetWindow) return;
        const last = windows.length === 1;
        heldWidth = contentWidth;
        heldHeight = contentHeight;
        heldPictureHeight = pictureHeight;
        holding = true;
        taskbar?.dispatch(targetWindow.id, "kill");
        if (!last) return;
        chosen = true;
        release();
    }

    readonly property real opacity: panel.opacity
    implicitWidth: Math.max(1, contentWidth + leftPadding + rightPadding + gapLeft + gapRight)
    implicitHeight: Math.max(1, contentHeight + topPadding + bottomPadding + gapTop + gapBottom)
    visible: target !== null && held && !suppressed
    onVisibleChanged: {
        if (visible) {
            layOut();
            updatePosition();
        } else {
            holding = false;
        }
        countNotice(visible);
    }

    Item {
        anchors.fill: parent
        HoverHandler { id: over }

        Text {
            id: probe
            visible: false
            text: tooltip.description
            textFormat: Text.PlainText
            wrapMode: Text.NoWrap
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
        }

        Rectangle {
            id: panel
            objectName: "noticeSurface"
            x: tooltip.gapLeft
            y: tooltip.gapTop
            width: Math.max(1, tooltip.contentWidth + tooltip.leftPadding + tooltip.rightPadding)
            height: Math.max(1, tooltip.contentHeight + tooltip.topPadding + tooltip.bottomPadding)
            color: Theme.panelBackground
            radius: Theme.panelRadius
            border.width: Theme.borderWidth
            border.color: Theme.panelOutline
            opacity: tooltip.visible ? 1 : 0
            Behavior on opacity {
                enabled: Theme.panelAnimation
                NumberAnimation { duration: 120; easing.type: Easing.OutCubic }
            }

            Column {
                id: contentColumn
                x: tooltip.leftPadding
                y: tooltip.topPadding
                width: tooltip.contentWidth

                Grid {
                    id: cards
                    objectName: "thumbnails"
                    // In the middle of a notice that keeps the width it had with more cards.
                    x: Math.round(((parent?.width ?? width) - width) / 2)
                    columns: tooltip.columns
                    spacing: tooltip.cardGap
                    horizontalItemAlignment: Grid.AlignHCenter
                    visible: tooltip.windows.length > 0
                    // Read again after each layout: cards that change places change the columns.
                    property int layouts: 0
                    onPositioningComplete: ++layouts
                    readonly property size full: {
                        layouts;
                        const area = TaskbarModel.gridSize(children, columns, spacing);
                        return Qt.size(area.width, area.height);
                    }
                    Repeater {
                        model: tooltip.thumbnails
                        WindowThumbnail {
                            required property string windowId
                            pictureHeight: tooltip.pictureHeight
                            minimumWidth: Math.min(tooltip.widestPicture, Theme.scaled(272))
                            maximumWidth: Math.min(tooltip.widestPicture, 2 * tooltip.pictureHeight)
                            padding: tooltip.cardPadding
                            crop: tooltip.taskbar?.previews?.[windowId] ?? null
                            frame: tooltip.taskbar?.frames?.[windowId] ?? null
                            iconSource: tooltip.iconSource
                            // Read from the current list: a new title changes the text and nothing else.
                            title: Theme.plainText(tooltip.windows.find(
                                window => String(window.id) === windowId)?.title ?? "", 512)
                                || (tooltip.notice.lines[0] ?? "")
                            showing: tooltip.visible
                            keeping: tooltip.holding
                            onPicked: tooltip.pick(windowId)
                            onCloseRequested: tooltip.closeWindow(windowId)
                        }
                    }
                }
                Repeater {
                    model: tooltip.lines
                    Text {
                        objectName: "noticeLine"
                        required property string modelData
                        width: tooltip.contentWidth
                        text: modelData
                        textFormat: Text.PlainText
                        wrapMode: Text.WrapAtWordBoundaryOrAnywhere
                        maximumLineCount: 2
                        elide: Text.ElideRight
                        horizontalAlignment: Text.AlignHCenter
                        color: tooltip.windows.length > 0 ? Theme.muted : Theme.text
                        font.family: Theme.fontFamily
                        font.pixelSize: tooltip.windows.length > 0 ? Theme.labelFontSize : Theme.bodyFontSize
                    }
                }
            }
        }
    }
}
