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

    Process {
        id: process
        command: ["/usr/bin/python3", "-B", Quickshell.shellPath(root.script), ...root.arguments]
        stdout: StdioCollector { id: collector }
        onExited: code => root.exited(code)
    }
}
