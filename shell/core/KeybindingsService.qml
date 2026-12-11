import QtQuick
import Quickshell
import Quickshell.Io
import qs.core
import "SwayKeys.js" as Sway

// Integración con Sway: lee el config activo, guarda las reasignaciones en keybindings.conf
// y recarga Sway. Toda la lógica de texto vive en SwayKeys.js (probada con node).
Item {
    id: service

    readonly property string configDir: (Quickshell.env("XDG_CONFIG_HOME") || "").startsWith("/")
        ? Quickshell.env("XDG_CONFIG_HOME") + "/swayshell"
        : (Quickshell.env("HOME") || "") + "/.config/swayshell"
    readonly property string keysPath: configDir + "/keybindings.conf"
    readonly property bool busy: reader.busy || reloader.busy || saving || loadingFile
    readonly property bool editable: managed && fileReadable && !busy
    readonly property string draft: Sway.displayDraft(draftModifiers, draftKey)
    readonly property bool canConfirm: Sway.editedCombo(draftModifiers, draftKey) !== null
    // Bindings efectivos: los del config del usuario con las reasignaciones aplicadas.
    readonly property var bindings: Sway.applyOverrides(base, overrides)

    // Config del usuario tal como lo lee Sway (sin nuestras reasignaciones).
    property var base: []
    property var variables: ({})
    property var overrides: []
    property string fileText: ""
    property int editIndex: -1
    property var draftModifiers: []
    property string draftKey: ""
    property bool managed: false
    property bool fileReadable: false
    property bool loadingFile: false
    property bool waitingForReader: false
    property var pending: null
    property string messageKey: ""
    property var messageArgs: ({})
    property bool saving: false
    property bool restoring: false
    property var pendingOverrides: []
    property string pendingText: ""
    // Estado anterior, para revertir si Sway rechaza la recarga.
    property var lastGood: []
    property string lastGoodText: ""

    function message(key: string, args: var): void {
        messageKey = key;
        messageArgs = args || ({});
    }

    function refresh(): void {
        if (busy) return;
        cancelEdit();
        managed = false;
        loadingFile = true;
        keysFile.reload();
        if (reader.checked)
            readConfig();
        else
            waitingForReader = true;
    }

    function readConfig(): void {
        waitingForReader = false;
        if (!reader.run([Quickshell.shellPath("modules/about/read_sway_config.py"), keysPath]))
            message("about.keys.unavailable");
    }

    function beginEdit(index: int): void {
        const binding = bindings[index];
        if (!editable || !binding || binding.code || !Sway.validMode(binding.mode)) return;
        cancelEdit();
        editIndex = index;
    }

    function cancelEdit(): void {
        editIndex = -1;
        draftModifiers = [];
        draftKey = "";
        pending = null;
        message("");
    }

    function toggleModifier(modifier: string): void {
        if (editIndex >= 0)
            draftModifiers = Sway.toggleModifier(draftModifiers, modifier);
    }

    function selectKey(key: int): void {
        const symbol = Sway.keyFromQt(key);
        if (editIndex >= 0 && symbol !== null)
            draftKey = symbol;
    }

    function removeLast(): void {
        if (draftKey !== "")
            draftKey = "";
        else
            draftModifiers = draftModifiers.slice(0, -1);
    }

    function confirmEdit(): void {
        if (editIndex < 0 || !editable || !canConfirm) return;
        const combo = Sway.editedCombo(draftModifiers, draftKey);
        const plan = Sway.planReassign(bindings, bindings[editIndex], combo);
        if (!plan.ok)
            return message(plan.error === "same" ? "about.keys.same" : "about.keys.invalid");
        if (plan.conflicts.length > 0) {
            editIndex = -1;
            pending = plan;
            return message("about.keys.conflict", {combo: Sway.displayCombo(combo),
                command: Sway.bindingTitle(plan.conflicts[0], variables)});
        }
        commit(plan);
    }

    function confirmPending(): void {
        if (pending === null || !editable) return;
        const plan = pending;
        pending = null;
        commit(plan);
    }

    function commit(plan: var): void {
        lastGood = overrides;
        lastGoodText = fileText;
        pendingOverrides = Sway.upsertOverride(overrides, plan);
        pendingText = Sway.renderOverrides(base, pendingOverrides);
        editIndex = -1;
        saving = true;
        message("about.keys.saving");
        keysFile.setText(pendingText);
    }

    function fail(key: string): void {
        saving = false;
        message(key);
    }

    // Vuelve al estado anterior cuando Sway no puede recargar el nuevo archivo.
    function restore(): void {
        restoring = true;
        overrides = lastGood;
        fileText = lastGoodText;
        message("about.keys.reload_failed");
        keysFile.setText(lastGoodText);
    }

    FileView {
        id: keysFile

        path: service.keysPath
        preload: true
        printErrors: false
        onLoaded: {
            service.loadingFile = false;
            service.fileReadable = true;
            service.fileText = text();
            service.overrides = Sway.parseOverrides(service.fileText);
        }
        onLoadFailed: {
            service.loadingFile = false;
            service.fileReadable = false;
            service.fileText = "";
            service.overrides = [];
        }
        onSaved: {
            if (service.restoring) {
                service.restoring = false;
                service.saving = false;
                return;
            }
            service.fileText = service.pendingText;
            service.overrides = service.pendingOverrides;
            if (!reloader.run(["reload"])) service.restore();
        }
        onSaveFailed: {
            if (service.restoring) service.restoring = false;
            service.fail("about.keys.write_failed");
        }
    }

    LocalRunner {
        id: reader

        executable: "/usr/bin/python3"
        outputLimit: 1048576
        onCheckedChanged: if (checked && service.waitingForReader) service.readConfig()
        onFinished: (code, data) => {
            if (code !== 0) return service.message("about.keys.unavailable");
            const result = JSON.parse(data);
            const parsed = Sway.parseConfig(result.config);
            service.base = parsed.bindings;
            service.variables = parsed.variables;
            service.managed = result.managed;
            if (!service.managed) service.message("about.keys.include_missing");
        }
    }

    LocalRunner {
        id: reloader

        executable: "/usr/bin/swaymsg"
        onFinished: code => {
            if (code === 0) {
                service.saving = false;
                service.message("about.keys.saved");
            } else {
                service.restore();
            }
        }
    }

}
