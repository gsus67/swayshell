import QtQuick

// Surface shared by the Security cards. Colours come only from Theme tokens;
// the card shows content and runs nothing by itself.
Rectangle {
    radius: Theme.controlRadius
    color: Theme.surfaceGlass
    border.width: Theme.borderWidth
    // Solid `muted`: it keeps at least 3:1 against both `surface` and `base` in every theme and mode, so the
    // card stays visible even where those two are nearly the same tone.
    border.color: Theme.muted
}
