pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import qs.core
import qs.ui

// The Sway page of Settings. The reload itself belongs to SwayReload: this only asks and shows.
ColumnLayout {
    id: page

    // False once the panel is on its way out: nobody reads the answer then.
    property bool watched: true
    // What this page adds to SwayReload.viewers.
    property int counted: 0

    function count(): void {
        const now = watched ? 1 : 0;
        SwayReload.viewers += now - counted;
        counted = now;
    }

    spacing: Theme.spacing
    onWatchedChanged: count()
    Component.onCompleted: count()
    Component.onDestruction: SwayReload.viewers -= counted

    IconButton {
        objectName: "settingsSwayReload"
        label: I18n.t("settings.reload_sway")
        interactive: !SwayReload.busy
        onClicked: if (interactive) SwayReload.run()
    }
    Notice {
        Layout.fillWidth: true
        text: I18n.t(SwayReload.message)
    }
    ListView {
        Layout.fillWidth: true
        Layout.fillHeight: true
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        spacing: Theme.menuRowSpacing
        model: SwayReload.errors

        ScrollBar.vertical: ThemedScrollBar { id: errorsScrollBar }

        delegate: Notice {
            required property string modelData
            width: ListView.view.width - errorsScrollBar.gutterWidth
            // Paths have no spaces to wrap at.
            wrapMode: Text.Wrap
            text: modelData
        }
    }

    component Notice: Text {
        visible: text !== ""
        textFormat: Text.PlainText
        wrapMode: Text.WordWrap
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
    }
}
