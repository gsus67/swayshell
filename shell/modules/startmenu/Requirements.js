// Availability of the menu entries that run maintenance actions in a terminal.
// Shared with tests/unit/startmenu.test.js.
const TERMINAL_ACTIONS = ["xbox-cloud-gaming", "geforce-now", "heroic", "roblox", "bitwarden", "remove-bitwarden", "rustdesk", "remove-rustdesk", "localsend",
    "register-run-exe", "unregister-run-exe", "windows-vm", "stop-windows-vm", "repair-windows-vm",
    "remove-windows-vm", "install-android", "install-android-gapps", "update-android"];

// Returns the i18n key that disables the entry, "" when it is available and null
// when the entry runs no terminal action. ssh-server also elevates with sudo.
function actionReason(id, state) {
    // "tool-<name>" rows install a development, creation or cybersecurity tool, or a web browser.
    if (id !== "ssh-server" && !TERMINAL_ACTIONS.includes(id) && !id.startsWith("tool-"))
        return null;
    if (state.loading) return "startmenu.maintenance_loading";
    if (state.launching) return "settings.working";
    if (!state.foot) return "startmenu.foot_missing";
    if (id === "ssh-server" && !state.terminal) return "startmenu.terminal_missing";
    return "";
}

if (typeof module !== "undefined")
    module.exports = {actionReason};
