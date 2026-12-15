import QtQuick

// Flickable que conserva la posición de scroll cuando el contenido encoge y vuelve a
// crecer durante un refresco (por ejemplo, listas que se vacían mientras cargan).
// Flickable recorta contentY al encoger; aquí se recuerda la posición elegida y se
// restaura en cuanto vuelve a caber.
Flickable {
    id: flick

    property real keptContentY: 0
    property real lastContentHeight: 0
    property bool restoringContentY: false

    // El recorte ocurre antes de contentHeightChanged: en ese momento contentHeight ya
    // es menor que lastContentHeight y la posición recordada no se pisa. Si encoge
    // mientras el usuario arrastra, Flickable no recorta y se sigue guardando cada
    // movimiento: la posición en la que el usuario suelta es la que vale.
    onContentYChanged: {
        if (!restoringContentY && contentHeight >= lastContentHeight)
            keptContentY = contentY;
    }
    onContentHeightChanged: {
        if (contentHeight > lastContentHeight && !moving) {
            restoringContentY = true;
            contentY = Math.max(0, Math.min(keptContentY, contentHeight - height));
            restoringContentY = false;
        }
        lastContentHeight = contentHeight;
    }
}
