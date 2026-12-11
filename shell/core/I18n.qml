pragma Singleton
import QtQuick
import Quickshell
import Quickshell.Io
import "Resolved.js" as Resolved

Singleton {
    id: translation

    property string language: "es"
    readonly property string selectedLanguage: Resolved.language(language)
    readonly property var locale: Qt.locale(selectedLanguage)
    readonly property var fallback: parse(spanish.text())
    readonly property var messages: selectedLanguage === "es" ? fallback : parse(selected.text())

    function parse(text) {
        try {
            const data = JSON.parse(text);
            return data && typeof data === "object" && !Array.isArray(data) ? data : {};
        } catch (error) {
            return {};
        }
    }

    function t(key, args = {}) {
        if (key === "")
            return "";
        const message = Object.prototype.hasOwnProperty.call(messages, key) && typeof messages[key] === "string"
            ? messages[key] : Object.prototype.hasOwnProperty.call(fallback, key) && typeof fallback[key] === "string"
                ? fallback[key] : key;
        return message.replace(/\{([a-zA-Z_][a-zA-Z_0-9]*)\}/g,
            (match, name) => Object.prototype.hasOwnProperty.call(args, name) ? String(args[name]) : match);
    }

    FileView {
        id: spanish
        path: Quickshell.shellPath("../i18n/es.json")
        blockLoading: true
        printErrors: false
    }

    FileView {
        id: selected
        path: Quickshell.shellPath("../i18n/" + translation.selectedLanguage + ".json")
        blockLoading: true
        printErrors: false
    }
}
