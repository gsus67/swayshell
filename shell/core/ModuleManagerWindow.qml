pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.ui

// Install, authorize, enable, disable and remove external modules and drivers.
//
// Everything runs as the user through swayshellctl, with the arguments as a list, and nothing is written
// to the shell's own files. The only step that asks for administrator rights is the device permission of a
// driver: it never runs the vendor's script, it only reads it, and `swayshellctl module udev-apply` asks
// pkexec for a helper that writes a udev uaccess rule generated from a fixed template, after the user has
// seen that rule, the identity of the connected device (read from sysfs) and its SHA-256 and confirmed (the
// helper's real limit is its closed list of devices, its fixed template and its strict arguments, not the
// hash). A module with a setup recipe (lib/swayshell/module_setup.py) shows what will be installed before the
// person installs or enables it, and then `swayshellctl module setup` does it by itself, with one password
// request; a button remains only to run it after a failure or an interruption. The source is only read (never
// executed) until the user confirms the SHA-256 shown: the confirmation
// is passed back to swayshellctl, which aborts if the content is no longer exactly that one. Nothing is read
// when the shell starts; the window looks at the installed modules only when it is opened, and at a source
// only when the user asks.
//
// The modules of the official repository (exactly officialSource) are installed, authorized and enabled by
// the Install button. For any other source swayshellctl (`--window`) first opens a Yes/No window: only Yes
// installs, authorizes and enables (`module trust --window` asks the same for an installed module), and the
// hash makes it abort if the content changed since the review.
FloatingWindow {
    id: window

    // Swayshell's own modules. Already written in the source field, so nobody has to type it; nothing is
    // downloaded until the user asks to look.
    readonly property string officialSource: "https://github.com/gsus67/swayshell-modulos"
    property var installed: []
    // The modules found in a source: {modules, truncated, source, commit}. null until the user looks for some.
    property var found: null
    // The module under review (a candidate of `found`, or an installed one) and what is about to be done to it.
    property var chosen: null
    property bool reviewingInstalled: false
    property string foundSource: ""
    // The review is of a module that comes from exactly the official repository: no other spelling counts.
    readonly property bool officialReview: !reviewingInstalled && foundSource === officialSource
    property string selectedId: ""
    // The installed module whose review was asked for: what comes back has to be exactly that one.
    property string inspectingId: ""
    // The module being installed: once it is installed it is the one selected, so it can be authorized next.
    property string justInstalled: ""
    property string confirming: ""
    // The module an install or remove confirmation was asked for, and its name as shown in the question.
    property string confirmingId: ""
    property string confirmingLabel: ""
    // The SHA-256 of the content that was under review when an install was asked: the same content, not only the
    // same ID, is what gets installed.
    property string confirmingSha: ""
    // The missing programs of that module, as the CLI gave them: the only ones this window installs.
    property var confirmingPackages: []
    // What the operation under way installs once it succeeds ({id, names}), and what to say after installing.
    property var pendingPackages: null
    property string packagesNotice: ""
    // Only set while reviewing an installed module: enable it once it has been authorized.
    property bool enableAfter: false
    property string notice: ""
    property string detail: ""
    readonly property string controller: Quickshell.shellPath("../bin/swayshellctl")
    // The reading of the device permission step of the installed driver `permissionId` (swayshellctl module
    // udev-plan), shown instead of the lists, and the device whose rule is about to be installed or removed.
    property var permission: null
    property string permissionId: ""
    property var permissionTarget: null
    // What `module setup --check` says is missing for the selected module, or null, and the module whose setup
    // failed last (its button says to retry).
    property var setup: null
    property string setupFailedId: ""
    // The module just installed or enabled: its setup starts by itself once the check says what is missing.
    property string chainId: ""
    // Counts the times the window was closed: the answer of a scan or a review that was asked before is dropped.
    property int generation: 0
    readonly property bool listing: chosen === null && permission === null
    readonly property bool busy: runner.running || packager.running || stopper.running || lister.running
        || elevator.running
    readonly property var current: installed.find(entry => entry.id === selectedId) ?? null

    // No confirmation outlives its answer, and one for a module is dropped when another one is selected or reviewed.
    onConfirmingChanged: {
        if (confirming === "") {
            confirmingId = "";
            confirmingLabel = "";
            confirmingSha = "";
            confirmingPackages = [];
        }
    }
    onSelectedIdChanged: {
        if (confirming === "remove" && selectedId !== confirmingId)
            confirming = "";
        if ((confirming === "enable" || confirming === "packages") && selectedId !== confirmingId)
            confirming = "";
        if (selectedId !== chainId)
            chainId = "";
        setup = null;
        checkSetup();
    }
    onChosenChanged: {
        if (confirming === "install" && (chosen?.id !== confirmingId || chosen?.sha256 !== confirmingSha))
            confirming = "";
    }

    title: I18n.t("startmenu.module_manager")
    visible: false
    implicitWidth: Math.min(screen?.width * 0.9 || 700, Theme.menuWidth * 1.8)
    implicitHeight: Math.min(screen?.height * 0.85 || 610, Theme.menuRowHeight * 18)
    color: Theme.panelBackground

    function openOn(target: var): void {
        if (!visible)
            screen = target;
        visible = true;
        if (sourceField.text.trim() === "")
            sourceField.text = officialSource;
        if (!busy)
            reload();
    }

    function close(): void {
        visible = false;
        generation += 1;
        inspectingId = "";
        confirming = "";
        chosen = null;
        permission = null;
        permissionId = "";
        permissionTarget = null;
        enableAfter = false;
        found = null;
        setup = null;
        chainId = "";
        pendingPackages = null;
        packagesNotice = "";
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
        return unitCommand(args, true);
    }

    // The same user unit for the one call that asks pkexec for the helper: pkexec is setuid, so the unit
    // must not set NoNewPrivileges (it would stop the elevation); everything else is the same.
    function elevatedCommand(args: var): var {
        return unitCommand(args, false);
    }

    function sessionEnvironment(): var {
        return ["XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "WAYLAND_DISPLAY", "SWAYSOCK"]
            .map(name => [name, Quickshell.env(name)])
            .filter(pair => pair[1])
            .map(pair => "--setenv=" + pair[0] + "=" + pair[1]);
    }

    // The progress window and its installer, in a unit of their own that a shell reload does not stop. Not
    // confined (pkexec is setuid) and without a time limit: it must never be cut during a transaction. After
    // "--" goes the terminal used if that window does not start: none, so then nothing is installed.
    function packagesCommand(names: var): var {
        return ["/usr/bin/systemd-run", "--user", "--wait", "--quiet", "--collect", "--expand-environment=no",
            ...sessionEnvironment(), "--", "/usr/bin/python3", "-B", Quickshell.shellPath("core/task_runner.py"),
            "module_packages", I18n.selectedLanguage, "install", names.join(" "), "--", "/usr/bin/false"];
    }

    function unitCommand(args: var, confined: bool): var {
        const environment = sessionEnvironment();
        // A setup may wait for the password and install packages: it gets longer than the other calls.
        const limit = !confined && args[1] === "setup" ? "3600s" : "180s";
        return ["/usr/bin/systemd-run", "--user", "--wait", "--pipe", "--quiet", "--collect",
            "--expand-environment=no", ...(confined ? ["-p", "NoNewPrivileges=yes"] : []), "-p", "UMask=0077",
            // With --window there is also a person to wait for, after a clone that may be slow.
            "-p", args.includes("--window") ? "RuntimeMaxSec=240s" : "RuntimeMaxSec=" + limit, ...environment, "--",
            controller, ...args];
    }

    function run(operation: string, args: var): void {
        if (runner.running)
            return;
        notice = "";
        packagesNotice = "";
        detail = "";
        runner.operation = operation;
        runner.generation = generation;
        runner.permissionFor = operation === "udev_plan" ? permissionId : "";
        // The setup asks pkexec for the helper, so its unit must not set NoNewPrivileges either.
        runner.command = operation === "setup" ? unitCommand(args, false) : command(args);
        runner.running = true;
    }

    // Asks what the selected module still needs; it only reads files and elevates nothing.
    function checkSetup(): void {
        // Looked up here: the binding of the selected entry may still be the old one in onSelectedIdChanged.
        const entry = installed.find(item => item.id === selectedId) ?? null;
        // A disabled module is asked too: what enabling it installs is shown before the click.
        if (!visible || checker.running || !entry || entry.trusted !== true
                || !/^[a-z][a-z0-9-]{0,63}$/.test(entry.id ?? ""))
            return;
        checker.moduleId = entry.id;
        checker.command = command(["module", "setup", "--check", "--", entry.id]);
        checker.running = true;
    }

    // Starts what installing or enabling asked for. It is dropped, leaving the button, if the person moved to
    // another view or the device whose permission is missing is not connected. While busy it waits: the list is
    // read again and the check repeated.
    function chainSetup(): void {
        // Without its required programs nothing else is asked for: it waits for them, a retry included.
        if (chainId === "" || chainId !== current?.id || busy || current.status === "missing")
            return;
        chainId = "";
        if (listing && confirming === "" && setup && !(setup.permission === true && setup.connected !== true))
            finishSetup();
    }

    function enableModule(moduleId: string): void {
        runner.target = moduleId;
        run("enable", ["apply", "--enable=" + moduleId]);
    }

    // Does what is missing: by itself after installing or enabling, or from the button after a failure.
    function finishSetup(): void {
        if (busy || !setup || setup.id !== current?.id || !/^[a-z][a-z0-9-]{0,63}$/.test(setup.id ?? ""))
            return;
        setupFailedId = "";
        runner.target = setup.id;
        run("setup", ["module", "setup", "--", setup.id]);
    }

    // The text of what is missing, one line for each thing; with `preview`, before the module is enabled.
    function setupSummary(setup: var, preview: bool): string {
        if (!setup)
            return "";
        const lines = [I18n.t(preview ? "modules_manager.setup_preview" : "modules_manager.setup_pending")];
        if ((setup.packages ?? []).length > 0)
            lines.push(I18n.t("modules_manager.setup_packages", {packages: joined(setup.packages)}));
        if (setup.permission === true)
            lines.push(I18n.t("modules_manager.setup_permission"));
        if (setup.root === true) {
            lines.push(I18n.t("modules_manager.setup_helper"));
            lines.push(I18n.t("modules_manager.setup_password"));
        }
        lines.push(I18n.t("modules_manager.setup_service"));
        // Only the permission needs the device: with it in place the setup goes on without it.
        if (setup.permission === true && setup.connected !== true)
            lines.push(I18n.t("modules_manager.setup_disconnected"));
        return lines.join("\n");
    }

    // What the setup started is stopped first; the module is disabled even if that failed, and it is said.
    function disableModule(moduleId: string): void {
        chainId = "";
        runner.target = moduleId;
        runStop("setup_stop", "--remove");
    }

    // The stop orders have their own Process: the disable between them and they start each other on exit, so no
    // Process is ever started again from its own exit.
    function runStop(operation: string, flag: string): void {
        if (stopper.running)
            return;
        notice = "";
        detail = "";
        stopper.operation = operation;
        stopper.command = command(["module", "setup", flag, "--", runner.target]);
        stopper.running = true;
    }

    // The last JSON object or array printed: swayshellctl prints one per call (`list --json` prints an array).
    function parse(text: string): var {
        const line = text.split("\n").filter(candidate => candidate.startsWith("{") || candidate.startsWith("[")).pop();
        try {
            return line ? JSON.parse(line) : null;
        } catch (error) {
            return null;
        }
    }

    function look(): void {
        // Enter in the field is not disabled while busy, and the disable that follows a stop needs `runner` free.
        if (stopper.running)
            return;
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

    // Reads the device permission step of the selected driver (its script and .rules are only parsed).
    function openPermissions(): void {
        if (busy || !current || current.kind !== "driver" || !/^[a-z][a-z0-9-]{0,63}$/.test(current.id ?? ""))
            return;
        permissionId = current.id;
        readPermissions();
    }

    function readPermissions(): void {
        if (!/^[a-z][a-z0-9-]{0,63}$/.test(permissionId))
            return;
        run("udev_plan", ["module", "udev-plan", "--", permissionId]);
    }

    function leavePermissions(): void {
        permission = null;
        permissionId = "";
        permissionTarget = null;
        confirming = "";
    }

    // The user asks to install ("permit") or remove ("unpermit") the rule of one device of the reading.
    function askPermission(position: int, removing: bool): void {
        const device = permission?.devices?.[position];
        if (busy || !device)
            return;
        permissionTarget = device;
        confirming = removing ? "unpermit" : "permit";
    }

    // Installs or removes the rule of the device that was shown. The helper generates the rule itself from a
    // fixed template (the SHA-256 is only a consistency check) and refuses a device that is not connected or
    // that has a mass-storage interface, is a hub, has a HID keyboard interface, is a wireless controller or (for
    // hidraw) has a HID node below it that is not a plain USB one.
    function elevate(removing: bool): void {
        const device = permissionTarget;
        confirming = "";
        permissionTarget = null;
        if (busy || !device || permissionId === "")
            return;
        if (!/^(usb|hidraw|tty)$/.test(device.subsystem ?? "") || !/^[0-9a-f]{4}$/.test(device.vendor ?? "")
                || !/^[0-9a-f]{4}$/.test(device.product ?? "")
                || (!removing && !/^[0-9a-f]{64}$/.test(device.sha256 ?? ""))) {
            notice = "modules_manager.failed";
            return;
        }
        const args = ["module", "udev-apply", ...(removing ? ["--remove"] : []), "--subsystem=" + device.subsystem,
            "--vendor=" + device.vendor, "--product=" + device.product,
            ...(removing ? [] : ["--sha256=" + device.sha256])];
        notice = "";
        detail = "";
        elevator.removing = removing;
        elevator.command = elevatedCommand(args);
        elevator.running = true;
    }

    // Whatever the answer was (done, cancelled, failed or uncertain), the state is read again.
    function permissionDone(code: int, exitStatus: int, text: string, removing: bool): void {
        const data = parse(text);
        const done = code === 0 && exitStatus === 0 && data !== null && data.error === "";
        readPermissions();
        if (done) {
            notice = removing ? "modules_manager.permission_removed_ok" : "modules_manager.permission_ok";
            return;
        }
        notice = "modules_manager.failed";
        detail = data && typeof data.message === "string" ? plain(data.message, 240) : "";
    }

    // Asks to install ("install") or remove ("remove") `entry`; only that module is acted on if it is confirmed.
    function askModule(operation: string, entry: var): void {
        if (busy || !entry || !/^[a-z][a-z0-9-]{0,63}$/.test(entry.id ?? ""))
            return;
        confirmingId = entry.id;
        confirmingSha = operation === "install" ? String(entry.sha256 ?? "") : "";
        confirmingLabel = plain(entry.name ?? entry.id, 80) + " (" + plain(entry.id, 64) + ")";
        confirmingPackages = programs(entry);
        confirming = operation;
    }

    // The required programs an entry lacks. Only plain package names, which are shown whole.
    function programs(entry: var): var {
        return (entry?.toInstall ?? []).filter(name => /^[A-Za-z0-9_][A-Za-z0-9_.+-]{0,254}$/.test(name));
    }

    // The Yes to enabling or retrying: what the confirmation listed, for the module it named.
    function confirmPrograms(): void {
        const operation = confirming;
        const target = confirmingId;
        const names = confirmingPackages;
        confirming = "";
        if (busy || target === "" || target !== selectedId || !isInstalled(target))
            return;
        pendingPackages = {"id": target, "names": names};
        if (operation === "enable") {
            enableModule(target);
        } else {
            packager.success = current?.enabled === true ? "modules_manager.enabled_ok"
                : "modules_manager.installed_ok";
            installPackages();
        }
    }

    // The progress window shows how it goes and asks nothing; the system asks for the password if needed.
    function installPackages(): void {
        const wanted = pendingPackages;
        pendingPackages = null;
        if (!wanted || wanted.names.length === 0 || packager.running)
            return;
        notice = "";
        detail = "";
        packager.command = packagesCommand(wanted.names);
        packager.running = true;
    }

    // Removes the module the confirmation was asked for, or nothing if it is no longer the selected one.
    function confirmRemove(): void {
        const target = confirmingId;
        confirming = "";
        if (busy || target === "" || target !== selectedId || !isInstalled(target))
            return;
        run("remove", ["module", "remove", "--yes", "--", target]);
    }

    // Installs the reviewed content, authorized and enabled. For a module that is not official swayshellctl asks
    // first in a Yes/No window and installs nothing without a Yes. --no-overwrite refuses to replace a module.
    function confirm(): void {
        const operation = confirming;
        const target = confirmingId;
        const reviewed = confirmingSha;
        const names = confirmingPackages;
        confirming = "";
        // Both the ID and the content have to be the ones that were asked: a review that changed meanwhile is not.
        if (operation !== "install" || !chosen || chosen.id !== target || !/^[0-9a-f]{64}$/.test(reviewed)
                || chosen.sha256 !== reviewed)
            return;
        const args = ["module", "install", "--yes", "--no-overwrite", "--sha256=" + reviewed];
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
        args.push("--enable");
        if (!officialReview)
            args.push("--window");
        justInstalled = chosen.id;
        pendingPackages = {"id": chosen.id, "names": names};
        run("install", [...args, "--", foundSource]);
    }

    // Asks in the Yes/No window to authorize the installed module the user reviewed.
    function authorize(): void {
        if (busy || !chosen || !reviewingInstalled || !/^[0-9a-f]{64}$/.test(chosen.sha256 ?? "")
                || !/^[a-z][a-z0-9-]{0,63}$/.test(chosen.id ?? ""))
            return;
        runner.moduleId = chosen.id;
        runner.enableOnSuccess = enableAfter;
        // The Yes/No window lists them; only a module that gets enabled installs them.
        pendingPackages = enableAfter ? {"id": chosen.id, "names": programs(chosen)} : null;
        run("authorize", ["module", "trust", "--window", "--sha256=" + chosen.sha256, "--", chosen.id]);
    }

    function finish(operation: string, ok: bool, output: string, errors: string): void {
        // The person left meanwhile: an answer that arrives late must not bring back a view that was left (the
        // permission view with an empty ID, which would offer buttons that do nothing, or a review or a source).
        if (operation === "udev_plan" && (permissionId === "" || runner.permissionFor !== permissionId))
            return;
        if ((operation === "scan" || operation === "inspect") && runner.generation !== generation)
            return;
        if (operation === "udev_plan") {
            const plan = ok ? parse(output) : null;
            if (!plan || !Array.isArray(plan.devices) || !Array.isArray(plan.rejected)) {
                // The reading failed: the stale one is not kept, it could show a rule that is not there.
                permission = null;
                permissionId = "";
                notice = "modules_manager.permission_failed";
                detail = lastLine(errors);
                return;
            }
            permission = plan;
            return;
        }
        if (operation === "setup") {
            const answer = parse(output);
            if (ok && answer !== null && answer.error === "") {
                notice = "modules_manager.setup_ready";
            } else {
                setupFailedId = runner.target;
                notice = "modules_manager.setup_failed";
                detail = answer && typeof answer.message === "string" ? plain(answer.message, 240) : lastLine(errors);
            }
            reload();
            return;
        }
        if (operation === "authorize") {
            notice = ok ? "modules_manager.authorized_ok" : "modules_manager.authorize_failed";
            if (ok) {
                chosen = null;
                confirming = "";
                enableAfter = false;
                if (runner.enableOnSuccess) {
                    // The person answered Yes: only now it can be enabled. The runner has already exited.
                    enableModule(runner.moduleId);
                    notice = "modules_manager.authorized_ok";
                    return;
                }
            } else {
                pendingPackages = null;
                detail = lastLine(errors) || lastLine(output);
            }
            reload();
            return;
        }
        if (operation === "setup_stop") {
            runner.stopFailed = !ok;
            runner.stopDetail = ok ? "" : plain(parse(output)?.message ?? "", 240) || lastLine(errors);
            run("disable", ["apply", "--disable=" + runner.target]);
            return;
        }
        if (operation === "stop_check") {
            // Disabling tries the stop again: the warning stays only if something is still to be stopped.
            const pending = !ok || parse(output)?.stopPending !== false;
            notice = pending ? "modules_manager.disabled_stop_failed" : "modules_manager.disabled_ok";
            detail = pending ? runner.stopDetail : "";
            reload();
            return;
        }
        if (!ok) {
            confirming = "";
            pendingPackages = null;
            packagesNotice = "";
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
        if (operation === "disable" && runner.stopFailed) {
            runStop("stop_check", "--check");
            return;
        }
        notice = {
            install: "modules_manager.installed_ok",
            enable: "modules_manager.enabled_ok",
            disable: "modules_manager.disabled_ok",
            remove: "modules_manager.removed_ok"
        }[operation] ?? "";
        if (operation === "install") {
            found = null;
            chosen = null;
            enableAfter = false;
            selectedId = justInstalled;
        } else if (operation === "remove") {
            selectedId = "";
        }
        // After the selection. A window closed meanwhile does not ask for the password when it is opened again.
        if ((operation === "install" || operation === "enable") && visible && runner.generation === generation) {
            chainId = operation === "install" ? justInstalled : runner.target;
            if (pendingPackages && pendingPackages.id === chainId && pendingPackages.names.length > 0) {
                // Not said to be activated until its programs are there.
                packager.success = notice;
                installPackages();
            }
        }
        pendingPackages = null;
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
                window.packagesNotice = "";
                return;
            }
            window.installed = Object.values(data)
                .filter(entry => entry.external === true && typeof entry.id === "string")
                .sort((first, second) => first.id < second.id ? -1 : first.id > second.id ? 1 : 0);
            if (!window.installed.some(entry => entry.id === window.selectedId))
                window.selectedId = "";
            // A module that lacks programs is not shown: it is never said to be installed or activated.
            const missing = window.installed.find(entry => entry.id === window.selectedId)?.status === "missing";
            if (window.packagesNotice !== "")
                window.notice = missing ? "" : window.packagesNotice;
            else if (missing && (window.notice === "modules_manager.installed_ok"
                    || window.notice === "modules_manager.enabled_ok"))
                window.notice = "";
            window.packagesNotice = "";
            window.checkSetup();
        }
    }

    // The exit code says whether the installation and the apply after it went well; the list, read again, says
    // whether the programs are there.
    Process {
        id: packager
        property string success: ""
        stdinEnabled: false
        onExited: (code, exitStatus) => {
            if (code !== 0 || exitStatus !== 0) {
                window.packagesNotice = "";
                window.notice = "modules_manager.failed";
            } else {
                window.packagesNotice = packager.success;
            }
            window.reload();
        }
    }

    Process {
        id: checker
        property string moduleId: ""
        stdinEnabled: false
        stdout: StdioCollector { id: checked }
        onExited: (code, exitStatus) => {
            // The selection moved on while it ran: that module is asked for instead.
            if (window.current?.id !== checker.moduleId) {
                window.checkSetup();
                return;
            }
            const data = code === 0 && exitStatus === 0 ? window.parse(checked.text) : null;
            window.setup = data && data.id === checker.moduleId && data.supported === true && data.done !== true
                ? data : null;
            window.chainSetup();
        }
    }

    Process {
        id: runner
        property string operation: ""
        // The window generation and the driver whose permissions were read when the call started.
        property int generation: 0
        property string permissionFor: ""
        // The module being enabled, set up or stopped.
        property string target: ""
        // Whether the stop that preceded the last disable failed.
        property bool stopFailed: false
        property string stopDetail: ""
        // The module being authorized and whether to enable it afterwards.
        property string moduleId: ""
        property bool enableOnSuccess: false
        stdinEnabled: false
        stdout: StdioCollector { id: output }
        stderr: StdioCollector { id: errors }
        onExited: (code, exitStatus) => window.finish(runner.operation, code === 0 && exitStatus === 0,
            output.text, errors.text)
    }

    // Stops what the setup started, and asks again after a failed stop.
    Process {
        id: stopper
        property string operation: ""
        stdinEnabled: false
        stdout: StdioCollector { id: stopped }
        stderr: StdioCollector { id: stopErrors }
        onExited: (code, exitStatus) => window.finish(stopper.operation, code === 0 && exitStatus === 0,
            stopped.text, stopErrors.text)
    }

    // The one call that elevates: `swayshellctl module udev-apply` asks pkexec for the helper. It starts only
    // when the user confirmed a rule that the window showed.
    Process {
        id: elevator
        property bool removing: false
        stdinEnabled: false
        stdout: StdioCollector { id: elevated }
        onExited: (code, exitStatus) => window.permissionDone(code, exitStatus, elevated.text, elevator.removing)
    }

    Item {
        anchors.fill: parent

        Shortcut {
            sequence: "Escape"
            enabled: window.visible
            onActivated: {
                if (window.confirming !== "")
                    window.confirming = "";
                else if (elevator.running)
                    return;
                else if (window.permission)
                    window.leavePermissions();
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
                visible: window.listing
                enabled: !window.busy
                spacing: Theme.spacing

                ThemedField {
                    id: sourceField
                    Layout.fillWidth: true
                    text: window.officialSource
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
                visible: window.listing && window.found === null
                text: I18n.t("modules_manager.source_hint")
                wrapMode: Text.Wrap
            }

            StatusText {
                Layout.fillWidth: true
                visible: window.listing && window.found !== null
                text: I18n.t(window.found && window.found.modules.length > 0
                    ? "modules_manager.found" : "modules_manager.nothing_found")
                color: Theme.text
                wrapMode: Text.Wrap
            }

            ListView {
                id: candidates
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(count, 4) * Theme.menuDetailHeight
                visible: window.listing && count > 0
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
                visible: window.listing && window.found?.truncated === true
                text: I18n.t("modules_manager.truncated")
                color: Theme.warning
                wrapMode: Text.Wrap
            }

            StatusText {
                Layout.fillWidth: true
                visible: window.listing
                text: I18n.t(window.installed.length > 0 ? "modules_manager.installed"
                    : "modules_manager.none_installed")
                color: Theme.text
                wrapMode: Text.Wrap
            }

            ListView {
                id: installedList
                Layout.fillWidth: true
                Layout.fillHeight: true
                visible: window.listing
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
                            : modelData.status === "missing" ? "modules_manager.state_missing"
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
                        visible: window.chosen?.setup?.supported !== true
                        text: I18n.t("modules_manager.system_step")
                        wrapMode: Text.Wrap
                    }

                    // A module with a setup recipe: what the same click also installs.
                    StatusText {
                        Layout.fillWidth: true
                        visible: window.chosen?.setup?.supported === true
                        text: window.setupSummary(window.chosen?.setup?.supported === true ? window.chosen.setup : null,
                                                  true)
                        color: Theme.text
                        wrapMode: Text.Wrap
                    }

                    StatusText {
                        Layout.fillWidth: true
                        text: I18n.t(window.officialReview ? "modules_manager.official_warning"
                                     : "modules_manager.trust_warning")
                        color: Theme.warning
                        wrapMode: Text.Wrap
                    }
                }
            }

            // The device permission step of a driver: what was read of the vendor's files (never run) and the
            // rule that this window would have installed, generated here, with its SHA-256.
            Flickable {
                id: permissionCard
                Layout.fillWidth: true
                Layout.fillHeight: true
                visible: window.permission !== null
                clip: true
                contentWidth: width
                contentHeight: permissionColumn.implicitHeight
                ScrollBar.vertical: ThemedScrollBar {}

                ColumnLayout {
                    id: permissionColumn
                    width: permissionCard.width
                    spacing: Theme.spacing

                    StatusText {
                        Layout.fillWidth: true
                        text: I18n.t("modules_manager.permission_title") + " (" + window.plain(window.permissionId, 64) + ")"
                        color: Theme.text
                        wrapMode: Text.Wrap
                    }

                    StatusText {
                        Layout.fillWidth: true
                        // A driver without the step has nothing to introduce: only the notice below is shown.
                        visible: window.permission?.available !== false
                        text: I18n.t("modules_manager.permission_intro")
                        wrapMode: Text.Wrap
                    }

                    StatusText {
                        Layout.fillWidth: true
                        visible: window.permission?.available === false
                        text: I18n.t("modules_manager.permission_unavailable")
                        color: Theme.warning
                        wrapMode: Text.Wrap
                    }

                    StatusText {
                        Layout.fillWidth: true
                        visible: (window.permission?.rejected?.length ?? 0) > 0
                        text: I18n.t("modules_manager.permission_rejected")
                        color: Theme.warning
                        wrapMode: Text.Wrap
                    }

                    Repeater {
                        model: window.permission?.rejected ?? []

                        StatusText {
                            required property var modelData
                            Layout.fillWidth: true
                            text: window.plain(modelData, 400)
                            color: Theme.warning
                            wrapMode: Text.Wrap
                        }
                    }

                    Field {
                        visible: !!window.permission?.script
                        label: I18n.t("modules_manager.permission_script")
                        value: window.plain(window.permission?.script?.name, 80) + "  SHA-256 "
                            + window.plain(window.permission?.script?.sha256, 64)
                    }

                    Repeater {
                        model: window.permission?.rules ?? []

                        Field {
                            required property var modelData
                            label: I18n.t("modules_manager.permission_rules")
                            value: window.plain(modelData.name, 80) + "  SHA-256 " + window.plain(modelData.sha256, 64)
                        }
                    }

                    Repeater {
                        model: window.permission?.devices ?? []

                        ColumnLayout {
                            id: deviceBlock
                            required property var modelData
                            required property int index
                            Layout.fillWidth: true
                            spacing: Theme.spacing

                            Field {
                                label: I18n.t("modules_manager.permission_device")
                                value: window.plain(deviceBlock.modelData.subsystem, 16) + " "
                                    + window.plain(deviceBlock.modelData.vendor, 4) + ":"
                                    + window.plain(deviceBlock.modelData.product, 4)
                            }

                            Field {
                                label: I18n.t("modules_manager.permission_identity")
                                value: window.plain(deviceBlock.modelData.identity, 400)
                            }

                            StatusText {
                                Layout.fillWidth: true
                                visible: window.plain(deviceBlock.modelData.blocked, 400) !== ""
                                text: window.plain(deviceBlock.modelData.blocked, 400)
                                color: Theme.warning
                                wrapMode: Text.Wrap
                            }

                            Field {
                                label: I18n.t("modules_manager.permission_rule")
                                // `plain` strips line breaks: each line of the rule is made plain on its own, so
                                // that what is reviewed is the whole text, line by line.
                                value: String(deviceBlock.modelData.rule ?? "").trim().split("\n")
                                    .map(line => window.plain(line, 400)).join("\n")
                            }

                            Field {
                                label: I18n.t("modules_manager.field_sha256")
                                value: window.plain(deviceBlock.modelData.sha256, 64)
                            }

                            Field {
                                label: I18n.t("modules_manager.permission_state")
                                // `installed` is null when the rule could not be read and "other" when the file has
                                // another text: neither is shown as absent, and both offer to remove it.
                                value: I18n.t(deviceBlock.modelData.installed === true
                                    ? "modules_manager.permission_in_place"
                                    : deviceBlock.modelData.installed === false
                                        ? "modules_manager.permission_not_in_place"
                                        : deviceBlock.modelData.installed === "other"
                                            // "Remove it to be able to install" is only true when the rule above can
                                            // be installed: connected and not refused (the same as the button).
                                            ? (deviceBlock.modelData.connected === true
                                                && window.plain(deviceBlock.modelData.blocked, 400) === ""
                                                ? "modules_manager.permission_other_text"
                                                : "modules_manager.permission_other_text_blocked")
                                            : "modules_manager.permission_state_unknown")
                            }

                            IconButton {
                                Layout.alignment: Qt.AlignRight
                                label: I18n.t(deviceBlock.modelData.installed !== false
                                    ? "modules_manager.permission_remove" : "modules_manager.permission_install")
                                // Installing needs the device connected (its identity is read) and not refused (not on
                                // the closed list, mass storage, hub, HID keyboard, wireless controller, foreign HID
                                // node). Removing is always possible, also when the state of the rule is unknown: it
                                // needs no connected device nor the closed list (it never widens access). The helper
                                // checks the installation again as root.
                                enabled: !window.busy && window.confirming === ""
                                    && (deviceBlock.modelData.installed !== false
                                        || (deviceBlock.modelData.connected === true
                                            && window.plain(deviceBlock.modelData.blocked, 400) === ""))
                                onClicked: window.askPermission(deviceBlock.index, deviceBlock.modelData.installed !== false)
                            }
                        }
                    }

                    StatusText {
                        Layout.fillWidth: true
                        text: I18n.t("modules_manager.permission_warning")
                        color: Theme.warning
                        wrapMode: Text.Wrap
                    }
                }
            }

            // What the selected module still needs, or what enabling it will install.
            StatusText {
                id: setupText
                Layout.fillWidth: true
                visible: window.confirming === "" && window.listing && window.setup !== null
                    && window.setup.id === window.current?.id && window.current?.trusted === true
                wrapMode: Text.Wrap
                color: window.current?.enabled === true ? Theme.warning : Theme.muted
                text: window.setupSummary(window.setup, window.current?.enabled !== true)
            }

            // The selected module lacks required programs: which ones, and installing them again.
            ScrollingText {
                id: missingText
                visible: window.confirming === "" && window.listing && window.current?.status === "missing"
                    && !packager.running
                color: Theme.warning
                text: I18n.t("modules_manager.packages_missing",
                    {packages: window.programs(window.current).join(", ")})
            }

            IconButton {
                Layout.alignment: Qt.AlignRight
                visible: missingText.visible && window.current?.trusted === true
                    && window.programs(window.current).length > 0
                label: I18n.t("modules_manager.packages_retry")
                enabled: !window.busy
                onClicked: window.askModule("packages", window.current)
            }

            // Only for a setup that did not start or did not finish by itself. Without the required programs
            // nothing else is asked for.
            IconButton {
                Layout.alignment: Qt.AlignRight
                visible: setupText.visible && window.current?.enabled === true && window.current?.status !== "missing"
                    && !(runner.running && runner.operation === "setup")
                label: I18n.t(window.setupFailedId === window.setup?.id ? "modules_manager.setup_retry"
                    : "modules_manager.setup_run")
                enabled: !window.busy
                onClicked: window.finishSetup()
            }

            ScrollingText {
                visible: text !== ""
                color: window.confirming !== "" || window.notice.endsWith("failed")
                    || window.notice === "modules_manager.source_invalid" ? Theme.warning : Theme.muted
                text: {
                    if (window.confirming !== "")
                        return I18n.t({
                            remove: "modules_manager.confirm_remove",
                            install: "modules_manager.confirm_install", enable: "modules_manager.confirm_enable",
                            packages: "modules_manager.confirm_packages",
                            permit: "modules_manager.confirm_permit", unpermit: "modules_manager.confirm_unpermit"
                        }[window.confirming] ?? "modules_manager.confirm_remove", {
                            module: window.confirmingLabel,
                            packages: window.confirmingPackages.join(", "),
                            device: window.plain(window.permissionTarget?.subsystem, 16) + " "
                                + window.plain(window.permissionTarget?.vendor, 4) + ":"
                                + window.plain(window.permissionTarget?.product, 4)
                        });
                    if (elevator.running)
                        return I18n.t("modules_manager.waiting_authorization");
                    if (packager.running)
                        return I18n.t("modules_manager.packages_working");
                    if (runner.running && runner.operation === "setup")
                        return I18n.t("modules_manager.setup_working");
                    const message = window.notice ? I18n.t(window.notice)
                        : window.busy ? I18n.t("settings.working") : "";
                    return window.detail ? message + " " + window.detail : message;
                }
            }

            ConfirmationButtons {
                Layout.alignment: Qt.AlignRight
                active: window.confirming !== ""
                canConfirm: !window.busy
                onCanceled: {
                    window.confirming = "";
                    window.permissionTarget = null;
                }
                onConfirmed: {
                    if (window.confirming === "permit" || window.confirming === "unpermit") {
                        window.elevate(window.confirming === "unpermit");
                    } else if (window.confirming === "remove") {
                        window.confirmRemove();
                    } else if (window.confirming === "enable" || window.confirming === "packages") {
                        window.confirmPrograms();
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
                        if (window.reviewingInstalled) {
                            window.authorize();
                        } else {
                            window.askModule("install", window.chosen);
                            // An official one that lacks programs waits for the Yes, which lists them. Otherwise
                            // no second question here: for one that is not official swayshellctl opens one.
                            if (!(window.officialReview && window.programs(window.chosen).length > 0))
                                window.confirm();
                        }
                    }
                }
            }

            // The device permission view's button.
            RowLayout {
                Layout.alignment: Qt.AlignRight
                visible: window.confirming === "" && window.permission !== null

                IconButton {
                    label: I18n.t("modules_manager.back")
                    enabled: !window.busy
                    onClicked: window.leavePermissions()
                }
            }

            // What can be done with the installed module that is selected.
            RowLayout {
                Layout.alignment: Qt.AlignRight
                visible: window.confirming === "" && window.listing && window.current !== null

                IconButton {
                    label: I18n.t("modules_manager.permissions")
                    visible: window.current?.kind === "driver"
                    enabled: !window.busy
                    onClicked: window.openPermissions()
                }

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
                        if (enabling && window.programs(window.current).length > 0)
                            window.askModule("enable", window.current);
                        else if (enabling)
                            window.enableModule(window.current.id);
                        else
                            window.disableModule(window.current.id);
                    }
                }

                IconButton {
                    label: I18n.t("modules_manager.remove")
                    enabled: !window.busy
                    onClicked: window.askModule("remove", window.current)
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

    // Text that may carry a long list of names: beyond a few rows it scrolls, so the buttons stay in view.
    component ScrollingText: Flickable {
        id: scroller
        property alias text: content.text
        property alias color: content.color
        Layout.fillWidth: true
        Layout.preferredHeight: Math.min(content.implicitHeight, Theme.menuRowHeight * 3)
        contentWidth: width
        contentHeight: content.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        activeFocusOnTab: contentHeight > height
        Accessible.role: Accessible.StaticText
        Accessible.name: Theme.plainText(content.text.replace(/\n/g, " "), 20000)
        Keys.onUpPressed: contentY = Math.max(0, contentY - Theme.menuRowHeight)
        Keys.onDownPressed: contentY = Math.max(0, Math.min(contentHeight - height, contentY + Theme.menuRowHeight))
        ScrollBar.vertical: ThemedScrollBar { id: scrollerBar }

        StatusText {
            id: content
            width: scroller.width - scrollerBar.gutterWidth
            wrapMode: Text.Wrap
            onTextChanged: scroller.contentY = 0
        }

        // The focus ring, over the visible part and not the scrolled text.
        Rectangle {
            parent: scroller
            anchors.fill: parent
            color: "transparent"
            border.width: scroller.activeFocus ? Theme.borderWidth : 0
            border.color: Theme.accent
        }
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
