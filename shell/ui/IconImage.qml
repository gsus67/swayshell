import QtQuick

Image {
    id: image

    property string tone: ""
    property color ink

    layer.enabled: tone === "dark" || tone === "light"
    layer.effect: IconInk { colorizationColor: image.ink }
}
