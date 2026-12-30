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
    readonly property int thumbnailWidth: windows.length === 1 ? 200 : windows.length === 2 ? 158 : 104
    readonly property int columns: Math.min(windows.length, 3)
    // The thumbnails can need more room than the text.
    contentWidth: Math.max(columns ? columns * thumbnailWidth + (columns - 1) * 4 : 0,
                           Math.min(naturalTextWidth, maximumTextWidth))
    onPointedChanged: if (pointed && typeof taskbar?.refreshTree === "function") taskbar.refreshTree()
    // The pointer is over the icon.
    property bool pointed: false
    // The menu is open, or the icon was pressed.
    property bool suppressed: false
    readonly property var notice: TaskbarModel.details(Object.assign({}, entry, {windows: ordered}),
        text => Theme.plainText(text, 512), 5)
    // Application and titles come first; our own lines follow and are never cut.
    readonly property var lines: notice.lines.concat([
        notice.hidden > 0 ? I18n.t("taskbar.more_windows", {count: notice.hidden}) : "",
        entry ? I18n.t(TaskbarModel.opensWindow(entry) ? "taskbar.group_hint" : "taskbar.menu_hint") : ""
    ].filter(Boolean))
    description: lines.join("\n")
    // A window of its own: the bar and dock surfaces are too small to hold it.
    popupType: Controls.Popup.Window
    visible: pointed && !suppressed
    contentItem: Column {
        Flow {
            objectName: "thumbnails"
            width: parent?.width ?? 0
            spacing: 4
            visible: tooltip.windows.length > 0
            Repeater {
                model: tooltip.windows
                WindowThumbnail {
                    required property var modelData
                    width: tooltip.thumbnailWidth
                    crop: tooltip.taskbar?.previews?.[modelData.id] ?? null
                    iconSource: tooltip.iconSource
                    title: tooltip.windows.length > 1 ? Theme.plainText(modelData.title ?? "", 512) : ""
                    showing: tooltip.visible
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
