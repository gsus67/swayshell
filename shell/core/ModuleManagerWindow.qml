pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.ui
import "ThemedTerminal.js" as ThemedTerminal

// Install, authorize, enable, disable and remove external modules and drivers.
//
// Everything runs as the user through swayshellctl, with the arguments as a list: nothing here asks for
// administrator rights and nothing is written to the shell's own files. The source is only read (never
// executed) until the user confirms the SHA-256 shown: the confirmation is passed back to swayshellctl, which
// aborts if the content is no longer exactly that one. Nothing is read when the shell starts; the window looks
// at the installed modules only when it is opened, and at a source only when the user asks.
//
// Installing never authorizes the code to run. Authorizing needs a person: the window opens a terminal that
// runs `swayshellctl module trust ID --sha256=HASH`, where the ID has to be typed (the hash only makes it
// abort if the content changed since the review). Nothing in this window can authorize without that step.
FloatingWindow {
    id: window

    property var installed: []
    // The modules found in a source: {modules, truncated, source, commit}. null until the user looks for some.
    property var found: null
    // The module under review (a candidate of `found`, or an installed one) and what is about to be done to it.
    property var chosen: null
    property bool reviewingInstalled: false
    property string foundSource: ""
    property string selectedId: ""
    // The installed module whose review was asked for: what comes back has to be exactly that one.
    property string inspectingId: ""
    // The module being installed: once it is installed it is the one selected, so it can be authorized next.
    property string justInstalled: ""
    property string confirming: ""
    // Only set while reviewing an installed module: enable it once the terminal has authorized it.
    property bool enableAfter: false
    property string notice: ""
    property string detail: ""
    readonly property string controller: Quickshell.shellPath("../bin/swayshellctl")
    readonly property bool busy: runner.running || lister.running || authorizer.running
    readonly property var current: installed.find(entry => entry.id === selectedId) ?? null

    title: I18n.t("startmenu.module_manager")
    visible: false
    implicitWidth: Math.min(screen?.width * 0.9 || 700, Theme.menuWidth * 1.8)
    implicitHeight: Math.min(screen?.height * 0.85 || 610, Theme.menuRowHeight * 18)
    color: Theme.panelBackground

    function openOn(target: var): void {
        if (!visible)
            screen = target;
        visible = true;
        if (!busy)
            reload();
    }

    function close(): void {
        visible = false;
        confirming = "";
        chosen = null;
        enableAfter = false;
        found = null;
        notice = "";
        detail = "";
    }

    function reload(): void {
        if (!lister.running)
            lister.running = true;
    }

    // Plain text of anything that came from a module or its repository.
    function plain(value: var, limit: int): string {
        return Theme.plainText(String(value ?? ""), limit);
    }

    function joined(values: var): string {
        const shown = (values ?? []).map(value => plain(value, 80)).filter(value => value !== "").join(", ");
        return shown || I18n.t("modules_manager.none");
    }

    function kindLabel(kind: var): string {
        return I18n.t(kind === "driver" ? "modules_manager.kind_driver" : "modules_manager.kind_module");
    }

    function isInstalled(moduleId: var): bool {
        return installed.some(entry => entry.id === moduleId);
    }

    function lastLine(text: string): string {
        const lines = text.split("\n").map(line => line.trim()).filter(line => line !== "");
        return lines.length > 0 ? plain(lines[lines.length - 1], 240) : "";
    }

    // The source is either an https:// address or an absolute folder; "~/" is the home folder.
    function cleanSource(text: string): string {
        const value = text.trim();
        if (value === "" || value.length > 4096 || /[\x00-\x1f\x7f]/.test(value))
            return "";
        if (value.startsWith("~/"))
            return Theme.home + value.slice(1);
        return value.startsWith("https://") || value.startsWith("/") ? value : "";
    }

    function command(args: var): var {
        const environment = ["XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "WAYLAND_DISPLAY", "SWAYSOCK"]
            .map(name => [name, Quickshell.env(name)])
            .filter(pair => pair[1])
            .map(pair => "--setenv=" + pair[0] + "=" + pair[1]);
        return ["/usr/bin/systemd-run", "--user", "--wait", "--pipe", "--quiet", "--collect",
            "--expand-environment=no", "-p", "NoNewPrivileges=yes", "-p", "UMask=0077",
            "-p", "RuntimeMaxSec=180s", ...environment, "--",
            controller, ...args];
    }

    // The terminal where a person authorizes the code: the arguments are a list, nothing goes through a shell.
    function terminalCommand(args: var): var {
        const session = ["WAYLAND_DISPLAY", "SWAYSOCK", "DISPLAY", "XAUTHORITY", "XDG_CURRENT_DESKTOP",
            "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR"]
            .map(name => [name, Quickshell.env(name)])
            .filter(pair => pair[1])
            .map(pair => "--setenv=" + pair.join("="));
        return ["/usr/bin/systemd-run", "--user", "--wait", "--collect", "--expand-environment=no",
            "-p", "Type=exec", "-p", "NoNewPrivileges=yes", "-p", "UMask=0077", ...session, "--",
            ...ThemedTerminal.command("swayshell-maintenance-module-trust", I18n.t("modules_manager.authorize"), Theme),
            "--hold", "--", controller, ...args];
    }

    function run(operation: string, args: var): void {
        if (runner.running)
            return;
        notice = "";
        detail = "";
        runner.operation = operation;
        runner.command = command(args);
        runner.running = true;
    }

    // The last JSON object printed: swayshellctl prints one per call.
    function parse(text: string): var {
        const line = text.split("\n").filter(candidate => candidate.startsWith("{")).pop();
        try {
            return line ? JSON.parse(line) : null;
        } catch (error) {
            return null;
        }
    }

    function look(): void {
        const source = cleanSource(sourceField.text);
        if (source === "") {
            notice = "modules_manager.source_invalid";
            detail = "";
            return;
        }
        foundSource = source;
        found = null;
        run("scan", ["module", "scan", "--", source]);
    }

    function review(entry: var): void {
        chosen = entry;
        reviewingInstalled = false;
        enableAfter = false;
        confirming = "";
        notice = "";
        detail = "";
    }

    function reviewInstalled(): void {
        enableAfter = false;
        if (current) {
            inspectingId = current.id;
            run("inspect", ["module", "scan", "--", Theme.configHome + "/swayshell/modules/" + current.id]);
        }
    }

    function leaveReview(): void {
        chosen = null;
        enableAfter = false;
        confirming = "";
    }

    // Installs the reviewed content without authorizing it: the code does not run until it is authorized
    // in a terminal. --no-overwrite makes swayshellctl itself refuse to replace a module that exists.
    function confirm(): void {
        const operation = confirming;
        confirming = "";
        if (operation !== "install" || !chosen || !/^[0-9a-f]{64}$/.test(chosen.sha256 ?? ""))
            return;
        const args = ["module", "install", "--yes", "--no-overwrite", "--sha256=" + chosen.sha256];
        // A repository is cloned again to install: it has to be at the commit that was shown in the review.
        const commit = found?.commit ?? "";
        if (commit !== "") {
            if (!/^([0-9a-f]{40}|[0-9a-f]{64})$/.test(commit)) {
                notice = "modules_manager.failed";
                return;
            }
            args.push("--commit=" + commit);
        }
        if ((chosen.path ?? ".") !== ".")
            args.push("--path=" + chosen.path);
        justInstalled = chosen.id;
        run("install", [...args, "--", foundSource]);
    }

    // Opens the terminal where the ID is typed to authorize the installed module the user reviewed.
    function authorize(): void {
        if (busy || !chosen || !reviewingInstalled || !/^[0-9a-f]{64}$/.test(chosen.sha256 ?? "")
                || !/^[a-z][a-z0-9-]{0,63}$/.test(chosen.id ?? ""))
            return;
        notice = "";
        detail = "";
        authorizer.moduleId = chosen.id;
        authorizer.enableOnSuccess = enableAfter;
        authorizer.command = terminalCommand(["module", "trust", "--sha256=" + chosen.sha256, "--", chosen.id]);
        authorizer.running = true;
    }

    function finish(operation: string, ok: bool, output: string, errors: string): void {
        if (!ok) {
            confirming = "";
            notice = operation === "scan" ? "modules_manager.scan_failed"
                : operation === "inspect" ? "modules_manager.review_failed" : "modules_manager.failed";
            detail = lastLine(errors) || lastLine(output);
            if (operation !== "scan" && operation !== "inspect")
                reload();
            return;
        }
        if (operation === "scan" || operation === "inspect") {
            const data = parse(output);
            if (!data || !Array.isArray(data.modules)) {
                notice = operation === "scan" ? "modules_manager.scan_failed" : "modules_manager.review_failed";
                return;
            }
            if (operation === "scan") {
                found = data;
                return;
            }
            const entry = data.modules[0];
            // The folder is named after the module, but its manifest is what gets authorized: both must agree.
            if (!entry || entry.error || !entry.sha256 || entry.id !== inspectingId || entry.id !== current?.id) {
                notice = "modules_manager.review_failed";
                detail = entry?.error ? plain(entry.error, 240) : "";
                return;
            }
            chosen = entry;
            reviewingInstalled = true;
            return;
        }
        confirming = "";
        notice = {
            install: "modules_manager.installed_ok", enable: "modules_manager.enabled_ok",
            disable: "modules_manager.disabled_ok", remove: "modules_manager.removed_ok"
        }[operation] ?? "";
        if (operation === "install") {
            found = null;
            chosen = null;
            enableAfter = false;
            selectedId = justInstalled;
        } else if (operation === "remove") {
            selectedId = "";
        }
        reload();
    }

    Process {
        id: lister
        command: window.command(["list", "--json"])
        stdinEnabled: false
        stdout: StdioCollector { id: listing }
        onExited: (code, exitStatus) => {
            const data = window.parse(listing.text);
            if (code !== 0 || exitStatus !== 0 || !data) {
                window.notice = "modules_manager.list_failed";
                return;
            }
            window.installed = Object.values(data)
                .filter(entry => entry.external === true && typeof entry.id === "string")
                .sort((first, second) => first.id < second.id ? -1 : first.id > second.id ? 1 : 0);
            if (!window.installed.some(entry => entry.id === window.selectedId))
                window.selectedId = "";
        }
    }

    Process {
        id: runner
        property string operation: ""
        stdinEnabled: false
        stdout: StdioCollector { id: output }
        stderr: StdioCollector { id: errors }
        onExited: (code, exitStatus) => window.finish(runner.operation, code === 0 && exitStatus === 0,
            output.text, errors.text)
    }

    // The terminal where the person types the module's ID. It starts only when asked.
    Process {
        id: authorizer
        property string moduleId: ""
        property bool enableOnSuccess: false
        stdinEnabled: false
        onExited: (code, exitStatus) => {
            const authorized = code === 0 && exitStatus === 0;
            window.notice = authorized ? "modules_manager.authorized_ok" : "modules_manager.authorize_failed";
            if (authorized) {
                window.chosen = null;
                window.confirming = "";
                window.enableAfter = false;
                if (enableOnSuccess) {
                    // The authorization was typed and accepted in the terminal: only now it can be enabled.
                    window.run("enable", ["apply", "--enable=" + moduleId]);
                    window.notice = "modules_manager.authorized_ok";
                    return;
                }
            }
            window.reload();
        }
    }

    Item {
        anchors.fill: parent

        Shortcut {
            sequence: "Escape"
            enabled: window.visible
            onActivated: {
                if (window.confirming !== "")
                    window.confirming = "";
                else if (window.chosen)
                    window.leaveReview();
                else
                    window.close();
            }
        }

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: Theme.spacing
            spacing: Theme.spacing

            RowLayout {
                Layout.fillWidth: true
                spacing: Theme.spacing

                StatusText {
                    Layout.fillWidth: true
                    text: window.title
                    color: Theme.text
                    elide: Text.ElideRight
                }

                IconButton {
                    label: "×"
                    description: I18n.t("common.close_window")
                    onClicked: window.close()
                }
            }

            // Choosing the source and the module.
            RowLayout {
                Layout.fillWidth: true
                visible: !window.chosen
                enabled: !window.busy
                spacing: Theme.spacing

                ThemedField {
                    id: sourceField
                    Layout.fillWidth: true
                    placeholder: I18n.t("modules_manager.source")
                    maximumLength: 4096
                    onEdited: value => sourceField.text = value
                    onAccepted: window.look()
                }

                IconButton {
                    label: I18n.t("modules_manager.look")
                    onClicked: window.look()
                }
            }

            StatusText {
                Layout.fillWidth: true
                visible: !window.chosen && window.found !== null
                text: I18n.t(window.found && window.found.modules.length > 0
                    ? "modules_manager.found" : "modules_manager.nothing_found")
                color: Theme.text
                wrapMode: Text.Wrap
            }

            ListView {
                id: candidates
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(count, 4) * Theme.menuDetailHeight
                visible: !window.chosen && count > 0
                clip: true
                model: window.found?.modules ?? []
                ScrollBar.vertical: ThemedScrollBar {}
                // The name is the first line (cut at the end when it is long); the ID, the type and the state
                // or the error are always on the second one, so a long name never hides them.
                delegate: ModuleRow {
                    id: candidateRow
                    required property var modelData
                    width: candidates.width
                    usable: !window.busy && !modelData.error && !!modelData.sha256
                        && !window.isInstalled(modelData.id)
                    label: modelData.error ? window.plain(modelData.path, 120) : window.plain(modelData.name, 80)
                    contextLabel: modelData.error
                        ? I18n.t("modules_manager.cannot_install") + ": " + window.plain(modelData.error, 120)
                        : window.plain(modelData.id, 64) + " · " + window.kindLabel(modelData.kind)
                            + (window.isInstalled(modelData.id)
                                ? " · " + I18n.t("modules_manager.already_installed") : "")
                    onActivated: window.review(candidateRow.modelData)
                }
            }

            StatusText {
                Layout.fillWidth: true
                visible: !window.chosen && window.found?.truncated === true
                text: I18n.t("modules_manager.truncated")
                color: Theme.warning
                wrapMode: Text.Wrap
            }

            StatusText {
                Layout.fillWidth: true
                visible: !window.chosen
                text: I18n.t(window.installed.length > 0 ? "modules_manager.installed"
                    : "modules_manager.none_installed")
                color: Theme.text
                wrapMode: Text.Wrap
            }

            ListView {
                id: installedList
                Layout.fillWidth: true
                Layout.fillHeight: true
                visible: !window.chosen
                clip: true
                model: window.installed
                ScrollBar.vertical: ThemedScrollBar {}
                delegate: ModuleRow {
                    id: installedRow
                    required property var modelData
                    width: installedList.width
                    usable: !window.busy
                    selected: window.selectedId === modelData.id
                    label: window.plain(modelData.name ?? modelData.id, 80)
                    contextLabel: window.plain(modelData.id, 64) + " · " + window.kindLabel(modelData.kind) + " · "
                        + I18n.t(modelData.trusted !== true ? "modules_manager.state_untrusted"
                            : modelData.enabled === true ? "modules_manager.state_enabled"
                            : "modules_manager.state_disabled")
                    onActivated: {
                        window.notice = "";
                        window.selectedId = installedRow.modelData.id;
                    }
                }
            }

            // Reviewing one module: everything the user is asked to trust, before anything is installed.
            Flickable {
                id: card
                Layout.fillWidth: true
                Layout.fillHeight: true
                visible: window.chosen !== null
                clip: true
                contentWidth: width
                contentHeight: cardColumn.implicitHeight
                ScrollBar.vertical: ThemedScrollBar {}

                ColumnLayout {
                    id: cardColumn
                    width: card.width
                    spacing: Theme.spacing

                    StatusText {
                        Layout.fillWidth: true
                        text: I18n.t(window.reviewingInstalled ? "modules_manager.review_installed"
                            : "modules_manager.review")
                        color: Theme.text
                        wrapMode: Text.Wrap
                    }

                    StatusText {
                        Layout.fillWidth: true
                        text: window.plain(window.chosen?.name, 80) + " (" + window.plain(window.chosen?.id, 64) + ")"
                        color: Theme.text
                        wrapMode: Text.Wrap
                    }

                    Field {
                        label: I18n.t("modules_manager.field_kind")
                        value: window.kindLabel(window.chosen?.kind)
                    }

                    Field {
                        label: I18n.t("modules_manager.field_origin")
                        value: window.reviewingInstalled
                            ? window.plain(Theme.configHome + "/swayshell/modules/" + window.chosen?.id, 1024)
                            : window.plain(window.foundSource, 1024)
                    }

                    Field {
                        visible: !window.reviewingInstalled && (window.chosen?.path ?? ".") !== "."
                        label: I18n.t("modules_manager.field_subfolder")
                        value: window.plain(window.chosen?.path, 512)
                    }

                    Field {
                        visible: !window.reviewingInstalled && !!window.found?.commit
                        label: I18n.t("modules_manager.field_commit")
                        value: window.plain(window.found?.commit, 64)
                    }

                    Field {
                        label: I18n.t("modules_manager.field_required")
                        value: window.joined(window.chosen?.packages?.required)
                    }

                    Field {
                        label: I18n.t("modules_manager.field_optional")
                        value: window.joined(window.chosen?.packages?.optional)
                    }

                    Field {
                        label: I18n.t("modules_manager.field_network")
                        value: I18n.t(window.chosen?.network === true ? "modules_manager.network_yes"
                            : "modules_manager.network_no")
                    }

                    Field {
                        label: I18n.t("modules_manager.field_capabilities")
                        value: window.joined(window.chosen?.permissions)
                    }

                    Field {
                        label: I18n.t("modules_manager.field_sha256")
                        value: window.plain(window.chosen?.sha256, 64)
                    }

                    StatusText {
                        Layout.fillWidth: true
                        text: I18n.t("modules_manager.system_step")
                        wrapMode: Text.Wrap
                    }

                    StatusText {
                        Layout.fillWidth: true
                        text: I18n.t("modules_manager.trust_warning")
                        color: Theme.warning
                        wrapMode: Text.Wrap
                    }
                }
            }

            StatusText {
                Layout.fillWidth: true
                visible: text !== ""
                wrapMode: Text.Wrap
                color: window.confirming !== "" || window.notice.endsWith("failed")
                    || window.notice === "modules_manager.source_invalid" ? Theme.warning : Theme.muted
                text: {
                    if (window.confirming !== "")
                        return I18n.t(window.confirming === "install" ? "modules_manager.confirm_install"
                            : "modules_manager.confirm_remove");
                    if (authorizer.running)
                        return I18n.t("modules_manager.waiting_terminal");
                    const message = window.notice ? I18n.t(window.notice)
                        : window.busy ? I18n.t("settings.working") : "";
                    return window.detail ? message + " " + window.detail : message;
                }
            }

            ConfirmationButtons {
                Layout.alignment: Qt.AlignRight
                active: window.confirming !== ""
                canConfirm: !window.busy
                onCanceled: window.confirming = ""
                onConfirmed: {
                    if (window.confirming === "remove") {
                        const target = window.selectedId;
                        window.confirming = "";
                        if (target !== "")
                            window.run("remove", ["module", "remove", "--yes", "--", target]);
                    } else {
                        window.confirm();
                    }
                }
            }

            // The review's buttons.
            RowLayout {
                Layout.alignment: Qt.AlignRight
                visible: window.confirming === "" && window.chosen !== null

                IconButton {
                    label: I18n.t("modules_manager.enable_after")
                    visible: window.reviewingInstalled
                    highlighted: window.enableAfter
                    enabled: !window.busy
                    onClicked: window.enableAfter = !window.enableAfter
                }

                IconButton {
                    label: I18n.t("modules_manager.back")
                    enabled: !window.busy
                    onClicked: window.leaveReview()
                }

                IconButton {
                    label: I18n.t(window.reviewingInstalled ? "modules_manager.authorize" : "modules_manager.install")
                    enabled: !window.busy
                    onClicked: {
                        if (window.reviewingInstalled)
                            window.authorize();
                        else
                            window.confirming = "install";
                    }
                }
            }

            // What can be done with the installed module that is selected.
            RowLayout {
                Layout.alignment: Qt.AlignRight
                visible: window.confirming === "" && window.chosen === null && window.current !== null

                IconButton {
                    label: I18n.t("modules_manager.review_trust")
                    visible: window.current?.trusted !== true
                    enabled: !window.busy
                    onClicked: window.reviewInstalled()
                }

                IconButton {
                    label: I18n.t(window.current?.enabled === true ? "modules_manager.disable"
                        : "modules_manager.enable")
                    visible: window.current?.trusted === true
                    enabled: !window.busy
                    onClicked: {
                        const enabling = window.current.enabled !== true;
                        window.run(enabling ? "enable" : "disable",
                            ["apply", (enabling ? "--enable=" : "--disable=") + window.current.id]);
                    }
                }

                IconButton {
                    label: I18n.t("modules_manager.remove")
                    enabled: !window.busy
                    onClicked: window.confirming = "remove"
                }
            }
        }
    }

    component StatusText: Text {
        color: Theme.muted
        textFormat: Text.PlainText
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
    }

    // A row of a list: the name on the left (cut at its end) and, under it, the line with the ID, the type and
    // the state or the error. The whole row is the control, with the pointer, the keyboard and a screen reader.
    component ModuleRow: ListRow {
        id: moduleRow
        property bool usable: true
        property bool selected: false
        signal activated()

        height: Theme.menuDetailHeight
        menuStyle: true
        actionable: usable
        focusHighlight: true
        unavailable: !usable
        showDetailWhenUnavailable: true
        activeFocusOnTab: usable
        detail: selected ? "✓" : ""
        accessibleDescription: contextLabel
        Accessible.role: Accessible.Button
        Accessible.onPressAction: if (usable) activated()
        Keys.onReturnPressed: if (usable) activated()
        Keys.onEnterPressed: if (usable) activated()
        Keys.onSpacePressed: event => {
            if (usable && !event.isAutoRepeat)
                activated();
        }

        TapHandler {
            enabled: moduleRow.usable
            onTapped: moduleRow.activated()
        }
    }

    // One line of the review: the label and the (third-party) value as plain text.
    component Field: ColumnLayout {
        property string label: ""
        property string value: ""
        Layout.fillWidth: true
        spacing: 0

        StatusText {
            Layout.fillWidth: true
            text: parent.label
            color: Theme.text
        }

        StatusText {
            Layout.fillWidth: true
            text: parent.value
            wrapMode: Text.WrapAnywhere
        }
    }
}
