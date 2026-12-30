pragma ComponentBehavior: Bound
import QtQuick
// Qualified: Controls has its own ContextMenu type, which would hide ours.
import QtQuick.Controls.Basic as Controls
import qs.core
import qs.ui
import "../../core/TaskbarModel.js" as TaskbarModel

// Hover notice of a taskbar or dock icon: a few windows, each title on two lines at most.
PlainToolTip {
    id: tooltip
    property var entry: null
    property var taskbar: null
    property string iconSource: ""
    readonly property var allWindows: entry?.windows?.length ? entry.windows
        : entry?.window ? [entry.window] : []
    // Ids with a preview, as text: a tree read that changes none does not rebuild the thumbnails.
    readonly property string previewed: allWindows.filter(window => taskbar?.previews?.[window.id])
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
    // One row for each id. Kept in step by hand: a thumbnail built while the notice is shown would
    // capture the notice itself, so those of the windows that stay are never rebuilt.
    readonly property ListModel thumbnails: ListModel {}
    onWindowIdsChanged: syncThumbnails()
    Component.onCompleted: syncThumbnails()
    function syncThumbnails(): void {
        const ids = windowIds ? windowIds.split(" ") : [];
        for (let row = thumbnails.count - 1; row >= 0; --row)
            if (!ids.includes(thumbnails.get(row).windowId)) thumbnails.remove(row);
        ids.forEach((id, index) => {
            let row = index;
            while (row < thumbnails.count && thumbnails.get(row).windowId !== id) ++row;
            if (row === thumbnails.count) thumbnails.insert(index, {windowId: id});
            else if (row !== index) thumbnails.move(row, index, 1);
        });
    }
    readonly property int thumbnailWidth: windows.length === 1 ? 200 : windows.length === 2 ? 158 : 104
    readonly property int columns: Math.min(windows.length, 3)
    // The thumbnails can need more room than the text.
    contentWidth: Math.max(columns ? columns * thumbnailWidth + (columns - 1) * 4 : 0,
                           Math.min(naturalTextWidth, maximumTextWidth))
    onPointedChanged: {
        chosen = false;
        if (pointed && typeof taskbar?.refreshTree === "function") taskbar.refreshTree();
        track();
    }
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
    // A window was picked: the notice stays closed until the pointer leaves or returns to the icon.
    property bool chosen: false
    // The pointer is over the notice. Apart from the handler so tests can drive it: offscreen, hover is unreliable.
    property bool overNotice: over.hovered
    onOverNoticeChanged: track()
    function track(): void {
        // Closing changes the hover: it must not hold the notice again.
        if (chosen) return;
        if (pointed || (visible && overNotice)) {
            linger.stop();
            held = true;
        } else if (visible) {
            linger.restart();
        } else {
            // Left before the notice was shown: it must not appear afterwards.
            held = false;
        }
    }
    function release(): void {
        linger.stop();
        held = false;
    }
    function pick(windowId: string): void {
        const target = windows.find(candidate => String(candidate.id) === windowId);
        if (target) taskbar?.dispatch(target.id, "focus");
        chosen = true;
        release();
    }
    readonly property var notice: TaskbarModel.details(Object.assign({}, entry, {windows: ordered}),
        text => Theme.plainText(text, 512), 5)
    // Application and titles come first; our own lines follow and are never cut.
    readonly property var lines: notice.lines.concat([
        notice.hidden > 0 ? I18n.t("taskbar.more_windows", {count: notice.hidden}) : "",
        windows.length > 0 ? I18n.t("taskbar.thumbnail_hint") : "",
        entry ? I18n.t(TaskbarModel.opensWindow(entry) ? "taskbar.group_hint" : "taskbar.menu_hint") : ""
    ].filter(Boolean))
    description: lines.join("\n")
    // A window of its own: the bar and dock surfaces are too small to hold it.
    popupType: Controls.Popup.Window
    visible: held && !suppressed
    // Only `visible` closes it: a press on a thumbnail must reach it.
    closePolicy: Controls.Popup.NoAutoClose
    contentItem: Column {
        HoverHandler {
            id: over
            // The padding around the content is part of the notice.
            margin: tooltip.leftPadding
        }
        Flow {
            objectName: "thumbnails"
            width: parent?.width ?? 0
            spacing: 4
            visible: tooltip.windows.length > 0
            Repeater {
                model: tooltip.thumbnails
                WindowThumbnail {
                    required property string windowId
                    width: tooltip.thumbnailWidth
                    crop: tooltip.taskbar?.previews?.[windowId] ?? null
                    iconSource: tooltip.iconSource
                    // Read from the current list: a new title changes the text and nothing else.
                    title: tooltip.windows.length > 1 ? Theme.plainText(
                        tooltip.windows.find(window => String(window.id) === windowId)?.title ?? "", 512) : ""
                    showing: tooltip.visible
                    onPicked: tooltip.pick(windowId)
                }
            }
        }
        Repeater {
            model: tooltip.lines
            Text {
                required property string modelData
                required property int index
                width: parent?.width ?? 0
                text: modelData
                textFormat: Text.PlainText
                wrapMode: Text.WrapAtWordBoundaryOrAnywhere
                maximumLineCount: index < tooltip.notice.lines.length ? 2 : 100
                elide: Text.ElideRight
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
            }
        }
    }
}
