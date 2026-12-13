pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls as Controls
import qs.core
import qs.ui

BarModule {
    id: widget

    // A Row can drop its implicit width when the bar window is hidden.
    implicitWidth: {
        let width = 0;
        for (const button of buttons.children) {
            if (button !== windowRepeater)
                width += (width > 0 ? buttons.spacing : 0) + button.implicitWidth;
        }
        return width;
    }
    available: windowEntries.length > 0

    readonly property int maxItems: Number.isInteger(widget.settings["max-items"])
                                    && widget.settings["max-items"] >= 1 && widget.settings["max-items"] <= 20
                                    ? widget.settings["max-items"] : 6
    readonly property int maxChars: Number.isInteger(widget.settings["max-chars"])
                                    && widget.settings["max-chars"] >= 4 && widget.settings["max-chars"] <= 64
                                    ? widget.settings["max-chars"] : 20
    readonly property bool currentScreenOnly: widget.settings["current-screen"] !== false
    readonly property var windowEntries: {
        const items = widget.services?.windows?.values ?? [];
        const screenName = widget.screen?.name ?? "";
        const visible = [];
        for (let i = 0; i < items.length && visible.length < maxItems; ++i) {
            const item = items[i];
            if (!item)
                continue;
            if (currentScreenOnly && screenName !== "" && Array.isArray(item.screens)
                    && item.screens.length > 0 && !item.screens.includes(screenName))
                continue;
            const raw = Theme.plainText(item.title || item.appId || "", 128).trim();
            if (raw === "")
                continue;
            const chars = Array.from(raw);
            const preview = chars.length > maxChars
                ? chars.slice(0, maxChars - 1).join("") + "…"
                : raw;
            visible.push({
                index: item.index,
                title: item.title ?? "",
                appId: item.appId ?? "",
                icon: item.icon ?? "",
                activated: Boolean(item.activated),
                preview: preview,
                description: raw
            });
        }
        return visible;
    }

    Row {
        id: buttons

        anchors.fill: parent
        spacing: Theme.barControlSpacing

        Repeater {
            id: windowRepeater

            model: widget.windowEntries

            IconButton {
                required property var modelData

                compact: true
                height: buttons.height
                radius: Theme.radius
                icon: Icons.glyph("application")
                iconSource: modelData.icon ?? ""
                description: modelData.description
                highlighted: modelData.activated
                onClicked: if (!widget.suppressClick)
                    widget.services?.windows?.activate(modelData)

                HoverHandler { id: titleHover }

                Controls.ToolTip {
                    visible: titleHover.hovered
                    delay: 500
                    contentItem: Text {
                        text: modelData.preview
                        textFormat: Text.PlainText
                        color: Theme.text
                    }
                }
            }
        }
    }
}
