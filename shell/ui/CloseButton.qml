import QtQuick
import qs.core

// The one close button of panels and windows: a "×" in a square of the same size on every theme.
IconButton {
    label: "×"
    description: I18n.t("common.close")
    labelFontSize: Math.min(Math.round(Theme.bodyFontSize * 1.4), 20)
    implicitWidth: implicitHeight
}
