pragma ComponentBehavior: Bound
import QtQuick
import qs.core

Item {
    id: service

    property var snapshot: ({ tunnels: [], active: null, connected: null })
    property string launchError: ""
    readonly property bool busy: reader.running || maintenance.launching
    // Una interfaz levantada no está conectada hasta que el otro extremo responde.
    readonly property string iconState: snapshot.connected === true ? "active"
        : snapshot.active === true ? "connecting"
        : snapshot.active === false ? "inactive" : "unknown"
    readonly property bool pending: snapshot.tunnels?.some(tunnel => tunnel.active && !tunnel.connected) ?? false
    property int checks: 0
    readonly property int maxChecks: 8
    property int fastInterval: 2000
    property int slowInterval: 15000
    property int requests: 0
    property int checkedRequest: 0

    function run(action: string, value = ""): void {
        if (busy)
            return;
        launchError = "";
        requests += 1;
        checks = 0;
        reader.arguments = action === "list" ? [action] : [action, value];
        reader.running = true;
    }

    function install(): void {
        if (!busy && snapshot.installable) {
            launchError = "";
            maintenance.run("install-component", "wireguard");
        }
    }

    MaintenanceService {
        id: maintenance
        probeOnStart: false
        data: ({ foot: service.snapshot.installable })
        onLaunchFinished: success => {
            if (!success)
                service.launchError = "startmenu.terminal_failed";
        }
    }

    ScriptProcess {
        id: reader
        script: "../lib/swayshell/vpn.py"
        onExited: code => {
            if (code === 0) {
                try {
                    service.snapshot = JSON.parse(reader.text);
                    return;
                } catch (error) {}
            }
            service.snapshot = { tunnels: [], active: null, connected: null, message: "vpn.list_failed" };
        }
    }

    // Sondeo acotado mientras un túnel activo siga sin respuesta: cinco comprobaciones seguidas,
    // tres espaciadas y se detiene. Cada acción del usuario (abrir el panel, Actualizar, conectar,
    // desconectar o importar) inicia una serie que termina aunque se cierre el panel.
    // Al arrancar no hay ninguna: sin una acción no se conoce ningún túnel.
    Timer {
        interval: service.checks < 5 ? service.fastInterval : service.slowInterval
        repeat: true
        running: service.checks < service.maxChecks && service.pending && !service.busy && !watcher.running
        onTriggered: {
            service.checks += 1;
            service.checkedRequest = service.requests;
            watcher.arguments = ["list"];
            watcher.running = true;
        }
    }

    // Aparte de reader para que la comprobación no bloquee los controles del panel.
    ScriptProcess {
        id: watcher
        script: "../lib/swayshell/vpn.py"
        onExited: code => {
            // Una petición posterior del usuario deja obsoleto este resultado.
            if (code !== 0 || service.checkedRequest !== service.requests)
                return;
            try {
                const next = JSON.parse(watcher.text);
                // El aviso de una acción fallida tiene prioridad sobre el de la comprobación.
                next.message = service.snapshot.message || next.message;
                // Sin cambios no se toca la lista: reasignarla la devolvería al principio.
                if (JSON.stringify(next) !== JSON.stringify(service.snapshot))
                    service.snapshot = next;
            } catch (error) {}
        }
    }
}
