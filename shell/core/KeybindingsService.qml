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
    readonly property bool busy: reader.busy || reloader.busy || loadingFile
    readonly property bool editable: managed && fileReadable && !busy
    readonly property var keyNames: ({button2: I18n.t("about.keys.middle_click")})
    readonly property string draft: draftCombo !== null ? Sway.displayCombo(draftCombo, keyNames)
        : typedText || Sway.displayDraft(draftModifiers, draftKey, keyNames)
    readonly property var draftCombo: typedText ? Sway.typedCombo(typedText, draftModifiers)
        : Sway.editedCombo(draftModifiers, draftKey)
    readonly property bool canConfirm: draftCombo !== null
    readonly property var restorePlan: editIndex >= 0 && bindings[editIndex]
        ? Sway.restoreOverride(overrides, bindings[editIndex], superPair) : null
    readonly property var superPair: Sway.startMenuPair(base, variables)
    // Bindings efectivos: los del config del usuario con las reasignaciones aplicadas.
    readonly property var bindings: Sway.applyOverrides(base, overrides, superPair)

    // Config del usuario tal como lo lee Sway (sin nuestras reasignaciones).
    property var base: []
    property var variables: ({})
    property var overrides: []
    property string fileText: ""
    property int editIndex: -1
    property var draftModifiers: []
    property string draftKey: ""
    property string typedText: ""
    property bool managed: false
    property bool fileReadable: false
    property bool loadingFile: false
    property bool waitingForReader: false
    property var pending: null
    property string messageKey: ""
    property var messageArgs: ({})
    property var pendingOverrides: []
    property string pendingText: ""

    function message(key: string, args: var): void {
        messageKey = key;
        messageArgs = args || ({});
    }

    function commandLabel(binding: var): string {
        const command = Sway.bindingTitle(binding, variables);
        const action = Sway.shortcutAction(command);
        return action ? I18n.t("startmenu.shortcut_" + action) : command;
    }

    function refresh(): void {
        if (busy) return;
        cancelEdit();
        managed = false;
        loadingFile = true;
        keysFile.reload();
        if (reader.checked)
            readConfig();
        else {
            waitingForReader = true;
            reader.check();
        }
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
        typedText = "";
        pending = null;
        message("");
    }

    function toggleModifier(modifier: string): void {
        if (editIndex >= 0) {
            draftModifiers = Sway.toggleModifier(draftModifiers, modifier);
        }
    }

    function selectKey(key: int): void {
        const symbol = Sway.keyFromQt(key);
        if (editIndex >= 0 && symbol !== null) {
            typedText = "";
            draftKey = symbol;
        }
    }

    // Una tecla no modificadora fija la tecla del borrador y añade los
    // modificadores del evento a los ya alternados: nunca los borra. Devuelve si
    // la captura aceptó la tecla; una rechazada no cambia el borrador.
    function captureKey(key: int, extraModifiers: var): bool {
        if (editIndex < 0 || Sway.keyFromQt(key) === null) return false;
        typedText = "";
        draftModifiers = Sway.mergeModifiers(draftModifiers, extraModifiers);
        selectKey(key);
        return true;
    }

    function removeLast(): void {
        if (typedText)
            typedText = "";
        else if (draftKey !== "")
            draftKey = "";
        else
            draftModifiers = draftModifiers.slice(0, -1);
    }

    function confirmEdit(): void {
        if (editIndex < 0 || !editable || !canConfirm) return;
        const combo = draftCombo;
        if (combo === bindings[editIndex].origin && restorePlan !== null) {
            restoreDefault();
            return;
        }
        const plan = Sway.planReassign(bindings, bindings[editIndex], combo, superPair);
        if (!plan.ok)
            return message(plan.error === "same" ? "about.keys.same" : "about.keys.invalid");
        if (plan.conflicts.length > 0) {
            editIndex = -1;
            pending = plan;
            return message("about.keys.conflict", {combo: Sway.displayCombo(combo, keyNames),
                command: commandLabel(plan.conflicts[0])});
        }
        saveOverrides(Sway.upsertOverride(overrides, plan, superPair));
    }

    function restoreDefault(): void {
        if (!editable || restorePlan === null) return;
        const plan = restorePlan;
        if (plan.conflicts.length > 0) {
            const combo = Sway.displayCombo(plan.conflicts[0].to, keyNames);
            editIndex = -1;
            pending = plan;
            message("about.keys.conflict", {combo, command: commandLabel(plan.conflicts[0])});
            return;
        }
        saveOverrides(plan.overrides);
    }

    function confirmPending(): void {
        if (pending === null || !editable) return;
        const plan = pending;
        pending = null;
        saveOverrides(plan.overrides ?? Sway.upsertOverride(overrides, plan, superPair));
    }

    function saveOverrides(next: var): void {
        pendingOverrides = next;
        pendingText = Sway.renderOverrides(base, pendingOverrides, superPair);
        editIndex = -1;
        message("about.keys.saving");
        // Escribir, validar, restaurar y recargar lo hace el helper en un proceso aparte, que sigue
        // aunque se cierre el panel. Con el MD5 del texto leído detecta que el archivo haya cambiado.
        // El texto nuevo va por stdin: como argumento se vería en /proc y tendría un tamaño máximo.
        if (!reloader.run(["-B", Quickshell.shellPath("core/save_keybindings.py"),
                           keysPath, Qt.md5(fileText), Qt.md5(pendingText)], pendingText))
            message("about.keys.write_failed");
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
    }

    LocalRunner {
        id: reader

        executable: "/usr/bin/python3"
        outputLimit: 1048576
        onCheckedChanged: if (checked && service.waitingForReader) service.readConfig()
        // The check decided nothing (too slow, or ended by a signal): say so instead of waiting for ever.
        onProbeEnded: if (service.waitingForReader) {
            service.waitingForReader = false;
            service.message("about.keys.unavailable");
        }
        onFinished: (code, data) => {
            if (code !== 0) return service.message("about.keys.unavailable");
            try {
                const result = JSON.parse(data);
                const parsed = Sway.parseConfig(result.config);
                service.base = parsed.bindings;
                service.variables = parsed.variables;
                service.managed = result.managed;
                if (!service.managed) service.message("about.keys.include_missing");
                else if (!service.fileReadable && !service.loadingFile) service.message("about.keys.file_unavailable");
            } catch (error) {
                service.message("about.keys.unavailable");
            }
        }
    }

    LocalRunner {
        id: reloader

        executable: "/usr/bin/python3"
        // Por encima de la suma de plazos del helper: candado, consultar, validar (las copias, con un
        // plazo común, y lo ya escrito) y recargar.
        timeoutMs: 60000
        onFinished: (code, data) => {
            const result = data.trim();
            if (code === 0) {
                service.fileText = service.pendingText;
                service.overrides = service.pendingOverrides;
                // Sin poder arrancar Sway para comprobar, el helper recarga igualmente y lo dice.
                service.message(result || "about.keys.saved");
                return;
            }
            // No aplicado: se muestra lo que haya quedado en el archivo.
            service.loadingFile = true;
            keysFile.reload();
            service.message(result === "sway.reload_failed" ? "about.keys.reload_failed"
                : result || "about.keys.unconfirmed");
        }
    }

}
