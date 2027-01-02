pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import qs.core
import qs.ui
import "Brightness.js" as Brightness
import "Geometry.js" as Geometry

Item {
    id: panel
    required property var settings
    required property var screen
    required property var services

    readonly property var scales: [1, 1.2, 1.5, 2]
    property var outputs: []
    // Ya salió bien una lectura de las pantallas: antes, la lista vacía es «aún no se sabe», no «no hay».
    property bool outputsRead: false
    property string readError: ""
    property string writeError: ""
    readonly property string error: writeError || readError
    // Tras escribir, la vista no es fiable hasta la siguiente lectura que salga bien.
    property bool stale: false
    // Lectura pedida mientras otra seguía en curso (podría ser anterior a la escritura).
    property bool recheck: false
    // Cambio a la espera de confirmación: {name, make, model, serial, control} del monitor por el
    // que se pregunta y además `layout: true` en posición y giro, o {field: "mode"|"scale"|"vrr"|
    // "active", value, previous} en modo, escala, sincronización adaptable y encendido. `control` es
    // el objectName de quien lo pidió.
    property var pending: null
    // La fila de ajustes con la lista desplegada: el prefijo de sus opciones, o "".
    property string openRow: ""
    onChosenChanged: openRow = ""
    // Los monitores que han respondido que no admiten la sincronización adaptable: [{name, make,
    // model, serial}]. Solo se sabe tras probarla: no se sondea al abrir. Se vacía al reiniciar la
    // shell y se quita el monitor que deja de estar conectado: al volver a conectarlo se prueba otra vez.
    property var vrrRefused: []
    // Otro monitor ha pasado por el conector del cambio pendiente con su orden en marcha: aunque
    // vuelva el anterior, no se pregunta y se deshace al acabar la orden.
    property bool displaced: false
    onPendingChanged: if (pending === null) displaced = false
    // Lo último confirmado, mientras pueda no ser lo aplicado: [{name, make, model, serial, x, y,
    // transform}] de las pantallas encendidas, más `mode`, `scale` y `vrr` en las que se han
    // cambiado, y `active` en la que se ha encendido o apagado (con false, solo eso: se volverá a
    // apagar), o null. Al recuperar una escena (sceneSnapshot) es todo lo que hay: cada pantalla,
    // apagadas incluidas (solo con `active: false`), y en las encendidas `active`, más `x`, `y`,
    // `transform`, `mode`, `scale` y `vrr` de los que se conocen. Se vacía al conservar un cambio o
    // cuando deja de haber algo que reponer. Siempre se reasigna.
    property var confirmed: null
    // Entradas de lo confirmado que aún no se pueden reponer: las de monitores ausentes de su
    // conector y el modo que uno presente ya no anuncia. Siempre se reasigna.
    property var owed: []
    // Lo que se puede reponer; el resto de cada entrada dice de qué monitor es.
    readonly property var settingKeys: ["active", "x", "y", "transform", "mode", "scale", "vrr"]
    // Deuda de modo de una pantalla presente que no lo anuncia: mientras quede, no se guarda.
    readonly property var held: owed.find(entry => panel.lost(entry)) ?? null
    // La deuda de la que se avisa: durante una confirmación manda la pregunta.
    readonly property var warned: pending === null ? held : null
    // Otra pantalla retiene el guardado: la pregunta no puede prometerlo.
    readonly property bool withheld: pending !== null
        && owed.some(entry => !panel.sameMonitor(entry, pending) && panel.lost(entry))
    // Reintento pedido y aún sin releer: su botón sigue a la vista, y con él el foco.
    property bool retrying: false
    // Guardado en marcha: si el panel se cierra, hay que relanzarlo.
    property bool saving: false
    // Guardado aceptado que espera a que se pueda reponer lo confirmado.
    property bool unsaved: false
    // Avisos del último guardado.
    property var notices: []
    readonly property bool arrangeable: outputs.filter(output => output.active).length > 1
    // El monitor cuyos ajustes se muestran: el último elegido, o el primero encendido. Mientras se
    // pregunta por un cambio, el de la pregunta; si ese monitor se desconectó, el panel no se queda
    // sin ajustes ni sin teclado: vale el elegido hasta que vuelva.
    property string selectedName: ""
    readonly property string chosen: pending !== null && outputs.some(output => output.name === pending.name) ? pending.name
        : outputs.some(output => output.name === selectedName) ? selectedName
        : (outputs.find(output => output.active) ?? outputs[0])?.name ?? ""
    // Los monitores encendidos con su sitio y tamaño lógicos, y el número con el que se les
    // identifica: su posición en la lista.
    readonly property var placed: outputs.map((output, index) => ({
        name: output.name, make: output.make, model: output.model, serial: output.serial,
        number: index + 1, active: output.active, x: output.x, y: output.y,
        width: output.width, height: output.height
    })).filter(item => item.active && item.x !== null && item.width > 0 && item.height > 0)
    // Se están numerando las pantallas.
    property bool identifying: false
    // Brillo de las pantallas encendidas, {name, kind, state, percent, ref}. Se lee al abrir el panel
    // y solo cuando cambian las pantallas encendidas, no con cada aviso de Sway: DDC/CI es lento.
    property var brightness: []
    // La última lectura del brillo falló (no el monitor): no se culpa a los monitores de no tener control.
    property bool brightnessReadFailed: false
    // Último fallo al cambiar el brillo de cada monitor, {name: clave}: solo se muestra en el afectado.
    property var brightnessErrors: ({})
    // Pantallas encendidas con su identidad (conector, fabricante, modelo y serie): cambiar un monitor
    // por otro en el mismo conector también obliga a leer el brillo de nuevo.
    property string brightnessSeen: "[]"
    // Se pidió leer mientras se leía o se escribía: se lee otra vez al terminar.
    property bool brightnessAgain: false
    // Cambios pedidos y aún sin escribir: de cada monitor solo se guarda el último (Brightness.js).
    property var brightnessQueue: ({})
    // Un monitor desconectado deja de estar elegido: al volver no le quita el sitio al que se usa.
    onOutputsChanged: {
        if (!outputs.some(output => output.name === selectedName))
            selectedName = "";
        const seen = JSON.stringify(outputs.filter(output => output.active)
            .map(output => [output.name, output.make, output.model, output.serial]));
        if (seen !== brightnessSeen) {
            brightnessSeen = seen;
            brightnessErrors = {};
            readBrightness();
        }
    }
    readonly property int revertSeconds: 15
    property int revertLeft: 0
    readonly property bool confirming: pending !== null && !displaced && revertCountdown.running
    readonly property bool busy: writer.running || stale || pending !== null
    // La última lectura falló: lo que se tiene no vale y se ofrece leer otra vez.
    readonly property bool unread: stale && readError !== ""
    // Falló recolocar una pantalla que ya coincidía en lo demás: tampoco se guarda así.
    property bool misplaced: false
    readonly property bool unplaced: misplaced && confirmed !== null
    // Queda un cambio sin deshacer: solo se ofrece reintentarlo.
    readonly property bool unsettled: !busy && (unreverted() || unplaced)

    // Ancho de la columna de títulos de las filas.
    readonly property int labelWidth: Math.round(Theme.labelFontSize * 8)

    implicitWidth: Math.round(Theme.fieldWidth * 1.9) + 2 * Theme.spacing
    // Con varias pantallas no cabe: a partir de aquí se desplaza.
    implicitHeight: Math.min(Theme.scaled(520), contents.implicitHeight + 2 * Theme.spacing)

    // Los errores y avisos salen arriba del todo.
    onErrorChanged: if (error !== "" && pending === null) scroll.contentY = 0
    onNoticesChanged: if (notices.length > 0) scroll.contentY = 0

    // El último modo perdido del que se ha avisado: al cerrarse una pregunta vuelve el mismo
    // aviso, y eso no mueve la vista.
    property string announced: ""
    onHeldChanged: if (held === null) announced = ""
    onWarnedChanged: {
        if (warned === null)
            return;
        const warning = JSON.stringify([identity(warned), warned.mode]);
        if (warning !== announced)
            scroll.contentY = 0;
        announced = warning;
    }

    // Con el teclado, lo enfocado no puede quedar fuera de la vista.
    readonly property Item focusedItem: panel.Window.activeFocusItem
    onFocusedItemChanged: revealFocusLater.start()

    // Desplaza lo justo para que de `first` a `last` quede a la vista; si no cabe, manda el final.
    function reveal(first: var, last: var): void {
        const top = first.mapToItem(contents, 0, 0).y;
        const bottom = last.mapToItem(contents, 0, last.height).y;
        scroll.contentY = Math.max(0, Math.min(scroll.contentY, top), bottom - scroll.height);
    }

    // Tras releer: devuelve el teclado a donde estaba y lo deja a la vista. Se hace en el mismo
    // disparo sin demora, ya con los controles nuevos creados y los viejos ocultos.
    function revealFocus(): void {
        const mark = outsideMark;
        outsideMark = null;
        returnFocus(mark);
        for (let item = focusedItem; item; item = item.parent) {
            if (item === contents) {
                reveal(focusedItem, focusedItem);
                return;
            }
        }
    }

    function revealConfirmation(): void {
        for (let index = 0; index < rows.count; index++) {
            const row = rows.itemAt(index);
            if (row?.asking)
                row.showQuestion();
        }
    }

    // Al cerrarse la pregunta, el teclado vuelve al control que la abrió.
    function giveBackFocus(asked: var): void {
        for (let index = 0; index < rows.count; index++) {
            const row = rows.itemAt(index);
            if (row && sameMonitor(row.modelData, asked))
                row.giveBackFocus(asked.control, asked.scene ?? "");
        }
    }

    // El botón que recupera esa escena, si se ve.
    function sceneButton(name: string): var {
        return rows.controls(contents).find(control => control.objectName === "displayScene" && control.sceneOf === name);
    }

    // La pregunta de borrar esa escena, si se ve.
    function sceneConfirmation(name: string): var {
        for (let index = 0; index < sceneRows.count; index++) {
            const row = sceneRows.itemAt(index);
            if (row?.asking && row.modelData.name === name)
                return row.confirmation;
        }
        return null;
    }

    // El teclado está en un control del panel que se ve: un control oculto conserva el foco de Qt,
    // pero el teclado ya no está donde nadie lo ve.
    function focusInside(): bool {
        if (panel.Window.activeFocusItem && !panel.Window.activeFocusItem.visible)
            return false;
        for (let item = panel.Window.activeFocusItem; item; item = item.parent) {
            if (item === contents)
                return true;
        }
        return false;
    }

    // Lo enfocado ya no existe: el teclado pasa a la primera fila que quede.
    function focusRows(reason: int): void {
        let control = undefined;
        for (let index = 0; control === undefined && index < rows.count; index++)
            control = rows.controls(rows.itemAt(index))[0];
        (control ?? rows.controls(contents)[0] ?? panel).forceActiveFocus(reason);
    }

    // Dónde estaba el teclado antes de releer, si fuera de las filas de ajustes; lo consume revealFocus().
    property var outsideMark: null

    // Los controles con el teclado que no son de las filas de ajustes: el lienzo, el botón de
    // identificar, los de elegir monitor y los de las escenas. Al releer se recrean o se ocultan, y el
    // teclado puede quedarse en uno que ya no se ve. Devuelve {control, name, reason} o null.
    function outsideFocus(): var {
        const outside = ["displayCanvas", "displayIdentify", "displayChoose", "displayScene", "displaySceneDelete",
                         "displaySceneDeleteConfirmation", "displaySceneSave", "displaySceneName"];
        for (let item = panel.Window.activeFocusItem; item && item !== contents; item = item.parent) {
            if (outside.includes(item.objectName))
                return {control: item.objectName, name: controlName(item),
                        reason: item.focusReason ?? Qt.OtherFocusReason};
        }
        return null;
    }

    // A qué monitor o escena pertenece un control que se repite: el de la misma pantalla o escena.
    function controlName(item: var): string {
        return item.modelData?.name ?? item.sceneOf ?? "";
    }

    // Tras releer, el teclado vuelve al mismo control (el de la misma pantalla, si hay varios); si
    // ya no existe, a otro del mismo tipo y, si tampoco, a la primera fila.
    function returnFocus(mark: var): void {
        if (mark === null || focusInside())
            return;
        // La pregunta de borrar una escena es una fila de botones: el teclado vuelve a su «Cancelar»; si
        // la pregunta ya no está, al botón de borrar de esa escena.
        if (mark.control === "displaySceneDeleteConfirmation") {
            const confirmation = sceneConfirmation(mark.name);
            if (confirmation) {
                confirmation.cancelItem.forceActiveFocus(mark.reason);
                return;
            }
            mark = {control: "displaySceneDelete", name: mark.name, reason: mark.reason};
        }
        const found = rows.controls(contents).filter(control => control.objectName === mark.control);
        const control = found.find(candidate => controlName(candidate) === mark.name) ?? found[0];
        if (control)
            control.forceActiveFocus(mark.reason);
        else
            focusRows(mark.reason);
    }

    function errorKey(key: string): string {
        return key.startsWith("display.error_") ? key : "display.error_swaymsg";
    }

    function refresh(): void {
        if (probe.running)
            recheck = true;
        else
            probe.running = true;
    }

    function readBrightness(): void {
        // Una lectura junto a una escritura en el mismo bus las mezcla: la lectura espera a la escritura.
        if (brightnessProbe.running || brightnessWriter.running) {
            brightnessAgain = true;
            return;
        }
        brightnessAgain = false;
        brightnessProbe.running = true;
    }

    // Las escenas guardadas, [{name, missing, lit}] (`lit`: los monitores que dejan encendidos), y el
    // nombre que se está escribiendo.
    property var scenes: []
    property string sceneName: ""
    // La sección de escenas empieza plegada: no se lee nada hasta que se despliega.
    property bool scenesOpen: false
    // Se pidió leer las escenas mientras se leían: se leen otra vez al terminar.
    property bool scenesAgain: false
    // La última lectura de las escenas falló (clave de error): vacío y fallo no se confunden.
    property string scenesError: ""
    // Ya terminó una lectura de las escenas desde que se desplegó la sección: mientras corre la primera,
    // la lista vacía es «aún no se sabe», no «no hay ninguna».
    property bool scenesRead: false
    // Lo leído de las escenas (qué escenas tienen un monitor ausente, cuáles dejan encendidos) y la ancla de
    // sceneAnchor() dependen solo de qué monitores hay: conector, marca, modelo y serie, con los que el CLI
    // reconoce a cada uno y por los que pregunta el panel. Escala, posición, modo o encendido solo eligen
    // cuál de ellos es la ancla, no si existe. La clave de un conjunto de monitores son esas identidades
    // ordenadas; la del panel, vacía si aún no se han leído las pantallas (no se sabe qué hay).
    function monitorsKeyOf(list: var): string {
        return JSON.stringify(Array.from(list, item => JSON.stringify([item.name, item.make, item.model, item.serial])).sort());
    }
    readonly property string monitorsKey: outputsRead ? monitorsKeyOf(outputs) : ""
    // La clave de los monitores con los que el CLI calculó lo publicado en `scenes` (los devuelve junto a la
    // lista, saneados igual que los de `status`); vacía si la lectura falló o el CLI no pudo leer las pantallas.
    property string scenesMonitors: ""
    // La última lectura buena de las escenas no pudo leer las pantallas (`monitors` null): `missing` y `lit`
    // son null y es lo que se dice (display.scene_unknown_note), sin compararlo con los monitores del panel.
    property bool scenesBlind: false
    // Lo leído vale para los monitores de ahora: las escenas y las pantallas se leyeron y el CLI calculó la
    // lista con este mismo conjunto. No es una bandera que se apague y se encienda: se deriva de lo leído, así
    // que da igual en qué orden lleguen las lecturas (un monitor que se quita y se vuelve a poner, un evento
    // tardío) y guardar o borrar una escena no la toca. Sin eso no se ofrece recuperar una escena.
    readonly property bool scenesFresh: scenesRead && outputsRead && scenesMonitors !== ""
        && scenesMonitors === monitorsKey
    // Se dice por qué una escena no se puede recuperar (avisos bajo la fila): con lo leído fresco o, si no hay
    // forma de tenerlo porque no se pudieron leer las pantallas (el CLI, o el panel y aún no lo ha logrado),
    // «no se pudo comprobar». Mientras llega lo que falta (releer, o la respuesta de las pantallas) no se
    // dice nada, porque habría que corregirlo.
    readonly property bool scenesSaid: scenesFresh
        || (scenesRead && scenesError === "" && (scenesBlind || (!outputsRead && readError !== "")))
    // La escena por la que se pregunta, {kind: "delete" | "replace", name}, o null: borrar y guardar con
    // un nombre que ya existe piden confirmación. Lo segundo lo decide el CLI, no la lista (que puede
    // estar desfasada: otro proceso guarda o borra): se pregunta al recibir display.error_scene_exists,
    // que el CLI da según el archivo con el cerrojo tomado.
    property var sceneAsk: null

    function toggleScenes(): void {
        scenesOpen = !scenesOpen;
        sceneAsk = null;
        scenesRead = false;
        if (scenesOpen) {
            // Plegada no se relee nada: lo leído puede ser de otro conjunto de monitores y no vale
            // (scenesFresh) hasta que termine la lectura de ahora.
            readScenes();
        }
    }

    // Se leen al desplegar la sección, cuando una lectura de las pantallas deja lo leído de las escenas sin
    // valer para los monitores de ahora (revalidateScenes) y al guardar o borrar una.
    function readScenes(): void {
        if (sceneReader.running) {
            scenesAgain = true;
            return;
        }
        scenesAgain = false;
        sceneReader.running = true;
    }

    // Termina una lectura buena de las pantallas, con la sección abierta: si lo publicado de las escenas es de
    // otro conjunto de monitores (cambiaron; o se supo por primera vez cuáles hay; o el CLI no pudo leerlos) se
    // relee, y si hay una lectura en marcha se encadena otra, porque pudo lanzarse antes del cambio. Sin bucle:
    // solo una respuesta de pantallas lo pide, y cada una nace de un evento de Sway o de una orden del panel.
    // Si el conjunto es el mismo (escala, posición o modo no lo cambian) y no se está leyendo, no se hace nada.
    function revalidateScenes(): void {
        if (!scenesOpen || monitorsKey === "")
            return;
        if (!sceneReader.running && scenesMonitors === monitorsKey)
            return;
        readScenes();
    }

    // El CLI guarda los nombres en NFC: el mismo nombre compuesto o descompuesto es la misma escena.
    function sceneKey(name: string): string {
        return typeof name.normalize === "function" ? name.normalize("NFC") : name;
    }

    // El campo sigue con ese nombre (el CLI guarda en NFC y sin espacios en los extremos): una orden en
    // marcha o una respuesta que llega tarde no debe actuar sobre un nombre que ya no es el escrito.
    function sceneFieldIs(name: string): bool {
        return name !== "" && sceneKey(sceneName.trim()) === name;
    }

    // Guarda con el nombre escrito. Si ya existe, el CLI se niega (display.error_scene_exists) y es
    // entonces cuando se pregunta antes de sustituirla; no se decide con la lista, que puede estar
    // desfasada o sin leer.
    function saveScene(): void {
        const name = sceneKey(sceneName.trim());
        if (busy || unsettled || name === "")
            return;
        apply(["scene-save", name]);
    }

    function askDeleteScene(name: string): void {
        if (!busy)
            sceneAsk = {kind: "delete", name: name};
    }

    // Confirmada la pregunta: el nombre es el de la pregunta, no el que haya ahora en el campo.
    function confirmScene(): void {
        const asked = sceneAsk;
        sceneAsk = null;
        if (asked === null || busy || (asked.kind === "replace" && unsettled))
            return;
        apply(asked.kind === "delete" ? ["scene-delete", asked.name] : ["scene-save", asked.name, "replace"]);
    }

    // Lo que hay ahora en todas las pantallas, encendidas o apagadas: al deshacer vuelven las que
    // la escena apague y se apagan las que encienda.
    function sceneSnapshot(): var {
        return outputs.map(output => {
            const entry = identity(output);
            entry.active = output.active;
            if (!output.active)
                return entry;
            if (output.x !== null) {
                entry.x = output.x;
                entry.y = output.y;
            }
            if (output.transform)
                entry.transform = output.transform;
            if (output.mode !== "")
                entry.mode = output.mode;
            if (output.exact_scale >= 0.5 && output.exact_scale <= 4)
                entry.scale = output.exact_scale;
            if ((output.vrr ?? null) !== null)
                entry.vrr = output.vrr;
            return entry;
        });
    }

    // Un monitor que la escena deja encendido (el que la lista da por su conector de ahora y su marca,
    // modelo y serie), mejor si ya lo está: la pregunta de la cuenta atrás va por él y no por uno que
    // la escena apague. Sin la lista de los que deja encendidos (lectura fallida) no se sabe cuál.
    // `lit` puede ser null y, en la escena de un Repeater (modelData), una secuencia de QML: no es un
    // Array de JS (Array.isArray da false), por eso se comprueba que sea una lista y se copia.
    function sceneAnchor(scene: var): var {
        const lit = scene.lit;
        if (lit === null || lit === undefined || typeof lit.length !== "number" || typeof lit === "string")
            return undefined;
        const saved = Array.from(lit);
        const kept = outputs.filter(output => saved.some(entry => sameMonitor(output, entry)));
        return kept.find(output => output.active) ?? kept[0];
    }

    // Recupera una escena con la misma cuenta atrás y vuelta atrás que los demás cambios de la
    // disposición. El CLI comprueba que estén todos sus monitores y que quede alguno encendido.
    function applyScene(scene: var): void {
        const kept = sceneAnchor(scene);
        if (busy || unsettled || !scenesFresh || scene.missing !== false || kept === undefined)
            return;
        defer();
        confirmed = sceneSnapshot();
        pending = Object.assign(identity(kept), {control: "displayScene", scene: scene.name, layout: true});
        apply(["scene-apply", scene.name]);
    }

    function brightnessOf(output: var): var {
        return brightness.find(item => item.name === output.name) ?? null;
    }

    function setBrightness(item: var, percent: int): void {
        if (item === null || item.state !== "ok")
            return;
        brightnessQueue = Brightness.ask(brightnessQueue, item.name, percent);
        writeBrightness();
    }

    function writeBrightness(): void {
        // Una lectura anterior que termine después pisaría lo escrito: la escritura espera a la lectura.
        if (brightnessWriter.running || brightnessProbe.running)
            return;
        const next = Brightness.take(brightnessQueue, brightness);
        if (next.write !== null) {
            const {item, percent} = next.write;
            const errors = Object.assign({}, brightnessErrors);
            delete errors[item.name];
            brightnessErrors = errors;
            brightnessWriter.writing = {name: item.name, percent: percent};
            brightnessWriter.arguments = ["brightness-set", item.kind, item.ref, String(percent)];
            brightnessWriter.running = true;
        }
        // Después de anotar lo que se escribe: el control no vuelve ni un instante a lo leído.
        brightnessQueue = next.queue;
    }

    // El brillo que enseña el control: lo último pedido mientras no esté escrito y, si no, lo leído.
    function shownBrightness(reading: var): var {
        if (reading === null)
            return undefined;
        return Brightness.shown(brightnessQueue, brightnessWriter.writing, reading.name, reading.percent);
    }

    // Por qué un monitor no tiene el control activo (la herramienta que falta según su tipo).
    function brightnessNote(reading: var): string {
        if (reading === null) {
            if (brightnessProbe.running)
                return I18n.t("display.brightness_reading");
            return I18n.t(brightnessReadFailed ? "display.brightness_read_error" : "display.brightness_unsupported");
        }
        const tool = reading.kind === "backlight" ? "brightnessctl" : "ddcutil";
        return ({
            missing: I18n.t("display.brightness_missing", {tool: tool}),
            denied: I18n.t("display.brightness_denied"),
            no_bus: I18n.t("display.brightness_no_bus"),
            unsupported: I18n.t("display.brightness_unsupported"),
            error: I18n.t("display.brightness_read_error")
        })[reading.state] ?? "";
    }

    function apply(args: var): void {
        if (writer.running)
            return;
        // Si lo leído coincide con lo confirmado, no queda nada que reponer. Antes se aparta lo
        // de los monitores que ya no están: la lectura puede no haberse repasado aún. Salvo que
        // falte recolocar, aunque todo coincida: porque la orden es esa reposición con un guardado
        // esperando, o porque ya falló, sea cual sea la orden de ahora. Hasta que salga bien no
        // se olvida, por si falla o se cierra el panel entretanto.
        if (pending === null && !stale) {
            defer();
            if (!unreverted() && !misplaced && !(args[0] === "apply" && (saving || unsaved)))
                confirmed = null;
        }
        writeError = "";
        notices = [];
        writer.arguments = args;
        writer.running = true;
    }

    function spot(output: var): var {
        return confirmed?.find(entry => panel.sameMonitor(output, entry));
    }

    // De qué monitor es algo: el conector solo no basta.
    function identity(item: var): var {
        return {name: item.name, make: item.make, model: item.model, serial: item.serial};
    }

    // Marca y modelo para mostrarlos: Sway escribe «Unknown» cuando no los conoce y eso no se enseña.
    // Solo es texto de pantalla: la identidad con que se compara y se guarda no cambia.
    function deviceName(output: var): string {
        return [output.make, output.model].filter(part => part !== "" && part !== "Unknown").join(" ");
    }

    // Último argumento de una orden de una pantalla: qué monitor se mostraba.
    function shown(output: var): string {
        return JSON.stringify({make: output.make, model: output.model, serial: output.serial});
    }

    // `saved` es de este monitor y no de otro que ocupe ahora su conector.
    function sameMonitor(output: var, saved: var): bool {
        return output.name === saved.name
            && ["make", "model", "serial"].every(key => output[key] === saved[key]);
    }

    // Otro monitor en el conector por el que se pregunta: la pregunta se cierra sin guardar y se
    // deshace el cambio. Con la orden aún en marcha no se puede deshacer nada: se anota y se hace
    // en la lectura que la sigue, haya lo que haya entonces en el conector. No se descarta nada:
    // lo de cada monitor le espera hasta que vuelva.
    function checkAsked(): void {
        if (pending === null)
            return;
        if (!displaced && !outputs.some(output => output.name === pending.name && !sameMonitor(output, pending)))
            return;
        if (writer.running)
            displaced = true;
        else
            revert();
    }

    // Posiciones y giros a la vista.
    function snapshot(): var {
        return outputs.filter(output => output.active).map(output => {
            const entry = identity(output);
            if (output.x !== null) {
                entry.x = output.x;
                entry.y = output.y;
            }
            if (output.transform)
                entry.transform = output.transform;
            return entry;
        });
    }

    // El monitor de `entry` está en su conector: encendido, o apagado si lo confirmado dice que se
    // encienda o se apague (`active`).
    function present(entry: var): bool {
        return outputs.some(output => (output.active || entry.active !== undefined) && sameMonitor(output, entry));
    }

    // La pantalla está, pero ni usa ni anuncia el modo de `saved`: no se puede reponer.
    function lost(saved: var): bool {
        return saved.mode !== undefined && outputs.some(output => output.active && sameMonitor(output, saved)
            && output.mode !== saved.mode && !(output.modes ?? []).includes(saved.mode));
    }

    // Lo confirmado de un monitor que ya no está en su conector, y el modo que uno presente ya no
    // anuncia, se le debe hasta que se pueda reponer. Lo que ya se le debía manda: es lo último
    // confirmado.
    function defer(): void {
        const left = [];
        let debts = owed;
        for (const entry of confirmed ?? []) {
            let due = entry;
            if (present(entry)) {
                if (!lost(entry)) {
                    left.push(entry);
                    continue;
                }
                const rest = Object.assign({}, entry);
                delete rest.mode;
                left.push(rest);
                due = Object.assign(identity(entry), {mode: entry.mode});
            }
            const older = debts.find(other => panel.sameMonitor(other, entry));
            debts = debts.filter(other => other !== older).concat(Object.assign({}, due, older));
        }
        if (debts === owed)
            return;
        owed = debts;
        confirmed = left.length > 0 ? left : null;
    }

    // Lo que se debía a las pantallas que han vuelto pasa otra vez a lo confirmado, salvo el modo
    // que ya no anuncian.
    function recall(): bool {
        const back = [];
        const debts = [];
        for (const entry of owed) {
            if (!present(entry)) {
                debts.push(entry);
            } else if (lost(entry)) {
                const rest = Object.assign({}, entry);
                delete rest.mode;
                if (settingKeys.some(key => rest[key] !== undefined))
                    back.push(rest);
                debts.push(Object.assign(identity(entry), {mode: entry.mode}));
            } else {
                back.push(entry);
            }
        }
        if (back.length === 0)
            return false;
        const merged = back.map(entry => Object.assign({}, spot(entry), entry));
        owed = debts;
        confirmed = (confirmed ?? []).filter(entry => !back.some(other => other.name === entry.name)).concat(merged);
        return true;
    }

    // La orden que repone lo debido a las pantallas que han vuelto desde la última lectura, o null
    // si no ha vuelto ninguna. Con un guardado en marcha, lo que vuelve se recoloca aunque en lo
    // demás ya coincida, como al conservar un cambio.
    function restoreOwedBack(): var {
        defer();
        if (!recall())
            return null;
        const args = restoreArgs();
        if (args === null)
            confirmed = null;
        return args;
    }

    function saveNow(): void {
        // Un modo sin reponer no lo ha confirmado nadie: el guardado espera.
        unsaved = held !== null;
        if (unsaved)
            return;
        saving = true;
        apply(["save"]);
    }

    // Tras leer sin ningún cambio en curso: se aparta lo de las ausentes, se repone lo de las
    // que vuelven y, si ya no queda nada sin deshacer, se hace el guardado que esperaba.
    function settleDebts(): void {
        if (pending !== null || writer.running)
            return;
        defer();
        if (recall()) {
            // Con un guardado esperando, lo que vuelve se recoloca aunque en lo demás ya coincida,
            // también si otra pantalla lo retiene todavía: al soltarlo ya no se sabría de esta.
            const args = unreverted() || unsaved ? restoreArgs() : null;
            if (args !== null) {
                // Un `save` ya aplazado no se pierde: la reposición lo sigue haciendo.
                saving = saving || unsaved;
                apply(args);
                return;
            }
            if (unreverted())
                return;
            confirmed = null;
        }
        if (unsaved && !unplaced && !unreverted())
            saveNow();
    }

    function retry(): void {
        retrying = true;
        defer();
        recall();
        const args = restoreArgs();
        if (args !== null) {
            apply(args);
            return;
        }
        // No queda nada que se pueda reponer. Lo que no se ha podido deshacer no se guarda.
        if (unreverted())
            unsaved = false;
        confirmed = null;
        misplaced = false;
        if (unsaved && held === null)
            saveNow();
        else
            refresh();
    }

    // Solo se cambia el modo si el anterior se puede reponer: el CLI no acepta uno no anunciado.
    function revertible(output: var): bool {
        return (output.modes ?? []).includes(spot(output)?.mode ?? output.mode);
    }

    // Igual con la escala: el CLI solo admite de 0,5 a 4.
    function scaleRevertible(output: var): bool {
        const scale = spot(output)?.scale ?? output.exact_scale;
        return scale >= 0.5 && scale <= 4;
    }

    // Modo, escala o sincronización adaptable: se aplica y queda a la espera de confirmación.
    // `control` es el objectName del botón que lo pide, para devolverle el teclado.
    function change(output: var, field: string, value: var, args: var, control: string): void {
        if (unsettled)
            return;
        // La foto sustituye a lo confirmado: antes se aparta lo de los monitores que no están.
        defer();
        const next = snapshot();
        const entry = next.find(item => item.name === output.name);
        if (entry === undefined)
            return;
        entry[field] = field === "scale" ? output.exact_scale : field === "vrr" ? output.vrr : output.mode;
        confirmed = next;
        const previous = field === "scale" ? Math.round(entry.scale * 100) / 100 : entry[field];
        pending = Object.assign(identity(output), {control: control, field: field, value: value, previous: previous});
        apply(args.concat(shown(output)));
    }

    // El modo es uno de los que anuncia la pantalla, distinto del actual, y el actual se puede reponer.
    function setMode(output: var, mode: string, control: string): void {
        if (busy || !output.active || mode === "" || output.mode === "" || mode === output.mode
                || !(output.modes ?? []).includes(mode) || !revertible(output))
            return;
        change(output, "mode", mode, ["mode", output.name, mode], control);
    }

    function setScale(output: var, value: real): void {
        if (busy || !output.active || !scaleRevertible(output) || Math.abs(value - output.exact_scale) < 0.01)
            return;
        change(output, "scale", value, ["scale", output.name, String(value)], "displayScale" + value);
    }

    // Solo si la pantalla dice en qué estado tiene la sincronización adaptable: si no lo dice, no
    // la admite o no se sabe, y no se ordena nada.
    function setVrr(output: var, on: bool): void {
        if (busy || !output.active || (output.vrr ?? null) === null || output.vrr === on || vrrRefuses(output))
            return;
        change(output, "vrr", on, ["vrr", output.name, on ? "on" : "off"], "displayVrr");
    }

    // La sincronización adaptable de la pantalla se puede ordenar.
    function vrrAvailable(output: var): bool {
        return output.active && (output.vrr ?? null) !== null && !vrrRefuses(output);
    }

    // Esta pantalla ya respondió que no admite activarla.
    function vrrRefuses(output: var): bool {
        return vrrRefused.some(item => sameMonitor(output, item));
    }

    // Olvida los monitores que ya no están conectados. Solo reasigna si la lista cambia.
    function forgetRefused(): void {
        const kept = vrrRefused.filter(item => outputs.some(output => sameMonitor(output, item)));
        if (kept.length !== vrrRefused.length)
            vrrRefused = kept;
    }

    // Una pantalla encendida solo se apaga si queda otra encendida: el CLI lo comprueba también.
    function switchable(output: var): bool {
        return !output.active || outputs.filter(item => item.active).length > 1;
    }

    // Enciende o apaga el monitor, con cuenta atrás: sin imagen no se podría deshacer a mano. Lo
    // confirmado de uno apagado es lo que tenía, para encenderlo igual; de uno encendido, que se apague.
    function switchOutput(output: var): void {
        if (busy || unsettled || !switchable(output))
            return;
        const lighting = !output.active;
        defer();
        const next = snapshot();
        let entry = next.find(item => item.name === output.name);
        if (lighting) {
            entry = identity(output);
            next.push(entry);
        } else {
            if (entry === undefined)
                return;
            if (output.mode !== "")
                entry.mode = output.mode;
            if (output.exact_scale >= 0.5 && output.exact_scale <= 4)
                entry.scale = output.exact_scale;
            if ((output.vrr ?? null) !== null)
                entry.vrr = output.vrr;
        }
        entry.active = !lighting;
        confirmed = next;
        pending = Object.assign(identity(output), {control: "displayPower", field: "active", value: lighting,
            previous: !lighting});
        apply([lighting ? "enable" : "disable", output.name, shown(output)]);
    }

    // La parte de un modo antes de la «@»: la resolución. Un modo sin frecuencia es solo resolución.
    function sizeOf(mode: string): string {
        return String(mode).split("@")[0];
    }

    // La frecuencia de un modo sin la unidad, o "" si no la tiene.
    function rateOf(mode: string): string {
        const at = String(mode).indexOf("@");
        return at < 0 ? "" : String(mode).slice(at + 1).replace(/Hz$/, "");
    }

    // Las resoluciones que anuncia la pantalla, sin repetir y en el orden en que las anuncia.
    function sizes(output: var): var {
        return (output.modes ?? []).map(mode => sizeOf(mode)).filter((size, index, all) => all.indexOf(size) === index);
    }

    // Los modos de la resolución del actual, para elegir la frecuencia.
    function rates(output: var): var {
        return (output.modes ?? []).filter(mode => sizeOf(mode) === sizeOf(output.mode));
    }

    // Al cambiar de resolución se busca la misma frecuencia y, si no la hay, la primera anunciada.
    function setSize(output: var, size: string): void {
        const wanted = (output.modes ?? []).filter(mode => sizeOf(mode) === size);
        const mode = wanted.find(item => rateOf(item) === rateOf(output.mode)) ?? wanted[0];
        if (mode !== undefined)
            setMode(output, mode, "displayResolution" + size);
    }

    function angle(transform: var): string {
        const value = String(transform ?? "").replace("flipped-", "");
        return ["90", "180", "270"].includes(value) ? value : "0";
    }

    // El CLI calcula las posiciones de todas las pantallas encendidas tras el giro.
    function rotate(output: var, value: string): void {
        if (busy || unsettled || value === angle(output.transform))
            return;
        defer();
        confirmed = snapshot();
        pending = Object.assign(identity(output), {control: "displayAngle" + value, layout: true});
        apply(["rotate", output.name, value, shown(output)]);
    }

    // Lleva el monitor a (x, y) de la disposición lógica: con el ratón o con las flechas. El CLI
    // deja además toda la disposición sin huecos y desde 0 0 (sin coordenadas negativas): todo en
    // una orden y una confirmación, y al deshacerla vuelven todas las pantallas (`confirmed` las
    // recoge todas).
    function moveTo(output: var, x: int, y: int): void {
        if (busy || unsettled || !output.active || (x === output.x && y === output.y))
            return;
        defer();
        confirmed = snapshot();
        pending = Object.assign(identity(output), {control: "displayCanvas", layout: true});
        apply(["move", output.name, String(x), String(y), shown(output)]);
    }

    // Las flechas llevan el monitor elegido al siguiente sitio que encaja con los demás. Una
    // pantalla apagada no está en el lienzo: no tiene sitio que mover.
    function nudge(direction: string): void {
        const output = outputs.find(item => item.name === chosen);
        if (output === undefined || !placed.some(item => item.name === chosen))
            return;
        const spot = Geometry.step(placed, chosen, direction);
        if (spot !== null)
            moveTo(output, spot.x, spot.y);
    }

    // Orden que repone lo confirmado en las pantallas que sigan encendidas, o null.
    function restoreArgs(): var {
        const entries = [];
        for (const saved of confirmed ?? []) {
            // Un monitor apagado solo se repone si lo confirmado dice que se encienda o se apague.
            const output = outputs.find(item => (item.active || saved.active !== undefined)
                && panel.sameMonitor(item, saved));
            if (output === undefined)
                continue;
            // La identidad viaja con la orden: el conector puede tener ya otro monitor sin leer.
            const entry = identity(saved);
            for (const key of settingKeys) {
                // Un modo que la pantalla ya no anuncia haría rechazar la orden entera.
                if (saved[key] !== undefined && (key !== "mode" || (output.modes ?? []).includes(saved.mode)))
                    entry[key] = saved[key];
            }
            if (settingKeys.some(key => entry[key] !== undefined))
                entries.push(entry);
        }
        return entries.length > 0 ? ["apply", JSON.stringify(entries)] : null;
    }

    // La pantalla está encendida y su posición o giro no son los confirmados.
    function moved(output: var): bool {
        const saved = spot(output);
        return output.active && saved !== undefined
            && ((saved.x !== undefined && (output.x !== saved.x || output.y !== saved.y))
                || (saved.transform !== undefined && output.transform !== saved.transform));
    }

    // La pantalla no tiene el modo, la escala o la sincronización adaptable de `saved`.
    function otherSize(output: var, saved: var): bool {
        return (saved.mode !== undefined && output.mode !== saved.mode)
            || (saved.scale !== undefined && Math.abs(output.exact_scale - saved.scale) > 0.001)
            || (saved.vrr !== undefined && (output.vrr ?? null) !== null && output.vrr !== saved.vrr);
    }

    // El monitor está encendido o apagado al contrario de lo confirmado.
    function switched(output: var, saved: var): bool {
        return saved !== undefined && saved.active !== undefined && output.active !== saved.active;
    }

    // Hay alguna pantalla distinta de lo confirmado.
    function unreverted(): bool {
        return outputs.some(output => {
            const saved = spot(output);
            return moved(output) || switched(output, saved)
                || (output.active && saved !== undefined && otherSize(output, saved));
        });
    }

    function keep(): void {
        const asked = pending;
        if (asked !== null)
            giveBackFocus(asked);
        revertCountdown.stop();
        if (asked === null)
            return;
        // Lo que se ve queda confirmado: ningún cambio empieza con otro sin deshacer.
        confirmed = null;
        // Lo que se debía a la pantalla cambiada queda sustituido por lo que se acaba de conservar,
        // y la disposición nueva manda sobre los sitios que se debían a las demás.
        const debts = JSON.parse(JSON.stringify(owed.filter(entry => !sameMonitor(entry, asked))));
        for (const entry of debts) {
            delete entry.x;
            delete entry.y;
        }
        owed = debts;
        // La pregunta se cierra con la deuda ya al día: el aviso no llega a asomar en falso.
        pending = null;
        // Una pantalla que volvió durante la cuenta atrás se repone antes de guardar, aunque ya
        // coincida: su sitio se ha descartado y el CLI tiene que buscarle otro.
        recall();
        const args = restoreArgs();
        if (args === null) {
            saveNow();
            return;
        }
        saving = true;
        apply(args);
    }

    function revert(): void {
        const asked = pending;
        if (asked !== null)
            giveBackFocus(asked);
        revertCountdown.stop();
        pending = null;
        if (asked === null)
            return;
        defer();
        recall();
        const args = restoreArgs();
        // Sin nada que reponer no hay orden que acabe releyendo: se relee aquí, para que un
        // guardado que esperaba no se quede sin hacer.
        if (args !== null)
            apply(args);
        else
            refresh();
    }

    // La pregunta del cambio pendiente; sin prometer el guardado si otra pantalla lo retiene.
    function question(): string {
        // Al cerrarse, el texto puede recalcularse antes de que la fila deje de preguntar.
        if (pending === null)
            return "";
        const args = {scale: pending.value, mode: pending.value, previous: pending.previous, seconds: revertLeft,
            name: pending.name, state: I18n.t(pending.value === true ? "display.state_on" : "display.state_off")};
        // En la sincronización adaptable lo anterior es un booleano: se dice a qué estado se vuelve.
        if (pending.field === "vrr")
            args.previous = I18n.t(pending.previous === true ? "display.state_on" : "display.state_off");
        if (pending.layout)
            return withheld ? I18n.t("display.layout_keep_unsaved", args) : I18n.t("display.layout_keep", args);
        if (pending.field === "scale")
            return withheld ? I18n.t("display.scale_keep_unsaved", args) : I18n.t("display.scale_keep", args);
        if (pending.field === "vrr")
            return withheld ? I18n.t("display.vrr_keep_unsaved", args) : I18n.t("display.vrr_keep", args);
        if (pending.field === "active" && pending.value)
            return withheld ? I18n.t("display.enable_keep_unsaved", args) : I18n.t("display.enable_keep", args);
        if (pending.field === "active")
            return withheld ? I18n.t("display.disable_keep_unsaved", args) : I18n.t("display.disable_keep", args);
        return withheld ? I18n.t("display.mode_keep_unsaved", args) : I18n.t("display.mode_keep", args);
    }

    // El título de una fila: va a la izquierda de su control.
    component Caption: Text {
        width: panel.labelWidth
        height: Theme.rowHeight
        verticalAlignment: Text.AlignVCenter
        textFormat: Text.PlainText
        elide: Text.ElideRight
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
        Accessible.role: Accessible.StaticText
        Accessible.name: text
    }

    // El kernel ordena los modos con el preferido de la pantalla primero.
    function recommended(output: var): string {
        return output.modes?.[0] ?? "";
    }

    // El preferido suele anunciar una frecuencia baja: en Frecuencia se recomienda la más alta.
    function fastest(output: var): string {
        return rates(output).reduce((best, mode) => Number(rateOf(mode)) > Number(rateOf(best)) ? mode : best, "");
    }

    function marked(text: string, preferred: bool): string {
        return preferred ? I18n.t("display.recommended_value", {value: text}) : text;
    }

    // Una fila «etiqueta — valor»: sus opciones solo se despliegan al pulsarla, y solo una fila a la vez.
    component Setting: Column {
        id: setting
        required property string prefix
        required property string headerName
        required property string label
        required property string value
        // Con una sola opción no hay nada que elegir: la fila solo dice cuál es.
        property bool openable: true
        readonly property bool open: openable && panel.openRow === prefix
        default property alias options: list.data
        spacing: Math.round(Theme.spacing / 4)

        function toggle(reason: int): void {
            if (!openable)
                return;
            if (open) {
                close(reason);
                return;
            }
            panel.openRow = prefix;
            // La lista y las filas se colocan al pintar: se fuerza para enfocar ya la elegida.
            rows.layOut(contents);
            const found = rows.controls(list);
            (found.find(option => option.highlighted) ?? found[0])?.forceActiveFocus(reason);
        }

        function close(reason: int): void {
            header.forceActiveFocus(reason);
            panel.openRow = "";
        }

        // Desplaza la lista lo justo para que la opción enfocada quede a la vista.
        function follow(option: Item): void {
            viewport.contentY = Math.max(0, Math.min(viewport.contentY, option.y),
                                         option.y + option.height - viewport.height);
        }

        function step(forward: bool): void {
            panel.Window.activeFocusItem?.nextItemInFocusChain(forward)?.forceActiveFocus(Qt.TabFocusReason);
        }

        Keys.onUpPressed: step(false)
        Keys.onDownPressed: step(true)
        // Sin lista abierta, Esc sigue su camino y cierra el panel.
        Keys.onEscapePressed: event => {
            if (open)
                close(Qt.TabFocusReason);
            else
                event.accepted = false;
        }

        ListRow {
            id: header
            objectName: setting.headerName
            property string prefix: setting.prefix
            width: parent.width
            label: setting.label
            caption: false
            labelColor: Theme.muted
            detail: setting.value
            plainDetail: true
            detailIcon: setting.openable ? Icons.glyph(setting.open ? "chevron-up" : "chevron-down") : ""
            actionable: setting.openable
            focusHighlight: true
            activeFocusOnTab: setting.openable
            Accessible.role: setting.openable ? Accessible.Button : Accessible.StaticText
            Accessible.name: setting.label + ": " + setting.value
            accessibleDescription: setting.openable
                ? I18n.t(setting.open ? "display.list_expanded" : "display.list_collapsed") : ""
            Accessible.onPressAction: setting.toggle(Qt.TabFocusReason)

            function press(event: var): void {
                if (!event.isAutoRepeat)
                    setting.toggle(Qt.TabFocusReason);
            }

            Keys.onReturnPressed: event => press(event)
            Keys.onEnterPressed: event => press(event)
            Keys.onSpacePressed: event => press(event)

            TapHandler { onTapped: setting.toggle(Qt.MouseFocusReason) }
        }

        StableFlickable {
            id: viewport
            objectName: "displayOptions"
            width: parent.width
            // Media fila de más deja ver que la lista sigue.
            height: Math.min(list.implicitHeight, Math.round(Theme.rowHeight * 4.5))
            visible: setting.open
            contentHeight: list.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            clip: true
            ScrollBar.vertical: ThemedScrollBar { id: optionBar }

            Column {
                id: list
                x: Theme.spacing
                width: viewport.width - Theme.spacing - optionBar.gutterWidth
                spacing: Math.round(Theme.spacing / 4)
            }
        }
    }

    component Option: IconButton {
        id: option
        required property var owner
        width: parent?.width ?? 0
        elideLabel: true
        ignoreAutoRepeat: true
        checkable: true
        checked: highlighted
        groupChoice: true
        onActiveFocusChanged: if (activeFocus) owner.follow(option)
        onClicked: owner.close(Qt.TabFocusReason)
    }

    Component.onCompleted: refresh()
    // Al cerrar el panel se restaura todo cambio sin confirmar (cuenta atrás, restauración en
    // curso o fallida) y se termina de guardar lo confirmado: el escritor muere con el panel,
    // así que se lanza por separado. Si hay que hacer ambas cosas, en un solo proceso, que
    // guarda solo si la reposición sale bien. Puede que se cierre sin haber releído que falta
    // una pantalla o que en su conector hay otro monitor: por eso repone con `restore`, que la
    // omite, y no con `apply`, que rechazaría la orden entera.
    // El brillo aún sin escribir (también el de la escritura que se corta) se lanza igualmente
    // por separado, una orden por monitor.
    Component.onDestruction: {
        for (const write of Brightness.owed(brightnessQueue, brightnessWriter.writing, brightness)) {
            brightnessWriter.arguments = ["brightness-set", write.item.kind, write.item.ref, String(write.percent)];
            brightnessWriter.startDetached();
        }
        defer();
        recall();
        const restore = restoreArgs();
        const keeping = (saving || unsaved) && held === null;
        if (restore === null && !keeping)
            return;
        if (restore === null)
            reverter.arguments = ["save"];
        else
            reverter.arguments = [keeping ? "apply-save" : "restore", restore[1]];
        reverter.startDetached();
    }

    // Vuelve a leer cuando Sway anuncia un cambio de pantallas o de teclado.
    DisplayEvents {
        onChanged: panel.refresh()
    }

    Timer {
        id: revertCountdown
        interval: 1000
        repeat: true
        onTriggered: {
            panel.revertLeft -= 1;
            if (panel.revertLeft <= 0)
                panel.revert();
        }
    }

    // Un disparo que relee al terminar la lectura en curso; muere con el panel.
    Timer {
        id: recheckLater
        interval: 0
        onTriggered: panel.refresh()
    }

    // Lo que se deja para justo después de la orden en curso; muere con el panel.
    Timer {
        id: revealFocusLater
        interval: 0
        onTriggered: panel.revealFocus()
    }

    Timer {
        id: revealConfirmationLater
        interval: 0
        onTriggered: panel.revealConfirmation()
    }

    Timer {
        id: applyLater
        interval: 0
        property var args: []
        onTriggered: panel.apply(applyLater.args)
    }

    ScriptProcess {
        id: probe
        script: "modules/display/display_cli.py"
        arguments: ["status"]
        onExited: code => {
            const waiting = retryButton.activeFocus;
            // El botón sigue a la vista mientras se repasa lo leído: no se pierde el foco.
            if (waiting)
                panel.retrying = true;
            try {
                const result = JSON.parse(probe.text);
                if (code !== 0 || result.ok !== true)
                    throw new Error(result.error ?? "");
                // Sin cambios no se recrean las filas: un evento no debe quitar el foco.
                if (JSON.stringify(result.outputs) !== JSON.stringify(panel.outputs)) {
                    // Al reasignar se recrean o se ocultan controles: se anota dónde estaba el teclado.
                    panel.outsideMark = panel.outsideFocus();
                    panel.outputs = result.outputs;
                    // Un monitor que se desconecta se vuelve a probar al volver a conectarlo.
                    panel.forgetRefused();
                    if (panel.outsideMark !== null)
                        revealFocusLater.start();
                }
                panel.checkAsked();
                panel.outputsRead = true;
                panel.readError = "";
                // Qué escenas se pueden recuperar depende de qué monitores hay.
                panel.revalidateScenes();
            } catch (failure) {
                panel.readError = panel.errorKey(String(failure.message ?? ""));
            }
            if (panel.recheck) {
                panel.recheck = false;
                recheckLater.start();
            } else {
                // Una lectura fallida no sirve: lo que se tiene sigue siendo anterior a la orden.
                panel.stale = panel.readError !== "";
                if (!panel.stale)
                    panel.settleDebts();
                panel.retrying = false;
            }
            if (waiting && !retryButton.visible)
                panel.focusRows(Qt.OtherFocusReason);
        }
    }

    ScriptProcess {
        id: writer
        script: "modules/display/display_cli.py"
        onExited: code => {
            let ok = false;
            // El CLI no ha tenido nada que ordenar: la pantalla ya estaba como se pedía.
            let unchanged = false;
            // El CLI falló, pero la pantalla está como antes: no se envió nada o ya lo repuso.
            let restored = false;
            // Guardar una escena sin pedir sustituirla y el nombre ya existe (según el archivo, no la lista).
            let exists = false;
            // Y el campo sigue con ese nombre: solo entonces se pregunta si sustituirla. Si se escribió otro
            // mientras tanto no se guardó nada y la pregunta no sería por lo escrito: se muestra el aviso.
            let asks = false;
            const command = writer.arguments;
            try {
                const result = JSON.parse(writer.text);
                ok = code === 0 && result.ok === true;
                // La pantalla no admite la sincronización adaptable: no es un fallo ni hay nada que
                // confirmar (el CLI la ha dejado como estaba); se anota para no ofrecerla más mientras
                // el monitor siga conectado y la shell no se reinicie.
                const refused = ok && result.unsupported === true;
                unchanged = ok && (result.unchanged === true || refused);
                if (refused && panel.pending !== null && panel.pending.field === "vrr")
                    panel.vrrRefused = panel.vrrRefused.concat([panel.identity(panel.pending)]);
                restored = result.ok === false && typeof result.error === "string"
                    && result.error !== "display.error_restore";
                exists = !ok && command[0] === "scene-save" && command.length === 2
                    && result.error === "display.error_scene_exists";
                asks = exists && panel.sceneFieldIs(command[1]);
                if (!ok)
                    panel.writeError = asks ? "" : panel.errorKey(result.error ?? "");
                panel.notices = (result.warnings ?? []).filter(key => String(key).startsWith("display.warn_"));
            } catch (failure) {
                panel.writeError = panel.errorKey("");
            }
            // Una reposición previa a guardar: si sale bien, se guarda.
            const first = panel.saving && writer.arguments[0] === "apply";
            panel.saving = first && ok;
            if (first && !ok) {
                panel.misplaced = !panel.unreverted();
                panel.unsaved = true;
                panel.writeError = "display.error_unreverted";
            }
            // Escenas. Mientras la orden estaba en marcha se pudo escribir otro nombre: el campo se vacía
            // solo si sigue con el nombre guardado, y la pregunta de sustituir solo se hace por el nombre
            // que sigue escrito. Si la orden falla, la lista que se tenía pudo quedar desfasada: se relee.
            if (asks)
                panel.sceneAsk = {kind: "replace", name: command[1]};
            if (ok && command[0] === "scene-save" && panel.sceneFieldIs(command[1]))
                panel.sceneName = "";
            // También si falla cualquier orden de escenas (no existe, falta un monitor, el archivo cambió o no
            // se lee): lo que se tenía en la lista ya no es lo que hay, y el error mostrado no se toca.
            const sceneCommand = String(command[0]).startsWith("scene-");
            if (sceneCommand && (!ok || ["scene-save", "scene-delete"].includes(command[0])))
                panel.readScenes();
            // Reversión o reintento logrado: la pantalla ya está en lo confirmado y puede
            // hacerse el guardado que esperaba.
            if (ok && writer.arguments[0] === "apply") {
                // Lo de un monitor que se ha ido mientras tanto no consta como repuesto.
                panel.defer();
                panel.confirmed = null;
                panel.misplaced = false;
                if (panel.unsaved) {
                    panel.unsaved = false;
                    panel.saving = true;
                }
            }
            if (panel.pending !== null && !revertCountdown.running) {
                if (ok && !unchanged) {
                    panel.revertLeft = panel.revertSeconds;
                    revertCountdown.start();
                } else {
                    // Sin cambios, o con el fallo ya repuesto, no hay nada que confirmar y solo
                    // queda pendiente lo que ya lo estaba. Si no se sabe, sigue todo pendiente, y
                    // también si lo repuesto pudo ser otro monitor que pasaba por el conector.
                    if (unchanged || (restored && !panel.displaced))
                        panel.confirmed = null;
                    panel.pending = null;
                }
            }
            if (panel.saving && panel.held !== null) {
                panel.saving = false;
                panel.unsaved = true;
            }
            // Una pantalla con algo debido que ha vuelto mientras tanto se repone antes de guardar:
            // el guardado sigue en espera y lo hace la reposición que sale bien.
            const owedBack = panel.saving ? panel.restoreOwedBack() : null;
            panel.stale = true;
            if (owedBack !== null) {
                applyLater.args = owedBack;
                applyLater.start();
            } else if (panel.saving) {
                applyLater.args = ["save"];
                applyLater.start();
            } else
                panel.refresh();
        }
    }

    ScriptProcess {
        id: sceneReader
        script: "modules/display/display_cli.py"
        arguments: ["scenes"]
        onExited: code => {
            let read = [];
            let key = "";
            let blind = false;
            let failed = "";
            try {
                const result = JSON.parse(sceneReader.text);
                if (code !== 0 || result.ok !== true)
                    throw new Error(result.error ?? "");
                // Una respuesta buena sin lista no es «ninguna escena»: no se interpreta. Los monitores son
                // una lista, o null si el CLI no pudo leer las pantallas; otra cosa no se interpreta.
                if (!Array.isArray(result.scenes) || (result.monitors !== null && !Array.isArray(result.monitors)))
                    throw new Error("");
                if (result.monitors !== null)
                    key = panel.monitorsKeyOf(result.monitors);
                read = result.scenes;
                blind = result.monitors === null;
            } catch (failure) {
                // Un error del CLI trae su clave; si la salida no se interpreta (no es JSON, o no dice qué
                // falló) no es un fallo de Sway ni se sabe cuál: tiene su texto.
                const reason = String(failure.message ?? "");
                failed = reason.startsWith("display.error_") ? reason : "display.error_scenes_read";
            }
            panel.scenesError = failed;
            // Con otra lectura pedida mientras esta corría esta puede ser anterior: si aún no se sabía, se
            // sigue sin saber, pero lo ya sabido no se quita (el «sin escenas» no parpadea entre lecturas).
            if (!panel.scenesAgain)
                panel.scenesRead = true;
            // Lo leído se publica con la clave de los monitores con los que el CLI lo calculó (vacía si falló o
            // no pudo leer las pantallas): si no es la de ahora no vale (scenesFresh), y la respuesta de las
            // pantallas que lo confirme o lo contradiga lo releerá (revalidateScenes).
            panel.scenesMonitors = key;
            panel.scenesBlind = blind;
            // Sin cambios no se recrean los botones: un evento no debe quitar el foco.
            if (JSON.stringify(read) !== JSON.stringify(panel.scenes)) {
                // Al reasignar se recrean los botones: se anota dónde estaba el teclado, salvo que ya
                // lo esté de antes de releer las pantallas (aún sin devolver).
                if (panel.outsideMark === null)
                    panel.outsideMark = panel.outsideFocus();
                panel.scenes = read;
                if (panel.outsideMark !== null)
                    revealFocusLater.start();
            }
            // La pregunta de una escena que ya no está no tiene a qué referirse.
            if (panel.sceneAsk?.kind === "delete" && !panel.scenes.some(scene => scene.name === panel.sceneAsk.name))
                panel.sceneAsk = null;
            if (panel.scenesAgain)
                panel.readScenes();
        }
    }

    ScriptProcess {
        id: reverter
        script: "modules/display/display_cli.py"
    }

    ScriptProcess {
        id: brightnessProbe
        script: "modules/display/display_cli.py"
        arguments: ["brightness"]
        onExited: code => {
            try {
                const result = JSON.parse(brightnessProbe.text);
                if (code !== 0 || result.ok !== true)
                    throw new Error("");
                panel.brightness = result.brightness;
                panel.brightnessReadFailed = false;
            } catch (failure) {
                panel.brightness = [];
                panel.brightnessReadFailed = true;
            }
            if (panel.brightnessAgain) {
                panel.brightnessAgain = false;
                panel.readBrightness();
                return;
            }
            panel.writeBrightness();
        }
    }

    ScriptProcess {
        id: brightnessWriter
        script: "modules/display/display_cli.py"
        property var writing: null // {name, percent} de la escritura en curso.
        onExited: code => {
            // La escritura ya devuelve el porcentaje real: solo se lee de nuevo si falla (o si se pidió
            // una lectura durante ella), porque la lectura incluye `ddcutil detect` y tarda.
            let error = "";
            let percent = 0;
            const target = brightnessWriter.writing.name;
            try {
                const result = JSON.parse(brightnessWriter.text);
                if (code === 0 && result.ok === true) {
                    percent = result.percent;
                } else {
                    const key = String(result.error ?? "");
                    error = key.startsWith("display.error_brightness") ? key : "display.error_brightness";
                }
            } catch (failure) {
                error = "display.error_brightness";
            }
            // Una escritura que falla puede haber llegado al monitor: su lectura no vale para comparar
            // (`stale`) y la relectura queda pendiente aunque antes haya que escribir otra cosa.
            panel.brightness = panel.brightness.map(item => item.name !== target ? item
                : Object.assign({}, item, error === "" ? {percent: percent, stale: false} : {stale: true}));
            if (error !== "") {
                panel.brightnessErrors = Brightness.ask(panel.brightnessErrors, target, error);
                panel.brightnessAgain = true;
            }
            brightnessWriter.writing = null;
            panel.writeBrightness();
            if (!brightnessWriter.running && panel.brightnessAgain)
                panel.readBrightness();
        }
    }

    // Las ventanas de los números solo existen mientras se identifica: sin una pantalla Wayland
    // (pruebas, sesión sin compositor) el panel se carga igual.
    Loader {
        id: identify
        objectName: "displayIdentifyWindows"
        active: panel.identifying
        source: Qt.resolvedUrl("../../core/IdentifyWindows.qml")
        onLoaded: {
            item.outputs = Qt.binding(() => panel.outputs);
            item.open = true;
        }
    }

    Connections {
        target: identify.item
        function onFinished() { panel.identifying = false; }
    }

    StableFlickable {
        id: scroll
        objectName: "displayScroll"
        anchors.fill: parent
        anchors.margins: Theme.spacing
        contentHeight: contents.implicitHeight
        boundsBehavior: Flickable.StopAtBounds
        clip: true
        ScrollBar.vertical: ThemedScrollBar { id: scrollBar }
    }

    Column {
        id: contents
        // La vista se declara aparte, pero vive dentro del área que se desplaza.
        parent: scroll.contentItem
        width: scroll.width - scrollBar.gutterWidth
        spacing: Math.round(Theme.spacing / 2)

        Text {
            width: parent.width
            text: I18n.t("display.title")
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
            font.capitalization: Font.AllUppercase
            Accessible.role: Accessible.Heading
            Accessible.name: text
        }

        Text {
            width: parent.width
            visible: panel.error !== ""
            text: I18n.t(panel.error)
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Theme.critical
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            Accessible.role: Accessible.StaticText
            Accessible.name: text
        }

        Text {
            objectName: "displayModeLost"
            width: parent.width
            visible: panel.warned !== null
            text: panel.warned === null ? ""
                : I18n.t("display.mode_lost", {name: panel.warned.name, mode: panel.warned.mode})
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Theme.critical
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            Accessible.role: Accessible.StaticText
            Accessible.name: text
        }

        Repeater {
            model: panel.notices

            Text {
                required property string modelData
                width: contents.width
                text: I18n.t(modelData)
                textFormat: Text.PlainText
                wrapMode: Text.WordWrap
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
                Accessible.role: Accessible.StaticText
                Accessible.name: text
            }
        }

        Text {
            width: parent.width
            visible: retryButton.visible
            text: I18n.t(panel.unread ? "display.unread" : "display.unreverted")
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Theme.critical
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            Accessible.role: Accessible.StaticText
            Accessible.name: text
        }

        IconButton {
            id: retryButton
            objectName: "displayRetry"
            width: parent.width
            visible: panel.unsettled || panel.retrying || panel.unread
            elideLabel: true
            ignoreAutoRepeat: true
            label: I18n.t(panel.unread ? "display.read_retry" : "display.revert_retry")
            interactive: !writer.running && (panel.unread || !panel.busy)
            onClicked: {
                if (!panel.unread) {
                    panel.retry();
                    return;
                }
                panel.retrying = true;
                panel.refresh();
            }
        }

        Text {
            width: parent.width
            visible: panel.outputsRead && panel.outputs.length === 0
            text: I18n.t("display.no_outputs")
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            Accessible.role: Accessible.StaticText
            Accessible.name: text
        }

        Row {
            width: parent.width
            visible: panel.outputs.length > 1
            spacing: Theme.spacing

            Caption {
                text: I18n.t("display.outputs")
                Accessible.role: Accessible.Heading
            }

            Grid {
                id: monitorGrid
                width: parent.width - panel.labelWidth - parent.spacing
                columns: 2
                spacing: Math.round(Theme.spacing / 4)

                Repeater {
                    model: panel.outputs

                    IconButton {
                        required property var modelData
                        required property int index
                        objectName: "displayChoose"
                        ignoreAutoRepeat: true
                        width: (monitorGrid.width - monitorGrid.spacing) / 2
                        elideLabel: true
                        label: I18n.t("display.monitor_label", {number: index + 1, name: modelData.name})
                        description: I18n.t("display.choose_monitor", {name: modelData.name})
                        highlighted: modelData.name === panel.chosen
                        checkable: true
                        checked: highlighted
                        groupChoice: true
                        interactive: panel.pending === null
                        onClicked: panel.selectedName = modelData.name
                    }
                }
            }
        }

        Item {
            id: canvas
            objectName: "displayCanvas"
            width: parent.width
            height: Math.round(width * 0.4)
            visible: panel.arrangeable
            activeFocusOnTab: true
            readonly property bool interactive: !panel.busy && !panel.unsettled
            readonly property var view: Geometry.fit(panel.placed, width, height)
            // Arrastre en curso: {name, free, spot}, con el sitio bajo el puntero y el que encaja.
            property var dragging: null

            Accessible.role: Accessible.Grouping
            Accessible.name: I18n.t("display.canvas_name", {name: panel.chosen})
            Accessible.description: I18n.t("display.canvas_hint")
            Accessible.focusable: true

            // Una tecla del lienzo; devuelve si la atiende (las flechas sin modificadores).
            function key(code: int, modifiers: int, repeated: bool): bool {
                const direction = ["left", "right", "up", "down"][
                    [Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down].indexOf(code)];
                if (direction === undefined || modifiers !== Qt.NoModifier)
                    return false;
                if (!repeated && interactive)
                    panel.nudge(direction);
                return true;
            }

            Keys.onPressed: event => event.accepted = canvas.key(event.key, event.modifiers, event.isAutoRepeat)

            Rectangle {
                anchors.fill: parent
                color: Theme.base
                radius: Theme.radius
                border.width: Theme.borderWidth
                border.color: canvas.activeFocus ? Theme.accent : Theme.surface
            }

            Repeater {
                model: panel.placed

                Rectangle {
                    id: tile
                    required property var modelData
                    readonly property bool dragged: canvas.dragging !== null && canvas.dragging.name === modelData.name
                    readonly property bool picked: modelData.name === panel.chosen
                    x: Math.round(((dragged ? canvas.dragging.free.x : modelData.x) - canvas.view.left) * canvas.view.scale)
                    y: Math.round(((dragged ? canvas.dragging.free.y : modelData.y) - canvas.view.top) * canvas.view.scale)
                    width: Math.max(1, Math.round(modelData.width * canvas.view.scale))
                    height: Math.max(1, Math.round(modelData.height * canvas.view.scale))
                    z: dragged ? 2 : 0
                    opacity: dragged ? 0.7 : 1
                    color: Theme.surface
                    radius: Math.round(Theme.radius / 2)
                    border.width: picked ? 2 * Theme.borderWidth : Theme.borderWidth
                    border.color: picked ? Theme.accent : Theme.muted

                    // Solo el número, el mismo que enseña Identificar; el nombre completo va en Accessible.name.
                    // El tamaño sigue al rectángulo y se ajusta para que no se corte ni se salga.
                    clip: true

                    Text {
                        anchors.fill: parent
                        anchors.margins: tile.border.width
                        text: String(tile.modelData.number)
                        textFormat: Text.PlainText
                        fontSizeMode: Text.Fit
                        minimumPixelSize: 1
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        color: Theme.text
                        font.family: Theme.fontFamily
                        font.bold: true
                        font.pixelSize: Math.max(1, Math.round(Math.min(tile.width, tile.height) * 0.6))
                        Accessible.role: Accessible.StaticText
                        Accessible.name: I18n.t("display.monitor_label", {number: tile.modelData.number, name: tile.modelData.name})
                    }
                }
            }

            // Dónde quedaría el monitor si se soltara ahora.
            Rectangle {
                visible: canvas.dragging !== null
                x: canvas.dragging === null ? 0
                    : Math.round((canvas.dragging.spot.x - canvas.view.left) * canvas.view.scale)
                y: canvas.dragging === null ? 0
                    : Math.round((canvas.dragging.spot.y - canvas.view.top) * canvas.view.scale)
                width: Math.max(1, Math.round((canvas.dragging?.width ?? 0) * canvas.view.scale))
                height: Math.max(1, Math.round((canvas.dragging?.height ?? 0) * canvas.view.scale))
                z: 1
                color: Theme.clear
                border.width: 2 * Theme.borderWidth
                border.color: Theme.accent
            }

            MouseArea {
                id: pointer
                objectName: "displayPointer"
                anchors.fill: parent
                enabled: canvas.interactive
                preventStealing: true
                // Qué monitor se agarró y a qué distancia de su esquina.
                property var grab: null

                function logical(mouse: var): var {
                    return {x: mouse.x / canvas.view.scale + canvas.view.left,
                            y: mouse.y / canvas.view.scale + canvas.view.top};
                }

                function release(): void {
                    grab = null;
                    canvas.dragging = null;
                }

                // El agarrado, tal como está ahora en lo leído: undefined si se desconectó o si en
                // su conector hay ya otro monitor.
                function grabbed(): var {
                    return panel.placed.find(item => grab !== null && panel.sameMonitor(item, grab));
                }

                // El contorno que queda con la pantalla agarrada con su esquina en `free`, sobre la
                // disposición de ahora; si el monitor ya no está, se suelta el arrastre.
                function aim(free: var): void {
                    const item = grabbed();
                    if (item === undefined) {
                        release();
                        return;
                    }
                    const near = Math.max(1, Math.round(10 / canvas.view.scale));
                    canvas.dragging = {name: item.name, width: item.width, height: item.height, free: free,
                                       spot: Geometry.target(panel.placed, item.name, free.x, free.y, near)};
                }

                // Los tres tiempos del arrastre, con el punto en píxeles del lienzo.
                function take(mouse: var): void {
                    canvas.forceActiveFocus(Qt.MouseFocusReason);
                    const at = logical(mouse);
                    const hit = panel.placed.slice().reverse().find(item => at.x >= item.x && at.x < item.x + item.width
                        && at.y >= item.y && at.y < item.y + item.height);
                    if (hit === undefined)
                        return;
                    panel.selectedName = hit.name;
                    grab = {name: hit.name, make: hit.make, model: hit.model, serial: hit.serial,
                            dx: at.x - hit.x, dy: at.y - hit.y};
                }

                function follow(mouse: var): void {
                    if (grab === null)
                        return;
                    const at = logical(mouse);
                    aim({x: Math.round(at.x - grab.dx), y: Math.round(at.y - grab.dy)});
                }

                function finish(): void {
                    const dropped = canvas.dragging;
                    const output = grab === null ? undefined
                        : panel.outputs.find(item => item.active && panel.sameMonitor(item, grab));
                    release();
                    if (output !== undefined && dropped !== null)
                        panel.moveTo(output, dropped.spot.x, dropped.spot.y);
                }

                onPressed: mouse => take(mouse)
                onPositionChanged: mouse => follow(mouse)
                onReleased: finish()
                onCanceled: release()

                // Una lectura nueva durante el arrastre (otra pantalla se va o llega, o cambia de
                // tamaño): el contorno se recalcula con ella, y si la agarrada ya no está, se suelta.
                Connections {
                    target: panel
                    function onPlacedChanged() {
                        if (pointer.grab !== null && pointer.grabbed() === undefined)
                            pointer.release();
                        else if (pointer.grab !== null && canvas.dragging !== null)
                            pointer.aim(canvas.dragging.free);
                    }
                }
            }
        }

        RefocusRepeater {
            id: rows
            // Solo los ajustes del monitor elegido.
            model: panel.outputs.filter(output => output.name === panel.chosen)
            // La pantalla que tenía el foco, o su pregunta, se ha desconectado.
            onRebuilt: (lost, reason) => {
                if (lost && !panel.focusInside())
                    panel.focusRows(reason);
            }

            Column {
                id: entry
                required property var modelData
                readonly property bool asking: panel.confirming && panel.sameMonitor(modelData, panel.pending)
                // Los ajustes que solo tiene un monitor encendido.
                readonly property bool settings: modelData.active
                width: contents.width
                spacing: Math.round(Theme.spacing / 2)

                // Las filas se recrean al releer: hay que volver a mostrar la pregunta.
                onAskingChanged: if (asking) revealConfirmationLater.start()
                Component.onCompleted: if (asking) revealConfirmationLater.start()

                function showQuestion(): void {
                    // Filas y columnas se recolocan al pintar: se fuerza para medir ya.
                    rows.layOut(contents);
                    panel.reveal(prompt, buttons);
                }

                // Si el teclado sigue en la pregunta, vuelve a `control`; si se fue a otro sitio, no.
                function giveBackFocus(control: string, scene: string): void {
                    for (let item = panel.focusedItem; item; item = item.parent) {
                        if (item === buttons) {
                            // El lienzo y las escenas no son de la fila: lo movido con ellos se devuelve a ellos.
                            const found = rows.controls(entry);
                            // Una opción de una lista ya plegada se devuelve a su fila.
                            const target = control === "displayCanvas" ? (canvas.visible ? canvas : undefined)
                                : control === "displayScene" ? panel.sceneButton(scene)
                                : found.find(item => item.objectName === control)
                                    ?? found.find(item => item.prefix && control.startsWith(item.prefix));
                            // Si ya no está a la vista, el teclado va al primer control del monitor.
                            (target ?? found[0])?.forceActiveFocus();
                            return;
                        }
                    }
                }

                Row {
                    width: parent.width
                    spacing: Theme.spacing

                    Text {
                        objectName: "displayOutputName"
                        width: parent.width - powerButton.width - parent.spacing
                        anchors.verticalCenter: parent.verticalCenter
                        readonly property string device: panel.deviceName(entry.modelData)
                        text: device
                            ? I18n.t("display.output_name", {
                                name: entry.modelData.name,
                                device: device
                            })
                            : entry.modelData.name
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: Theme.text
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.bodyFontSize
                        Accessible.role: Accessible.StaticText
                        Accessible.name: text
                    }

                    IconButton {
                        id: powerButton
                        objectName: "displayPower"
                        ignoreAutoRepeat: true
                        icon: Icons.glyph("power")
                        label: I18n.t(entry.modelData.active ? "display.power_off" : "display.power_on")
                        description: I18n.t(entry.modelData.active ? "display.power_off_description"
                            : "display.power_on_description", {name: entry.modelData.name})
                        interactive: !panel.busy && !panel.unsettled && panel.switchable(entry.modelData)
                        onClicked: panel.switchOutput(entry.modelData)
                    }
                }

                Text {
                    width: parent.width
                    visible: !entry.modelData.active
                    text: I18n.t("display.output_off")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                Text {
                    objectName: "displayLastOutput"
                    width: parent.width
                    visible: entry.settings && !panel.switchable(entry.modelData)
                    text: I18n.t("display.last_output")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                // Solo las resoluciones y frecuencias que la pantalla anuncia.
                Setting {
                    id: resolutionRow
                    readonly property var choices: panel.sizes(entry.modelData)
                    width: parent.width
                    visible: entry.settings && choices.length > 0
                    prefix: "displayResolution"
                    headerName: "displayRowResolution"
                    label: I18n.t("display.resolution")
                    value: panel.sizeOf(entry.modelData.mode)
                    openable: choices.length > 1

                    Repeater {
                        model: resolutionRow.choices

                        Option {
                            required property string modelData
                            readonly property bool preferred:
                                modelData === panel.sizeOf(panel.recommended(entry.modelData))
                            owner: resolutionRow
                            objectName: "displayResolution" + modelData
                            label: panel.marked(modelData, preferred)
                            // Es el nombre accesible: repite la marca para que el lector de pantalla la diga.
                            description: panel.marked(I18n.t("display.mode_change", {mode: modelData}), preferred)
                            highlighted: panel.sizeOf(entry.modelData.mode) === modelData
                            interactive: !panel.busy && !panel.unsettled && entry.modelData.mode !== ""
                                && panel.revertible(entry.modelData)
                            onClicked: panel.setSize(entry.modelData, modelData)
                        }
                    }
                }

                Setting {
                    id: rateRow
                    readonly property var choices: panel.rates(entry.modelData)
                    readonly property string rate: panel.rateOf(entry.modelData.mode)
                    width: parent.width
                    visible: entry.settings && (choices.length > 1 || rate !== "")
                    prefix: "displayMode"
                    headerName: "displayRowRate"
                    label: I18n.t("display.refresh_rate")
                    value: rate === "" ? entry.modelData.mode : I18n.t("display.rate_value", {rate: rate})
                    openable: choices.length > 1

                    Repeater {
                        model: rateRow.choices

                        Option {
                            required property string modelData
                            readonly property bool preferred: modelData === panel.fastest(entry.modelData)
                            owner: rateRow
                            objectName: "displayMode" + modelData
                            label: panel.marked(panel.rateOf(modelData) === "" ? modelData
                                : I18n.t("display.rate_value", {rate: panel.rateOf(modelData)}), preferred)
                            description: panel.marked(I18n.t("display.mode_change", {mode: modelData}), preferred)
                            highlighted: entry.modelData.mode === modelData
                            interactive: !panel.busy && !panel.unsettled && entry.modelData.mode !== ""
                                && panel.revertible(entry.modelData)
                            onClicked: panel.setMode(entry.modelData, modelData, objectName)
                        }
                    }
                }

                Setting {
                    id: scaleRow
                    width: parent.width
                    visible: entry.settings
                    prefix: "displayScale"
                    headerName: "displayRowScale"
                    label: I18n.t("display.scale")
                    value: I18n.t("display.scale_value",
                                  {scale: Math.round(entry.modelData.exact_scale * 100) / 100})

                    Repeater {
                        model: panel.scales

                        Option {
                            required property real modelData
                            owner: scaleRow
                            objectName: "displayScale" + modelData
                            label: I18n.t("display.scale_value", {scale: modelData})
                            description: I18n.t("display.scale_change", {scale: modelData})
                            highlighted: Math.abs(entry.modelData.exact_scale - modelData) < 0.01
                            interactive: !panel.busy && !panel.unsettled && panel.scaleRevertible(entry.modelData)
                            onClicked: panel.setScale(entry.modelData, modelData)
                        }
                    }
                }

                Setting {
                    id: angleRow
                    width: parent.width
                    visible: entry.settings
                    prefix: "displayAngle"
                    headerName: "displayRowAngle"
                    label: I18n.t("display.rotation")
                    value: panel.angle(entry.modelData.transform) + "°"

                    Repeater {
                        model: ["0", "90", "180", "270"]

                        Option {
                            required property string modelData
                            owner: angleRow
                            objectName: "displayAngle" + modelData
                            icon: Icons.glyph("orientation-" + modelData)
                            label: modelData + "°"
                            description: I18n.t("display.rotate_to", {name: entry.modelData.name, angle: modelData})
                            highlighted: panel.angle(entry.modelData.transform) === modelData
                            interactive: !panel.busy && !panel.unsettled
                            onClicked: panel.rotate(entry.modelData, modelData)
                        }
                    }
                }

                Row {
                    width: parent.width
                    visible: entry.settings
                    spacing: Theme.spacing

                    Caption { text: I18n.t("display.brightness") }

                    // Portátil: brightnessctl. Externos: DDC/CI con ddcutil. Sin acceso o sin herramienta,
                    // el control queda desactivado y la nota dice por qué.
                    ThemedSlider {
                        id: brightnessSlider
                        objectName: "displayBrightness"
                        readonly property var reading: panel.brightnessOf(entry.modelData)
                        width: parent.width - panel.labelWidth - parent.spacing
                        height: implicitHeight
                        anchors.verticalCenter: parent.verticalCenter
                        from: 1
                        to: 100
                        stepSize: 1
                        live: false
                        enabled: reading?.state === "ok"
                        value: panel.shownBrightness(reading) ?? from
                        Accessible.name: I18n.t("display.brightness_change", {name: entry.modelData.name})

                        // Tras escribir, o si se rechaza, vuelve a mostrar lo pendiente o lo leído.
                        function syncReading(): void {
                            value = Qt.binding(() => panel.shownBrightness(reading) ?? from);
                        }

                        function commit(): void {
                            if (enabled)
                                panel.setBrightness(reading, Math.round(value));
                        }

                        onMoved: if (!pressed) commit()
                        onPressedChanged: if (!pressed) commit()

                        Connections {
                            target: brightnessWriter
                            function onExited() { brightnessSlider.syncReading(); }
                        }
                    }
                }

                Text {
                    objectName: "displayBrightnessNote"
                    width: parent.width
                    visible: entry.settings && brightnessSlider.reading?.state !== "ok"
                    text: panel.brightnessNote(brightnessSlider.reading)
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                Text {
                    objectName: "displayBrightnessError"
                    width: parent.width
                    // Solo bajo el monitor al que se le intentó cambiar el brillo.
                    readonly property string key: panel.brightnessErrors[entry.modelData.name] ?? ""
                    visible: entry.settings && key !== ""
                    text: key !== "" ? I18n.t(key) : ""
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.critical
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                IconButton {
                    objectName: "displayVrr"
                    width: parent.width
                    visible: entry.settings
                    elideLabel: true
                    ignoreAutoRepeat: true
                    icon: Icons.glyph(entry.modelData.vrr === true ? "checkbox-on" : "checkbox-off")
                    label: I18n.t(entry.modelData.vrr === true ? "display.adaptive_sync_on" : "display.adaptive_sync_off")
                    description: I18n.t("display.adaptive_sync_toggle", {name: entry.modelData.name})
                    checkable: true
                    checked: entry.modelData.vrr === true
                    interactive: !panel.busy && !panel.unsettled && panel.vrrAvailable(entry.modelData)
                    onClicked: panel.setVrr(entry.modelData, entry.modelData.vrr !== true)
                }

                Text {
                    objectName: "displayVrrNote"
                    width: parent.width
                    visible: entry.settings && !panel.vrrAvailable(entry.modelData)
                    text: I18n.t("display.adaptive_sync_unsupported")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                Text {
                    id: prompt
                    width: parent.width
                    visible: entry.asking
                    text: entry.asking ? panel.question() : ""
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                ConfirmationButtons {
                    id: buttons
                    objectName: "displayConfirm"
                    anchors.right: parent.right
                    active: entry.asking
                    question: prompt.text
                    // Guardar necesita ver lo aplicado: se espera a la relectura.
                    canConfirm: active && !panel.stale
                    onCanceled: panel.revert()
                    onConfirmed: panel.keep()
                }
            }
        }

        // Identificar y las escenas, al final y discretas.
        Row {
            width: parent.width
            spacing: Math.round(Theme.spacing / 4)

            IconButton {
                id: identifyButton
                objectName: "displayIdentify"
                width: (parent.width - parent.spacing) / 2
                visible: panel.outputs.length > 1
                elideLabel: true
                ignoreAutoRepeat: true
                contentColor: Theme.muted
                labelFontSize: Theme.labelFontSize
                label: I18n.t("display.identify")
                description: I18n.t("display.identify_description")
                onClicked: panel.identifying = true
            }

            IconButton {
                objectName: "displayScenes"
                width: identifyButton.visible ? identifyButton.width : parent.width
                elideLabel: true
                ignoreAutoRepeat: true
                checkable: true
                checked: panel.scenesOpen
                contentColor: Theme.muted
                labelFontSize: Theme.labelFontSize
                icon: Icons.glyph(panel.scenesOpen ? "chevron-up" : "chevron-down")
                label: I18n.t("display.scenes")
                description: I18n.t("display.scenes")
                onClicked: panel.toggleScenes()
            }
        }

        Text {
            width: parent.width
            objectName: "displayScenesEmpty"
            visible: panel.scenesOpen && panel.scenesRead && panel.scenesError === ""
                && (panel.scenes ?? []).length === 0
            text: I18n.t("display.scenes_empty")
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            Accessible.role: Accessible.StaticText
            Accessible.name: text
        }

        // Fallo al leer las escenas: no es lo mismo que no tener ninguna.
        Text {
            objectName: "displayScenesError"
            width: parent.width
            visible: panel.scenesOpen && panel.scenesError !== ""
            text: I18n.t(panel.scenesError)
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Theme.critical
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            Accessible.role: Accessible.StaticText
            Accessible.name: text
        }

        Repeater {
            id: sceneRows
            model: panel.scenesOpen ? panel.scenes : []

            Column {
                id: scene
                required property var modelData
                readonly property Item confirmation: deleteConfirmation
                readonly property bool asking: panel.sceneAsk?.kind === "delete" && panel.sceneAsk.name === modelData.name
                width: contents.width
                spacing: Math.round(Theme.spacing / 4)

                RowLayout {
                    width: parent.width
                    spacing: Theme.spacing

                    IconButton {
                        objectName: "displayScene"
                        // De qué escena es: tras releer, el teclado vuelve a la misma.
                        property string sceneOf: scene.modelData.name
                        Layout.fillWidth: true
                        elideLabel: true
                        label: scene.modelData.name
                        description: I18n.t("display.scene_apply", {name: scene.modelData.name})
                        // Con lo leído de otros monitores no se ofrece (el botón sigue ahí, con el teclado).
                        interactive: !panel.busy && !panel.unsettled && panel.scenesFresh
                                     && scene.modelData.missing === false
                                     && panel.sceneAnchor(scene.modelData) !== undefined
                        onClicked: panel.applyScene(scene.modelData)
                    }

                    IconButton {
                        id: deleteButton
                        objectName: "displaySceneDelete"
                        property string sceneOf: scene.modelData.name
                        icon: Icons.glyph("trash")
                        label: I18n.t("display.scene_delete")
                        description: I18n.t("display.scene_delete_named", {name: scene.modelData.name})
                        interactive: !panel.busy && !scene.asking
                        onClicked: panel.askDeleteScene(scene.modelData.name)
                    }
                }

                Text {
                    objectName: "displaySceneMissingNote"
                    width: parent.width
                    visible: panel.scenesSaid && scene.modelData.missing === true
                    text: I18n.t("display.scene_missing_note")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                // Sin saber si están (missing null: la lectura de las pantallas falló) o sin ninguna pantalla
                // por la que preguntar (sceneAnchor indefinido) no se puede recuperar: el botón sale desactivado
                // y aquí se dice por qué. Con missing true ya lo explica el aviso de arriba. Solo se dice con lo
                // leído fresco (scenesFresh: el CLI lo calculó con los monitores de ahora) o si las pantallas no
                // se pudieron leer (scenesSaid): plegar, cambiar de monitores y desplegar, o desplegar antes de
                // la primera lectura de pantallas, no dice nada hasta releer, porque lo leído sería de otro
                // conjunto y habría que corregirlo. Cambiar escala, posición o modo no cambia el conjunto: los
                // avisos no se mueven.
                Text {
                    objectName: "displaySceneUnknownNote"
                    width: parent.width
                    visible: panel.scenesSaid && scene.modelData.missing !== true
                             && (scene.modelData.missing !== false || panel.sceneAnchor(scene.modelData) === undefined)
                    text: I18n.t("display.scene_unknown_note")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                Text {
                    width: parent.width
                    visible: scene.asking
                    text: I18n.t("display.scene_delete_confirm", {name: scene.modelData.name})
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }

                ConfirmationButtons {
                    id: deleteConfirmation
                    objectName: "displaySceneDeleteConfirmation"
                    // De qué escena es: tras releer, el teclado vuelve a su pregunta.
                    property string sceneOf: scene.modelData.name
                    active: scene.asking
                    canConfirm: !panel.busy
                    question: I18n.t("display.scene_delete_confirm", {name: scene.modelData.name})
                    onCanceled: {
                        panel.sceneAsk = null;
                        deleteButton.forceActiveFocus();
                    }
                    onConfirmed: {
                        sceneField.forceActiveFocus();
                        panel.confirmScene();
                    }
                }
            }
        }

        RowLayout {
            width: parent.width
            visible: panel.scenesOpen
            spacing: Theme.spacing

            ThemedField {
                id: sceneField
                objectName: "displaySceneName"
                Layout.fillWidth: true
                text: panel.sceneName
                placeholder: I18n.t("display.scene_name")
                description: I18n.t("display.scene_name")
                // Sin tope de longitud en el campo: contaría unidades UTF-16 y el CLI cuenta puntos de código
                // tras NFC. La longitud y los caracteres los juzga el CLI, y su error se muestra.
                onEdited: value => {
                    panel.sceneName = value;
                    // Otro nombre: la pregunta de sustituir era por el anterior.
                    if (panel.sceneAsk?.kind === "replace")
                        panel.sceneAsk = null;
                }
                onAccepted: {
                    // Lo mismo que el botón: con la pregunta de sustituir abierta, Intro no guarda por debajo.
                    if (panel.sceneAsk?.kind !== "replace")
                        panel.saveScene();
                }
            }

            IconButton {
                id: saveButton
                objectName: "displaySceneSave"
                label: I18n.t("display.scene_save")
                interactive: !panel.busy && !panel.unsettled
                    && panel.sceneName.trim() !== "" && panel.sceneAsk?.kind !== "replace"
                onClicked: panel.saveScene()
            }
        }

        Text {
            width: parent.width
            visible: replaceConfirmation.active
            text: I18n.t("display.scene_replace_confirm", {name: panel.sceneAsk?.name ?? ""})
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            Accessible.role: Accessible.StaticText
            Accessible.name: text
        }

        ConfirmationButtons {
            id: replaceConfirmation
            objectName: "displaySceneReplaceConfirmation"
            active: panel.scenesOpen && panel.sceneAsk?.kind === "replace"
            canConfirm: !panel.busy && !panel.unsettled
            question: I18n.t("display.scene_replace_confirm", {name: panel.sceneAsk?.name ?? ""})
            onCanceled: {
                panel.sceneAsk = null;
                saveButton.forceActiveFocus();
            }
            onConfirmed: {
                sceneField.forceActiveFocus();
                panel.confirmScene();
            }
        }
    }
}
