import QtQuick
import Quickshell
import Quickshell.Io

// Lanza un script Python empaquetado con el shell y recoge su salida estándar.
// Los módulos no pueden importar Quickshell; este adaptador lo hace por ellos.
Item {
    id: root
    property string script: ""
    property var arguments: []
    property alias running: process.running
    readonly property string text: collector.text
    signal exited(int code)

    // Lanza el script sin esperar su salida; sobrevive a la destrucción del módulo.
    function startDetached(): void {
        Quickshell.execDetached(process.command);
    }

    // Detiene el hijo propio; el lanzado con startDetached es independiente.
    Component.onDestruction: process.running = false

    Process {
        id: process
        command: ["/usr/bin/python3", "-B", Quickshell.shellPath(root.script), ...root.arguments]
        stdinEnabled: false
        stdout: StdioCollector { id: collector }
        // Una muerte por señal se notifica siempre como -1: el número de señal
        // se confundía con un código de salida normal.
        onExited: (code, status) => root.exited(status === 0 ? code : -1)
    }
}
