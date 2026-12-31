pragma ComponentBehavior: Bound
import QtQuick
import qs.core

// The 24 h / 12 h choice that heads the time zone page; it is saved as soon as it is pressed.
Row {
    id: selector

    // The ConfigurationService of the host: it says which format is saved and whether it can change.
    required property var snapshot
    // Where Tab goes past either end; null keeps Qt's own order.
    property Item outsideFocus: null
    // Where Shift+Tab goes from the first option, when it is not where Tab goes from the last one.
    property Item outsideBacktabFocus: outsideFocus
    readonly property Item first: hours24
    readonly property Item last: hours12
    // The option holding the keyboard, for a host that forwards keys itself.
    readonly property Item focused: hours24.focus ? hours24 : hours12.focus ? hours12 : null
    // Nothing is highlighted until the settings are read.
    readonly property var saved: snapshot.data ? snapshot.data.twelveHourClock === true : null

    spacing: Theme.menuRowSpacing

    Choice {
        id: hours24
        objectName: "hourFormat-24"
        host: selector
        twelve: false
        label: I18n.t("clock.hours_24")
        description: I18n.t("clock.hours_24_name")
        KeyNavigation.tab: hours12
        // Not KeyNavigation: it would also rewrite the outside item's own Tab order.
        Keys.onBacktabPressed: event => { event.accepted = selector.leave(Qt.BacktabFocusReason); }
    }
    Choice {
        id: hours12
        objectName: "hourFormat-12"
        host: selector
        twelve: true
        label: I18n.t("clock.hours_12")
        description: I18n.t("clock.hours_12_name")
        KeyNavigation.backtab: hours24
        Keys.onTabPressed: event => { event.accepted = selector.leave(Qt.TabFocusReason); }
    }

    function leave(reason: int): bool {
        const target = reason === Qt.BacktabFocusReason ? outsideBacktabFocus : outsideFocus;
        if (target)
            target.forceActiveFocus(reason);
        return target !== null;
    }

    // An inline component does not see the ids of this file: the row is handed to it.
    component Choice: IconButton {
        required property var host
        required property bool twelve
        width: Math.max(implicitWidth, Theme.menuRowHeight * 2)
        highlighted: host.saved === twelve
        checkable: true
        checked: highlighted
        groupChoice: true
        interactive: !host.snapshot.busy && !!host.snapshot.writer && !host.snapshot.failed
        onClicked: if (interactive && !highlighted)
            host.snapshot.writer.saveModuleSetting("clock", "use-12-hour", String(twelve))
    }
}
