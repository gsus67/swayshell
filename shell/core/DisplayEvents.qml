import QtQuick
import Quickshell.I3
import qs.core

// Eventos de Sway para los módulos Pantallas y Teclado (los módulos no pueden importar Quickshell).
// Solo se suscribe: no ejecuta ni consulta nada.
Item {
    id: root

    // Distribución de teclado activa según el último cambio anunciado; vacía hasta entonces.
    property string layout: ""
    signal changed()

    I3IpcListener {
        subscriptions: ["output", "input"]
        onIpcEvent: event => {
            // El socket también entrega respuestas, como la de la suscripción: no son cambios.
            if (event.type !== "output" && event.type !== "input")
                return;
            let data;
            try {
                data = JSON.parse(event.data);
            } catch (error) {
                return;
            }
            // Al cambiar el mapa de teclado, Sway anuncia `xkb_keymap` en lugar de `xkb_layout`.
            const name = data?.input?.xkb_active_layout_name;
            if ((data?.change === "xkb_layout" || data?.change === "xkb_keymap") && typeof name === "string")
                root.layout = Theme.plainText(name, 80);
            root.changed();
        }
    }
}
