import QtQuick

// The rows of a list that is assigned again are all rebuilt: the control that had the keyboard focus
// takes it back, with the same reason so that its focus highlight stays. A row is either a control
// or a group of them.
Repeater {
    id: repeater

    // Null, or where the focus was: the key of its row and the mark of the control inside it.
    property var focused: null
    property int focusedReason: Qt.OtherFocusReason
    // Null, or the view that scrolls these rows: its focusInView() tells whether the focused control shows
    // whole, noted in focusedShown while its row is still placed, and its refocus() gives the focus back
    // without scrolling.
    property var view: null
    property bool focusedShown: false
    // Emitted once the new rows exist; `lost` when the focused one is not among them.
    signal rebuilt(bool lost, int reason)

    // Deferred until the new rows exist. The Repeater owns the Timer, so the call is dropped with it.
    // It is a property because the default one of a Repeater is its delegate.
    property Timer settleLater: Timer {
        interval: 0
        onTriggered: repeater.settle()
    }

    // Two cards can have ports of the same name, and so can two devices. A device keeps its name when
    // it is created again; two streams of one application share it, so they go by their id.
    function key(entry: var): string {
        if (!entry)
            return "";
        // A network port also goes by its protocol: 22/tcp and 22/udp are two rows.
        if (entry.port !== undefined)
            return JSON.stringify([entry.card ?? "", entry.node ?? "", entry.port, entry.protocol ?? ""]);
        // Two saved networks can have the same name.
        if (entry.uuid !== undefined)
            return JSON.stringify([entry.uuid]);
        // Entries without a name (the denial alerts) go by their id.
        return JSON.stringify([entry.isStream ? entry.id ?? entry.name : entry.name ?? entry.id]);
    }

    // The controls of a row that can take the keyboard: itself, or the ones inside it. A plain item
    // says so with activeFocusOnTab; a control from Qt Quick Controls, with its focus policy.
    function controls(item: var): var {
        const tabStop = item.activeFocusOnTab || (item.focusPolicy & Qt.TabFocus) !== 0;
        const found = tabStop && item.visible && item.enabled ? [item] : [];
        for (const child of item.children) {
            for (const control of controls(child))
                found.push(control);
        }
        return found;
    }

    // The control of a row that has the keyboard focus, or null.
    function focusedIn(item: var): var {
        const active = repeater.Window.activeFocusItem;
        for (let ancestor = active; ancestor; ancestor = ancestor.parent) {
            if (ancestor === item)
                return active;
        }
        return null;
    }

    // Which control of its row this is: the row itself, or one inside it.
    function mark(row: var, control: var): string {
        return control === row ? "" : JSON.stringify([control.objectName, key(control.modelData)]);
    }

    // Positioners only place their children when they polish: this places a whole tree on the spot,
    // inner ones first.
    function layOut(item: var): void {
        for (const child of item.children)
            layOut(child);
        if (item.forceLayout)
            item.forceLayout();
    }

    function settle(): void {
        const lost = focused !== null;
        focused = null;
        rebuilt(lost, focusedReason);
    }

    onItemRemoved: (index, item) => {
        const control = focusedIn(item);
        if (control) {
            // Of several changes in one turn only the first one still saw its row placed.
            if (!settleLater.running)
                focusedShown = !!view?.focusInView();
            focused = {key: key(item.modelData), mark: mark(item, control)};
            // Not every control says why it has the focus: the plain buttons do not.
            focusedReason = control.focusReason ?? Qt.OtherFocusReason;
            settleLater.start();
        }
    }
    onItemAdded: (index, item) => {
        // A row without a key left (its node is already destroyed) matches nothing.
        if (focused === null || focused.key === "" || key(item.modelData) !== focused.key)
            return;
        const found = focused.mark === "" ? [item] : controls(item);
        // A port that is gone leaves the focus on the first control of its device.
        const control = found.find(candidate => mark(item, candidate) === focused.mark) ?? found[0];
        if (control) {
            focused = null;
            if (view)
                view.refocus(control, focusedReason);
            else
                control.forceActiveFocus(focusedReason);
        }
    }
}
