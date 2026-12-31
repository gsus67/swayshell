pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import qs.ui

// Content of the Security window (SecurityWindow.qml owns the surface, the pages and the
// services). It has no PanelWindow, so the layout and the keyboard can be tested on their own.
//
// Layout (docs/DISENO-SELINUX-FIREWALL.md, section 2): from 820 px wide a centred frame of at most
// 920 px with a 196 px sidebar (groups SELINUX and CORTAFUEGOS); below 820 px the sidebar folds
// into a Flow of tab buttons above the page, with the same content and nothing cut off. The frame
// moves by dragging its title bar; only the close button of that bar (or Esc) closes the window.
FocusScope {
    id: rootItem

    // The SecurityWindow that owns the pages, the services and the open state.
    required property var controller

    readonly property int compactBelow: 820
    readonly property int maxFrameWidth: 920
    // A long page (the booleans list) scrolls inside the frame instead of making it as tall as the screen.
    readonly property real maxFrameHeight: Math.min(760, height * 0.85)
    readonly property int sidebarWidth: 196
    readonly property bool compact: width < compactBelow

    // Handles for the tests.
    readonly property Item frameItem: frame
    readonly property Item sidebarItem: sidebar
    readonly property Item tabsItem: tabsFlow
    readonly property Item selinuxPage: selinuxView
    readonly property Item booleansPage: booleansView
    readonly property Item contextsPage: contextsView
    readonly property Item alertsPage: alertsView
    readonly property Item firewallPage: firewallView
    readonly property Item scrollerItem: scroller

    focus: true

    // Where the title bar was dragged to (top left corner of the frame); centred until then.
    property bool moved: false
    property real movedX: 0
    property real movedY: 0

    // A position of the frame held inside this item, which covers the whole screen.
    function clampX(x: real): real {
        return Math.max(0, Math.min(width - frame.width, x));
    }

    function clampY(y: real): real {
        return Math.max(0, Math.min(height - frame.height, y));
    }

    function pageIndex(): int {
        return controller.pages.findIndex(entry => entry.id === controller.page);
    }

    // The focusable item of the entry of the page on screen (the sidebar row or the tab button).
    function currentEntry(): var {
        const entry = (compact ? tabs : navigation).itemAt(pageIndex());
        return entry ? entry.target : null;
    }

    // Where the page was scrolled when a booleans confirmation opened (it scrolls to the top to show
    // the card); -1 when no confirmation holds a position.
    property real scrollBeforeConfirmation: -1

    function maxScroll(): real {
        return Math.max(0, scroller.contentHeight - scroller.height);
    }

    // Scrolls the page just enough to show `item` (a control inside the page that has the focus).
    function revealItem(item: Item): void {
        let inPage = false;
        for (let ancestor = item; ancestor; ancestor = ancestor.parent) {
            if (ancestor === scroller.contentItem) {
                inPage = true;
                break;
            }
        }
        if (!inPage || !item.visible)
            return;
        const top = item.mapToItem(scroller.contentItem, 0, 0).y;
        const bottom = top + item.height;
        if (top < scroller.contentY || item.height >= scroller.height) {
            // An item that fits in the first screen of the page brings the page back to its start
            // (the title, the search and the filters stay in view above it).
            const inFirstScreen = bottom + Theme.spacing <= scroller.height;
            scroller.contentY = inFirstScreen ? 0 : Math.min(maxScroll(), Math.max(0, top - Theme.spacing));
        } else if (bottom > scroller.contentY + scroller.height)
            scroller.contentY = Math.min(maxScroll(), bottom - scroller.height + Theme.spacing);
    }

    // The card that confirms the read of the permissive domains is shown once the page is laid out with it
    // (nothing happens if it was cancelled or the page was left meanwhile).
    function revealReadConfirmation(): void {
        if (!selinuxView.readConfirming || controller.page !== "selinux")
            return;
        selinuxView.layoutNow();
        revealItem(selinuxView.readConfirmationCard);
    }

    // The keyboard moves the focus through rows that may lie outside the scrolled area.
    function revealFocused(): void {
        const item = rootItem.Window.activeFocusItem;
        if (item)
            revealItem(item);
    }

    function focusCurrentPage(): void {
        const target = currentEntry();
        if (target)
            target.forceActiveFocus();
    }

    // Moves the selection one entry up or down (it stops at both ends) and keeps the focus on it.
    function stepPage(delta: int): void {
        const next = Math.max(0, Math.min(controller.pages.length - 1, pageIndex() + delta));
        controller.selectPage(controller.pages[next].id);
        focusCurrentPage();
    }

    function chooseEntry(pageId: string): void {
        controller.selectPage(pageId);
        focusCurrentPage();
    }

    // The firewall page with a port and protocol already typed in the form of a new rule. The window
    // only changes page and fills the form; the user reviews and confirms any change there.
    function openFirewallWith(port: string, protocol: string): void {
        chooseEntry("firewall");
        firewallView.prefillPort(port, protocol);
        scroller.contentY = 0;
    }

    // The alerts entry says how many there are once they have been read.
    function entryCount(pageId: string): string {
        const selinux = controller.selinux;
        return pageId === "alerts" && selinux && selinux.alertsStatus === "ok" ? " (" + selinux.alertsTotal + ")" : "";
    }

    // Esc cancels the confirmation open on the page; otherwise it closes the window.
    function handleEscape(): void {
        if (controller.page === "selinux" && selinuxView.readConfirming)
            selinuxView.cancelRead();
        else if (controller.page === "selinux" && selinuxView.confirming)
            selinuxView.cancelConfirmation();
        else if (controller.page === "alerts" && alertsView.confirming)
            alertsView.cancelConfirmation();
        else if (controller.page === "firewall" && firewallView.confirming)
            firewallView.cancelConfirmation();
        else if (controller.page === "booleans" && booleansView.localReadConfirming)
            booleansView.cancelLocalRead();
        else if (controller.page === "booleans" && booleansView.confirming)
            booleansView.cancelConfirmation();
        else if (controller.page === "contexts" && contextsView.confirming)
            contextsView.cancelConfirmation();
        else
            controller.close();
    }

    // Deferred until the page is laid out. A Timer child is dropped with the window.
    Timer {
        id: focusPageLater
        interval: 0
        onTriggered: rootItem.focusCurrentPage()
    }
    Component.onCompleted: focusPageLater.start()

    // Deferred until the card of the read is shown and the page is laid out with it.
    Timer {
        id: revealReadLater
        interval: 0
        onTriggered: rootItem.revealReadConfirmation()
    }
    Keys.onEscapePressed: event => {
        handleEscape();
        event.accepted = true;
    }

    Connections {
        target: rootItem.controller

        // openOn() or selectPage() changed the page while the window was open.
        function onFocusRequested(): void {
            rootItem.focusCurrentPage();
        }

        // A confirmation of any page must not survive out of sight: it could run a command on a
        // state that has changed since it was armed.
        function onPageChanged(): void {
            if (rootItem.controller.page !== "selinux") {
                selinuxView.cancelConfirmation();
                selinuxView.cancelRead();
            }
            if (rootItem.controller.page !== "alerts")
                alertsView.cancelConfirmation();
            if (rootItem.controller.page !== "firewall")
                firewallView.cancelConfirmation();
            if (rootItem.controller.page !== "booleans") {
                booleansView.cancelConfirmation();
                booleansView.cancelLocalRead();
            }
            if (rootItem.controller.page !== "contexts")
                contextsView.cancelConfirmation();
        }
    }

    Connections {
        target: rootItem.Window.window

        function onActiveFocusItemChanged(): void {
            rootItem.revealFocused();
        }
    }

    Rectangle {
        id: frame
        objectName: "securityFrame"
        x: rootItem.clampX(rootItem.moved ? rootItem.movedX : Math.round((rootItem.width - width) / 2))
        y: rootItem.clampY(rootItem.moved ? rootItem.movedY : Math.round((rootItem.height - height) / 2))
        width: Math.min(rootItem.maxFrameWidth, parent.width - 4 * Theme.spacing)
        height: Math.min(rootItem.maxFrameHeight, parent.height - 4 * Theme.spacing,
                         titleBar.height + (rootItem.compact
                             ? tabsFlow.height + pageHost.height + 4 * Theme.spacing
                             : Math.max(pageHost.height, sidebarColumn.implicitHeight) + 3 * Theme.spacing))
        color: Theme.panelBackground
        radius: Theme.panelRadius
        border.width: Theme.borderWidth
        border.color: Theme.accent
        clip: true

        MouseArea {
            anchors.fill: parent
        }

        // The title bar, over the sidebar or the tabs and the page.
        Item {
            id: titleBar
            objectName: "securityTitleBar"
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: Theme.spacing
            height: Math.max(titleText.implicitHeight, closeButton.implicitHeight)

            // Dragging the bar moves the frame. The pointer is read in the coordinates of the whole
            // window, which stay still while the bar moves under it.
            MouseArea {
                anchors.left: parent.left
                anchors.right: closeButton.left
                anchors.top: parent.top
                anchors.bottom: parent.bottom

                // From the pointer to the top left corner of the frame, taken on press.
                property point grab

                onPressed: mouse => {
                    const point = mapToItem(rootItem, mouse.x, mouse.y);
                    grab = Qt.point(frame.x - point.x, frame.y - point.y);
                }
                onPositionChanged: mouse => {
                    const point = mapToItem(rootItem, mouse.x, mouse.y);
                    rootItem.movedX = rootItem.clampX(point.x + grab.x);
                    rootItem.movedY = rootItem.clampY(point.y + grab.y);
                    rootItem.moved = true;
                }
            }

            Text {
                id: titleText
                objectName: "securityTitle"
                anchors.left: parent.left
                anchors.right: closeButton.left
                anchors.rightMargin: Theme.spacing
                anchors.verticalCenter: parent.verticalCenter
                text: I18n.t("security.title")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize + 2
                font.bold: true
                Accessible.role: Accessible.Heading
                Accessible.name: text
            }

            CloseButton {
                id: closeButton
                objectName: "securityClose"
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                description: I18n.t("common.close_window")
                onClicked: rootItem.controller.close()
            }
        }

        Item {
            id: sidebar
            objectName: "securitySidebar"
            visible: !rootItem.compact
            Accessible.role: Accessible.PageTabList
            Accessible.name: I18n.t("security.nav_label")
            anchors.left: parent.left
            anchors.top: titleBar.bottom
            anchors.bottom: parent.bottom
            width: rootItem.sidebarWidth

            Column {
                id: sidebarColumn
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Theme.spacing
                spacing: Theme.spacing / 2

                Repeater {
                    id: navigation
                    model: rootItem.controller.pages

                    delegate: Column {
                        id: entry

                        required property var modelData
                        required property int index
                        readonly property bool current: rootItem.controller.page === modelData.id
                        // The focusable row (the item the keyboard moves between).
                        readonly property Item target: navItem

                        width: sidebarColumn.width
                        spacing: Theme.spacing / 2

                        // The heading of a group shows once, over its first entry.
                        Text {
                            objectName: "securityGroup_" + entry.modelData.id
                            visible: entry.index === 0
                                || rootItem.controller.pages[entry.index - 1].groupKey !== entry.modelData.groupKey
                            width: parent.width
                            topPadding: Theme.spacing / 2
                            text: I18n.t(entry.modelData.groupKey)
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            color: Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.labelFontSize
                            font.bold: true
                            font.capitalization: Font.AllUppercase
                            Accessible.role: Accessible.Heading
                            Accessible.name: text
                        }

                        Rectangle {
                            id: navItem
                            objectName: "securityNav_" + entry.modelData.id
                            width: parent.width
                            height: Math.max(Math.round(Theme.rowHeight * 1.25), navLabel.implicitHeight + Theme.spacing)
                            radius: Theme.controlRadius
                            color: entry.current ? Qt.alpha(Theme.accent, 0.2)
                                : hover.hovered ? Theme.surfaceGlass : Theme.clear
                            // While the Firewall page is working the other sections wait.
                            opacity: entry.current || !rootItem.controller.pageLocked
                                ? 1 : Theme.disabledControlOpacity
                            border.width: activeFocus ? Theme.borderWidth : 0
                            border.color: Theme.accent
                            activeFocusOnTab: true
                            Accessible.role: Accessible.PageTab
                            Accessible.name: I18n.t(entry.modelData.labelKey) + rootItem.entryCount(entry.modelData.id)
                            Accessible.selected: entry.current
                            // A row that waits for the Firewall page keeps its place for a screen
                            // reader (focusable, activatable) and says that it is unavailable.
                            Accessible.focusable: true
                            Accessible.description: !entry.current && rootItem.controller.pageLocked
                                ? I18n.t("ui.control_unavailable") : ""
                            Accessible.onPressAction: rootItem.chooseEntry(entry.modelData.id)

                            Keys.onUpPressed: event => {
                                rootItem.stepPage(-1);
                                event.accepted = true;
                            }
                            Keys.onDownPressed: event => {
                                rootItem.stepPage(1);
                                event.accepted = true;
                            }
                            Keys.onReturnPressed: event => {
                                rootItem.chooseEntry(entry.modelData.id);
                                event.accepted = true;
                            }
                            Keys.onEnterPressed: event => {
                                rootItem.chooseEntry(entry.modelData.id);
                                event.accepted = true;
                            }
                            Keys.onSpacePressed: event => {
                                rootItem.chooseEntry(entry.modelData.id);
                                event.accepted = true;
                            }

                            HoverHandler {
                                id: hover
                            }

                            TapHandler {
                                onTapped: rootItem.chooseEntry(entry.modelData.id)
                            }

                            Text {
                                id: navLabel
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.leftMargin: Theme.spacing
                                anchors.rightMargin: Theme.spacing
                                anchors.verticalCenter: parent.verticalCenter
                                text: I18n.t(entry.modelData.labelKey) + rootItem.entryCount(entry.modelData.id)
                                textFormat: Text.PlainText
                                wrapMode: Text.Wrap
                                color: Theme.text
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.bodyFontSize
                                font.bold: entry.current
                            }
                        }
                    }
                }
            }

            Rectangle {
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.bottom: parent.bottom
                width: Theme.borderWidth
                // Opaque like the card borders (SecurityCard): a see-through muted line fell below 3:1.
                color: Theme.muted
            }
        }

        // Below 820 px the sidebar is replaced by these tabs.
        Flow {
            id: tabsFlow
            objectName: "securityTabs"
            visible: rootItem.compact
            Accessible.role: Accessible.PageTabList
            Accessible.name: I18n.t("security.nav_label")
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: titleBar.bottom
            anchors.margins: Theme.spacing
            spacing: Theme.spacing / 2

            Repeater {
                id: tabs
                model: rootItem.controller.pages

                delegate: IconButton {
                    id: tab

                    required property var modelData
                    required property int index
                    readonly property bool current: rootItem.controller.page === modelData.id
                    // Same contract as the sidebar rows: the focusable item of the entry.
                    readonly property Item target: tab

                    objectName: "securityTab_" + modelData.id
                    label: I18n.t(modelData.tabKey) + rootItem.entryCount(modelData.id)
                    highlighted: current
                    checkable: true
                    checked: current
                    groupChoice: true
                    Accessible.role: Accessible.PageTab
                    // While the Firewall page is working the other sections wait.
                    interactive: current || !rootItem.controller.pageLocked
                    onClicked: rootItem.chooseEntry(modelData.id)

                    Keys.onUpPressed: event => {
                        rootItem.stepPage(-1);
                        event.accepted = true;
                    }
                    Keys.onLeftPressed: event => {
                        rootItem.stepPage(-1);
                        event.accepted = true;
                    }
                    Keys.onDownPressed: event => {
                        rootItem.stepPage(1);
                        event.accepted = true;
                    }
                    Keys.onRightPressed: event => {
                        rootItem.stepPage(1);
                        event.accepted = true;
                    }
                }
            }
        }

        StableFlickable {
            id: scroller
            anchors.left: rootItem.compact ? parent.left : sidebar.right
            anchors.right: parent.right
            anchors.top: rootItem.compact ? tabsFlow.bottom : titleBar.bottom
            anchors.bottom: parent.bottom
            anchors.margins: Theme.spacing
            clip: true
            contentWidth: width
            contentHeight: pageHost.height
            boundsBehavior: Flickable.StopAtBounds

            ScrollBar.vertical: ThemedScrollBar { id: scrollBar }

            Item {
                id: pageHost
                width: scroller.width - scrollBar.gutterWidth
                height: rootItem.controller.page === "selinux" ? selinuxView.implicitHeight
                    : rootItem.controller.page === "booleans" ? booleansView.implicitHeight
                    : rootItem.controller.page === "contexts" ? contextsView.implicitHeight
                    : rootItem.controller.page === "alerts" ? alertsView.implicitHeight
                    : firewallView.implicitHeight

                // The card grows when its preview arrives: its buttons must stay in view.
                onHeightChanged: if (booleansView.confirming || booleansView.localReadConfirming
                        || contextsView.confirming || alertsView.confirming
                        || selinuxView.confirming || selinuxView.readConfirming) rootItem.revealFocused()

                SelinuxSummaryView {
                    id: selinuxView
                    objectName: "securitySelinuxView"
                    width: parent.width
                    visible: rootItem.controller.page === "selinux"
                    selinux: rootItem.controller.selinux
                    windowWorking: rootItem.controller.otherServicesWorking
                    onBooleansRequested: rootItem.chooseEntry("booleans")
                    // Same scroll contract as the alerts page: once the change starts, what shows it is
                    // at the top.
                    onConfirmingChanged: {
                        if (confirming) {
                            rootItem.scrollBeforeConfirmation = scroller.contentY;
                            scroller.contentY = 0;
                        }
                    }
                    // The confirmation of the read of the permissive domains follows the same contract, but
                    // its card lies under the status card and the return button: the page scrolls just
                    // enough to show it, not to the top.
                    onReadConfirmingChanged: {
                        if (readConfirming) {
                            rootItem.scrollBeforeConfirmation = scroller.contentY;
                            revealReadLater.restart();
                        }
                    }
                    onConfirmationClosed: started => {
                        if (!started && rootItem.scrollBeforeConfirmation >= 0 && rootItem.controller.page === "selinux")
                            scroller.contentY = Math.min(rootItem.scrollBeforeConfirmation, rootItem.maxScroll());
                        rootItem.scrollBeforeConfirmation = -1;
                    }
                }

                SelinuxAlertsView {
                    id: alertsView
                    objectName: "securityAlertsView"
                    width: parent.width
                    visible: rootItem.controller.page === "alerts"
                    selinux: rootItem.controller.selinux
                    contexts: rootItem.controller.contexts
                    permissiveBusy: rootItem.controller.permissiveBusy
                    windowWorking: rootItem.controller.alertsBlocked
                    installTerminal: rootItem.controller.packageTerminal
                    // Same scroll contract as the booleans page, except after a confirmation that started
                    // something: what shows it is at the top.
                    onConfirmingChanged: {
                        if (confirming) {
                            rootItem.scrollBeforeConfirmation = scroller.contentY;
                            scroller.contentY = 0;
                        }
                    }
                    onConfirmationClosed: started => {
                        if (!started && rootItem.scrollBeforeConfirmation >= 0 && rootItem.controller.page === "alerts")
                            scroller.contentY = Math.min(rootItem.scrollBeforeConfirmation, rootItem.maxScroll());
                        rootItem.scrollBeforeConfirmation = -1;
                    }
                }

                SelinuxBooleansView {
                    id: booleansView
                    objectName: "securityBooleansView"
                    width: parent.width
                    visible: rootItem.controller.page === "booleans"
                    selinux: rootItem.controller.selinux
                    permissiveBusy: rootItem.controller.permissiveBusy
                    windowWorking: rootItem.controller.otherServicesWorking
                    // The card opens at the top; whatever ends it, the page goes back to where it was
                    // (once the view has laid the page out without the card). The card of the read of
                    // the booleans with a saved change has the same contract.
                    onConfirmingChanged: {
                        if (confirming) {
                            rootItem.scrollBeforeConfirmation = scroller.contentY;
                            scroller.contentY = 0;
                        }
                    }
                    onLocalReadConfirmingChanged: {
                        if (localReadConfirming) {
                            rootItem.scrollBeforeConfirmation = scroller.contentY;
                            scroller.contentY = 0;
                        }
                    }
                    onConfirmationClosed: {
                        // A card cancelled by a page change must not drag the old position onto the
                        // page that opens: only the booleans page gets its scroll back.
                        if (rootItem.scrollBeforeConfirmation >= 0 && rootItem.controller.page === "booleans")
                            scroller.contentY = Math.min(rootItem.scrollBeforeConfirmation, rootItem.maxScroll());
                        rootItem.scrollBeforeConfirmation = -1;
                    }
                }

                SelinuxContextsView {
                    id: contextsView
                    objectName: "securityContextsView"
                    width: parent.width
                    visible: rootItem.controller.page === "contexts"
                    contexts: rootItem.controller.contexts
                    permissiveBusy: rootItem.controller.permissiveBusy
                    windowWorking: rootItem.controller.contextsBlocked
                    // The link of a port label: the firewall page opens with the port typed in and
                    // nothing else (no confirmation is armed, no firewall action is called).
                    onFirewallRequested: (port, protocol) => rootItem.openFirewallWith(port, protocol)
                    // Same scroll contract as the booleans page.
                    onConfirmingChanged: {
                        if (confirming) {
                            rootItem.scrollBeforeConfirmation = scroller.contentY;
                            scroller.contentY = 0;
                        }
                    }
                    onConfirmationClosed: {
                        if (rootItem.scrollBeforeConfirmation >= 0 && rootItem.controller.page === "contexts")
                            scroller.contentY = Math.min(rootItem.scrollBeforeConfirmation, rootItem.maxScroll());
                        rootItem.scrollBeforeConfirmation = -1;
                    }
                }

                FirewallView {
                    id: firewallView
                    objectName: "securityFirewallView"
                    width: parent.width
                    visible: rootItem.controller.page === "firewall"
                    firewall: rootItem.controller.firewall
                    windowHasClose: true
                    permissiveBusy: rootItem.controller.permissiveBusy
                    windowWorking: rootItem.controller.firewallBlocked
                    // Ligado a la ventana (no al marco) para no crear un ciclo con implicitHeight.
                    // En pantallas bajas (720p) la lista de actividad no ocupa media ventana.
                    activityMaxHeight: Math.min(320, Math.max(120, rootItem.height * 0.4))
                    onConfirmingChanged: if (confirming) scroller.contentY = 0
                    onCloseRequested: rootItem.controller.close()
                }
            }
        }
    }
}
