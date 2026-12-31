import QtCore
import QtQuick
import Quickshell
import Quickshell.Io
import "Resolved.js" as Resolved

// The language and theme the shell is using, as it last resolved them, for the windows that run in a process
// of their own. A window that is sent the look does not read the file: it passes it to apply().
Scope {
    id: look

    // Follow later changes, for a process that stays running.
    property bool live: false
    property bool fromFile: true

    function adopt(text: string): void {
        let candidate = null;
        try {
            candidate = apply(JSON.parse(text), () => {});
        } catch (error) {
            return;
        }
        if (candidate !== null)
            I18n.language = candidate.lang;
    }

    // Takes the theme fields of a runtime look. An unusable one changes nothing and gives null.
    function apply(data: var, report: var): var {
        const candidate = Resolved.sanitize(data, report, Theme.namedAccents);
        if (candidate === null)
            return null;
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
        return candidate;
    }

    FileView {
        id: runtimeFile
        path: {
            if (!look.fromFile)
                return "";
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
