pragma Singleton
import QtQuick
import Quickshell
import "SystemIcons.js" as SystemIcons

// Picks the icon for an entry: explicit file sources, then packaged icons (or the system theme first when
// themeFirst is set), then the packaged generic icon. See SystemIcons.js for the packaged names.
Singleton {
    readonly property string base: String(Qt.resolvedUrl("../icons/system/"))

    function theme(name: string): string {
        return Quickshell.iconPath(name, true);
    }

    function resolve(names: var, options: var): string {
        return SystemIcons.resolve(names, {
            base: base, theme: theme, themeFirst: options?.themeFirst === true, generic: options?.generic ?? ""
        });
    }
}
