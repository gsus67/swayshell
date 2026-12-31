.pragma library

const maintenanceTitles = {
    "install": ["startmenu.install", "startmenu.packages"],
    "install-component": ["startmenu.install"],
    "install-package": ["startmenu.install", "startmenu.packages"],
    "install-packages": ["startmenu.install", "startmenu.packages"],
    "install-tool": ["startmenu.install"],
    "remove-tool": ["startmenu.remove"],
    "install-ai": ["startmenu.install", "startmenu.ai"],
    "open-ai": ["taskbar.open", "startmenu.ai"],
    "install-aur": ["startmenu.install", "startmenu.aur"],
    "install-default": ["startmenu.install", "startmenu.defaults"],
    "install-flatpak": ["startmenu.install", "startmenu.flatpak"],
    "install-flatpak-app": ["startmenu.install", "startmenu.flatpak"],
    "install-messaging": ["startmenu.install", "startmenu.messaging"],
    "install-mise": ["startmenu.install", "startmenu.mise"],
    "install-web-apps": ["startmenu.install", "startmenu.web_apps"],
    "remove": ["startmenu.remove", "startmenu.packages"],
    "remove-ai": ["startmenu.remove", "startmenu.ai"],
    "remove-aur": ["startmenu.remove", "startmenu.aur"],
    "remove-all-packages": ["startmenu.remove", "startmenu.all_packages"],
    "remove-flatpak": ["startmenu.remove", "startmenu.flatpak"],
    "remove-game": ["startmenu.remove", "startmenu.gaming"],
    "remove-gaming": ["startmenu.remove", "startmenu.gaming"],
    "remove-localsend": ["startmenu.remove", "startmenu.localsend"],
    "remove-messaging": ["startmenu.remove", "startmenu.messaging"],
    "remove-mise": ["startmenu.remove", "startmenu.mise"],
    "remove-proton-ge": ["startmenu.remove", "startmenu.game_proton_ge"],
    "remove-run-exe": ["startmenu.remove", "startmenu.remove_run_exe"],
    "remove-umu-launcher": ["startmenu.remove", "startmenu.game_umu_launcher"],
    "remove-user-packages": ["startmenu.remove", "startmenu.user_packages"],
    "remove-web-apps": ["startmenu.remove", "startmenu.web_apps"],
    "remove-windows-vm": ["startmenu.remove", "startmenu.remove_windows_vm"],
    "windows-vm": ["startmenu.install", "startmenu.windows_vm"],
    "stop-windows-vm": ["startmenu.stop_windows_vm"],
    "open-windows-vm": ["startmenu.open_windows_vm"],
    "repair-windows-vm": ["startmenu.repair_windows_vm"],
    "remove-wine": ["startmenu.remove", "startmenu.remove_wine"],
    "add-flathub": ["startmenu.add_flathub"],
    "mount-at-boot": ["startmenu.disks", "startmenu.disks_enable"],
    "unmount-at-boot": ["startmenu.disks", "startmenu.disks_disable"],
    "repair-icons": ["startmenu.disks", "startmenu.disks_icons"],
    "shell-update": ["startmenu.update_shell"],
    "shell-update-main": ["startmenu.shell_update_main"],
    "shell-rollback": ["startmenu.shell_update_rollback"],
    "system-upgrade": ["startmenu.update_system"],
    "ssh-server": ["startmenu.ssh_server"],
    "update-mise": ["startmenu.update", "startmenu.update_mise"],
    "firmware": ["startmenu.update", "startmenu.firmware"],
    "mesa": ["startmenu.mesa"],
    "timezone": ["startmenu.timezone"],
    "steam": ["startmenu.game_steam"],
    "lutris": ["startmenu.game_lutris"],
    "battlenet": ["startmenu.game_battlenet"],
    "run-exe": ["startmenu.game_run_exe"],
    "register-run-exe": ["startmenu.defaults", "startmenu.register_run_exe"],
    "unregister-run-exe": ["startmenu.defaults", "startmenu.unregister_run_exe"],
    "proton-ge": ["startmenu.game_proton_ge"],
    "corsair-hub": ["startmenu.game_corsair_hub"],
    "xbox-cloud-gaming": ["startmenu.game_xbox_cloud_gaming"],
    "geforce-now": ["startmenu.game_geforce_now"],
    "heroic": ["startmenu.install", "startmenu.flatpak"],
    "bitwarden": ["startmenu.install", "startmenu.bitwarden"],
    "remove-bitwarden": ["startmenu.remove", "startmenu.bitwarden"],
    "rustdesk": ["startmenu.install", "startmenu.rustdesk"],
    "remove-rustdesk": ["startmenu.remove", "startmenu.rustdesk"],
    "localsend": ["startmenu.install", "startmenu.localsend"],
    "roblox": ["startmenu.game_roblox"],
    "install-android": ["startmenu.install", "startmenu.android"],
    "update-android": ["startmenu.android_update"],
    "remove-android": ["startmenu.android_remove"],
    "install-apk": ["startmenu.android_apk"]
};

function rgb(color) {
    return String(color).slice(-6);
}

function command(appId, title, theme) {
    // A terminal needs fixed width: a theme's proportional family does not apply.
    const font = theme.fontFamily === "sans-serif" ? "JetBrainsMono Nerd Font" : theme.fontFamily;
    const colors = [theme.base, theme.critical, theme.accent, theme.warning,
        theme.accent, theme.accent, theme.accent, theme.text];
    const palette = {"background": theme.base, "foreground": theme.text,
        "selection-foreground": theme.accentText, "selection-background": theme.accent};
    colors.forEach((color, index) => {
        palette["regular" + index] = color;
        palette["bright" + index] = index === 0 ? theme.muted : color;
    });
    const args = ["/usr/bin/foot", "-a", appId, "-T", title,
        "-f", font + ":pixelsize=" + theme.bodyFontSize,
        "-o", "locked-title=yes", "-o", "initial-color-theme=dark",
        "-o", "pad=" + theme.spacing + "x" + theme.spacing,
        "-o", "csd.preferred=client", "-o", "csd.size=" + theme.rowHeight,
        "-o", "csd.hide-when-maximized=no", "-o", "csd.button-width=" + theme.rowHeight,
        "-o", "csd.color=ff" + rgb(theme.surface), "-o", "csd.button-color=ff" + rgb(theme.text),
        "-o", "csd.button-close-color=ff" + rgb(theme.base),
        "-o", "colors-dark.cursor=" + rgb(theme.accentText) + " " + rgb(theme.accent)];
    for (const name of Object.keys(palette))
        args.push("-o", "colors-dark." + name + "=" + rgb(palette[name]));
    if (appId === "swayshell-task-manager" || appId === "swayshell-system-information")
        args.push("-o", "colors-dark.alpha=" + theme.panelAlpha);
    return args;
}

function taskManagerPalette(theme) {
    const palette = {};
    for (const key of ["base", "surface", "text", "muted", "accent", "accentText", "warning", "critical"])
        palette[key] = "#" + rgb(theme[key]);
    return JSON.stringify(palette);
}

function systemInformation(theme, title) {
    return [...command("swayshell-system-information", title, theme), "--hold", "-W", "120x30"];
}

function maintenance(action, theme, i18n) {
    if (!Object.prototype.hasOwnProperty.call(maintenanceTitles, action))
        return [];
    const title = maintenanceTitles[action].map(key => i18n.t(key)).join(" · ");
    const args = command("swayshell-maintenance-" + action, title, theme);
    // The AUR recipe is reviewed by scrolling back: it must not depend on the history kept by foot.ini.
    if (action === "install-aur")
        args.push("-o", "scrollback.lines=10000");
    return args;
}
