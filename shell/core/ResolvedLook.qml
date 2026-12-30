import QtCore
import QtQuick
import Quickshell
import Quickshell.Io
import "Resolved.js" as Resolved

// The language and theme the shell is using, as it last resolved them, for the windows that run in a process
// of their own.
Scope {
    id: look

    // Follow later changes, for a process that stays running.
    property bool live: false

    function adopt(text: string): void {
        let candidate = null;
        try {
            candidate = Resolved.sanitize(JSON.parse(text), () => {}, Theme.namedAccents);
        } catch (error) {
            return;
        }
        if (candidate === null)
            return;
        I18n.language = candidate.lang;
        Theme.palette = candidate.theme;
        Theme.source = candidate.themeSource ?? "swayshell";
        Theme.themeName = candidate.themeName ?? "retro-terminal";
        Theme.barLook = candidate.bar.look;
        Theme.barStyle = candidate.bar.style;
        Theme.iconSet = candidate.bar.iconSet;
        Theme.configuredIconFont = candidate.bar.iconFont;
        Theme.configuredFont = candidate.font;
        Theme.textScale = candidate.textScale ?? 100;
        Theme.panelOpacity = candidate.bar.panelOpacity;
        Theme.background = candidate.bar.background ?? null;
        Theme.panelBackgroundMode = candidate.panels.background.mode;
        Theme.panelTransparency = candidate.panels.background.transparency;
        Theme.panelMode = candidate.bar.panelMode;
        Theme.accentChoice = candidate.bar.accent;
    }

    FileView {
        id: runtimeFile
        path: {
            const state = Quickshell.env("XDG_STATE_HOME") || "";
            const home = Quickshell.env("HOME") || StandardPaths.writableLocation(StandardPaths.HomeLocation);
            return (state.startsWith("/") ? state : home + "/.local/state") + "/swayshell/resolved.json";
        }
        blockLoading: true
        watchChanges: look.live
        printErrors: false
        onFileChanged: reload()
        onLoaded: look.adopt(text())
    }

    Component.onCompleted: adopt(runtimeFile.text())
}
