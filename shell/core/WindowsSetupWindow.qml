pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.ui

// Instalar Windows sin terminal, abrirlo y cambiar después su memoria y sus núcleos.
FloatingWindow {
    id: window

    property var info: null
    property var chosen: ({})
    // "install", "open" o "apply" mientras dura el trabajo y hasta que se lee su resultado.
    property string operation: ""
    property string step: ""
    property string message: ""
    property bool finished: false
    property bool failed: false
    property bool settings: false
    property bool confirming: false
    readonly property bool busy: worker.running
    readonly property bool installed: info?.state === "installed"
    readonly property var steps: ({
        install: ["packages", "check", "password", "disk", "download", "create", "open"],
        open: ["packages", "check", "start", "open"],
        apply: ["check", "download", "stop", "create", "open"]
    })[operation] ?? []
    readonly property var names: settings ? ["ram", "cpu"] : ["ram", "cpu", "disk"]

    title: I18n.t("windows_setup.title")
    visible: false
    implicitWidth: Math.min(screen?.width * 0.9 || 600, Theme.menuWidth * 1.8)
    implicitHeight: Math.min(screen?.height * 0.85 || 610, Theme.menuRowHeight * 18)
    color: Theme.panelBackground

    function openOn(target: var): void {
        if (!visible)
            screen = target;
        visible = true;
        // Con un trabajo en marcha se muestra su progreso tal como está.
        if (!busy)
            reload();
    }

    function close(): void {
        visible = false;
        confirming = false;
    }

    function reload(): void {
        info = null;
        operation = "";
        settings = false;
        confirming = false;
        run(["status"]);
    }

    function run(args: var): void {
        if (busy)
            return;
        step = "";
        message = "";
        finished = false;
        failed = false;
        worker.arguments = args;
        worker.running = true;
    }

    function start(name: string, values: var): void {
        if (busy)
            return;
        confirming = false;
        settings = false;
        operation = name;
        run([name, ...values]);
    }

    function values(keys: var): var {
        return keys.map(key => String(chosen[key]));
    }

    function choose(key: string, value: int): void {
        chosen = Object.assign({}, chosen, {[key]: value});
    }

    function receive(line: string): void {
        let data;
        try {
            data = JSON.parse(line);
        } catch (error) {
            return;
        }
        if (data.state) {
            info = data;
            const picked = {};
            for (const key in data.resources ?? {})
                picked[key] = data.resources[key].value;
            chosen = picked;
        } else if (data.step) {
            step = data.step;
        } else if (data.done !== undefined) {
            finished = true;
            failed = !data.done;
            message = data.message ?? "";
        }
    }

    function stepMark(index: int): string {
        const current = steps.indexOf(step);
        if (finished && !failed || index < current)
            return "✓";
        if (index === current)
            return failed ? "✗" : "▶";
        return "·";
    }

    Process {
        id: worker
        property var arguments: []
        // Una unidad propia: el shell no puede pedir permisos de administrador ni escribir fuera de lo suyo.
        readonly property var session: ["WAYLAND_DISPLAY", "SWAYSOCK", "DISPLAY", "XAUTHORITY",
            "XDG_CURRENT_DESKTOP", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME",
            "XDG_CACHE_HOME"]
            .map(name => [name, Quickshell.env(name)])
            .filter(pair => pair[1])
            .map(pair => "--setenv=" + pair.join("="))
        command: ["/usr/bin/systemd-run", "--user", "--quiet", "--pipe", "--wait", "--collect",
            "--expand-environment=no", ...session, "--", "/usr/bin/python3", "-B",
            Quickshell.shellPath("modules/startmenu/windows_setup.py"), I18n.selectedLanguage, ...arguments]
        stdout: SplitParser { onRead: line => window.receive(line) }
        onExited: (code, exitStatus) => {
            // Sin resultado (la unidad no arrancó o se cortó) es un fallo, también al consultar.
            if (!window.finished && (worker.arguments[0] !== "status" || window.info === null)) {
                window.finished = true;
                window.failed = true;
            }
        }
    }

    Item {
        anchors.fill: parent

        Shortcut {
            sequence: "Escape"
            enabled: window.visible
            onActivated: {
                if (window.confirming)
                    window.confirming = false;
                else if (window.settings)
                    window.settings = false;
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
                    wrapMode: Text.NoWrap
                }

                IconButton {
                    visible: window.installed && window.operation === ""
                    label: "⚙"
                    description: I18n.t("windows_setup.settings")
                    highlighted: window.settings
                    onClicked: {
                        window.settings = !window.settings;
                        window.confirming = false;
                    }
                }

                IconButton {
                    label: "×"
                    description: I18n.t("common.close_window")
                    onClicked: window.close()
                }
            }

            ScrollView {
                id: scroll
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                contentWidth: availableWidth

                ColumnLayout {
                    width: scroll.availableWidth
                    spacing: Theme.spacing

                    StatusText {
                        visible: window.info === null && window.operation === ""
                        text: I18n.t(window.failed ? "windows_setup.failed" : "windows_setup.loading")
                    }

                    StatusText {
                        visible: window.operation === "" && window.info?.state === "blocked"
                        text: Theme.plainText(window.info?.message ?? "", 1024)
                        color: Theme.warning
                    }

                    StatusText {
                        visible: window.operation === "" && window.info?.state === "new"
                        text: I18n.t("windows_setup.intro")
                        color: Theme.text
                    }

                    StatusText {
                        visible: window.operation === "" && window.installed
                        text: I18n.t(window.settings ? "windows_setup.settings_warning" : "windows_setup.installed")
                        color: window.settings ? Theme.warning : Theme.text
                    }

                    Repeater {
                        model: window.operation === "" && window.info?.resources
                            && (window.info.state === "new" || window.settings) ? window.names : []

                        delegate: ColumnLayout {
                            id: resource
                            required property string modelData
                            readonly property var limits: window.info?.resources?.[modelData]
                            Layout.fillWidth: true
                            spacing: 0

                            StatusText {
                                text: I18n.t("windows_setup.field_" + resource.modelData, {
                                    value: window.chosen[resource.modelData] ?? 0,
                                    recommended: resource.limits?.recommended ?? 0
                                })
                                color: Theme.text
                            }

                            ThemedSlider {
                                Layout.fillWidth: true
                                enabled: !window.confirming
                                from: resource.limits?.min ?? 0
                                to: resource.limits?.max ?? 1
                                stepSize: 1
                                snapMode: Slider.SnapAlways
                                value: window.chosen[resource.modelData] ?? 0
                                Accessible.name: I18n.t("windows_setup.field_" + resource.modelData, {
                                    value: window.chosen[resource.modelData] ?? 0,
                                    recommended: resource.limits?.recommended ?? 0
                                })
                                onMoved: window.choose(resource.modelData, Math.round(value))
                            }
                        }
                    }

                    StatusText {
                        visible: window.operation === "" && window.info?.state === "new"
                        text: Theme.plainText(window.info?.notice ?? "", 1024)
                    }

                    StatusText {
                        visible: window.operation === "" && window.info?.packages === true
                        text: I18n.t("windows_setup.packages_notice")
                    }

                    IconButton {
                        visible: window.operation === "" && window.info?.state === "new"
                        enabled: !window.busy
                        label: I18n.t("windows_setup.install")
                        highlighted: true
                        onClicked: window.start("install", window.values(["ram", "cpu", "disk"]))
                    }

                    IconButton {
                        visible: window.operation === "" && window.installed && !window.settings
                        enabled: !window.busy
                        label: I18n.t("windows_setup.open")
                        highlighted: true
                        onClicked: window.start("open", [])
                    }

                    IconButton {
                        visible: window.operation === "" && window.installed && window.settings && !window.confirming
                        enabled: !window.busy && (window.chosen.ram !== window.info?.resources?.ram?.value
                            || window.chosen.cpu !== window.info?.resources?.cpu?.value)
                        label: I18n.t("windows_setup.apply")
                        onClicked: window.confirming = true
                    }

                    ConfirmationButtons {
                        active: window.confirming
                        canConfirm: window.confirming && !window.busy
                        question: I18n.t("windows_setup.settings_warning")
                        onCanceled: window.confirming = false
                        onConfirmed: window.start("apply", window.values(["ram", "cpu"]))
                    }

                    Repeater {
                        model: window.steps

                        delegate: StatusText {
                            required property string modelData
                            required property int index
                            text: window.stepMark(index) + " " + I18n.t("windows_setup.step_" + modelData)
                            color: window.step === modelData ? Theme.text : Theme.muted
                        }
                    }

                    StatusText {
                        visible: window.operation !== "" && window.finished
                        text: I18n.t(window.failed ? "windows_setup.failed" : "windows_setup.success")
                        color: window.failed ? Theme.critical : Theme.text
                    }

                    StatusText {
                        visible: window.failed && window.message !== ""
                        text: Theme.plainText(window.message, 2048)
                    }

                    IconButton {
                        visible: window.operation !== "" && window.finished && !window.busy
                        label: I18n.t("windows_setup.back")
                        onClicked: window.reload()
                    }
                }
            }
        }
    }

    component StatusText: Text {
        Layout.fillWidth: true
        color: Theme.muted
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
    }
}
