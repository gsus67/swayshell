pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import "LockAuth.js" as LockAuth
import "Resolved.js" as Resolved

// Native ext-session-lock screen with out-of-shell unix_chkpwd verification.
Scope {
    id: lockScreen

    property string focusedOutput: ""
    property var wallpapers: null
    property string activeScreenName: ""
    property bool authenticating: false
    property bool coolingDown: false
    property string errorKey: ""
    property var currentWallpapers: null
    property bool systemdRunChecked: false
    property bool systemdRunAvailable: false
    property int helperProbeIndex: 0
    property bool helperChecked: false
    property string helperPath: ""
    property string probedUsername: ""
    property bool authStarting: false
    property bool authTimedOut: false
    property bool lockPending: false
    property bool lockAfterProbe: false
    property bool unlocking: false
    property string pendingLockMarker: ""
    readonly property alias locked: sessionLock.locked
    readonly property alias secure: sessionLock.secure
    readonly property string helper: Quickshell.shellPath("modules/startmenu/wallpapers.py")
    readonly property string currentUsername: LockAuth.resolveUsername(
        probedUsername, Quickshell.env("USER"), Quickshell.env("LOGNAME")
    )

    readonly property string effectiveActiveScreen: {
        const screens = Quickshell.screens;
        if (screens.length === 0)
            return "";
        if (activeScreenName && screens.some(item => item.name === activeScreenName))
            return activeScreenName;
        return screens[0].name;
    }

    readonly property var activeWallpaperState: {
        const data = currentWallpapers || wallpapers?.current;
        if (!data)
            return null;
        const lockBg = data.lock;
        if (lockBg && (lockBg.url || lockBg.path || (lockBg.mode === "solid" && Resolved.rgbColor(lockBg.color ?? ""))))
            return lockBg;
        const desktopBg = data.desktop;
        if (desktopBg && (desktopBg.url || desktopBg.path || (desktopBg.mode === "solid" && Resolved.rgbColor(desktopBg.color ?? ""))))
            return desktopBg;
        return null;
    }

    readonly property string backgroundUrl: {
        const state = activeWallpaperState;
        if (!state || state.mode === "solid")
            return "";
        if (state.url)
            return state.url;
        if (state.path)
            return "file://" + state.path.split("/").map(encodeURIComponent).join("/");
        return "";
    }

    readonly property string backgroundMode: activeWallpaperState?.mode || "fill"

    readonly property color backgroundColor: {
        const state = activeWallpaperState;
        if (state && state.mode === "solid" && Resolved.rgbColor(state.color ?? ""))
            return state.color;
        return Theme.base;
    }

    // Keep the lock surface strictly opaque so desktop windows can never bleed through.
    readonly property color opaqueBackgroundColor: Qt.rgba(backgroundColor.r, backgroundColor.g, backgroundColor.b, 1)

    signal lockRequested()
    signal lockRejected()
    signal fallbackFailed(string messageKey)
    signal clearInputsRequested()
    signal refocusRequested()

    Component.onCompleted: {
        refreshWallpaper();
        probeUsername();
        checkLockRecovery();
    }

    Component.onDestruction: {
        cooldownTimer.stop();
        authTimeout.stop();
        lockVerifyTimer.stop();
        probeDeadline.stop();
        LockAuth.clear();
        stopAuthProcess();
    }

    function refreshWallpaper(): void {
        if (wallpapers?.current)
            currentWallpapers = wallpapers.current;
        if (!currentProcess.running)
            currentProcess.running = true;
    }

    function probeAuthTools(): void {
        if (!systemdRunChecked && !systemdRunProbe.running) {
            systemdRunAvailable = false;
            systemdRunProbe.starting = true;
            systemdRunProbe.command = ["/usr/bin/test", "-x", LockAuth.SYSTEMD_RUN_PATH];
            systemdRunProbe.running = true;
        }
        if (!helperChecked && !helperProbe.running) {
            helperPath = "";
            helperProbeIndex = 0;
            startNextHelperProbe();
        }
    }

    function startNextHelperProbe(): void {
        // Tras agotarse el plazo (expireProbes) el resultado ya está fijado.
        if (helperChecked)
            return;
        if (helperProbeIndex >= LockAuth.UNIX_CHKPWD_PATHS.length) {
            helperPath = "";
            helperChecked = true;
            resumeLockAfterProbe();
            return;
        }
        helperProbe.starting = true;
        helperProbe.command = ["/usr/bin/test", "-x", LockAuth.UNIX_CHKPWD_PATHS[helperProbeIndex]];
        helperProbe.running = true;
    }

    function probeUsername(): void {
        if (!probedUsername && !userProbe.running)
            userProbe.running = true;
    }

    function checkLockRecovery(): void {
        if (!Quickshell.env("WAYLAND_DISPLAY") || !Quickshell.env("SWAYSOCK"))
            return;
        if (!lockStateCheck.running)
            lockStateCheck.running = true;
    }

    function setLockMarker(active: bool): void {
        if (!Quickshell.env("WAYLAND_DISPLAY") || !Quickshell.env("SWAYSOCK"))
            return;
        const op = active ? "set" : "clear";
        if (lockStateWrite.running) {
            pendingLockMarker = op;
            return;
        }
        lockStateWrite.command = ["/usr/bin/python3", "-B", lockScreen.helper, "lock-state", op];
        lockStateWrite.running = true;
    }

    function stopAuthProcess(): void {
        authProcess.stdinEnabled = false;
        if (authProcess.running) {
            if (Number(authProcess.processId) > 0)
                authProcess.signal(9);
            else
                authProcess.running = false;
        }
    }

    function triggerFallbackLock(): void {
        lockPending = false;
        lockVerifyTimer.stop();
        lockRejected();
        if (!fallbackProcess.running)
            fallbackProcess.running = true;
    }

    function isLocked(): bool {
        return Boolean(sessionLock.locked);
    }

    function lock(): void {
        lockRequested();
        refreshWallpaper();
        if (!probedUsername)
            probeUsername();
        if (sessionLock.locked) {
            refocusRequested();
            return;
        }
        if (lockStep() === "wait") {
            // Las herramientas de autenticación se comprueban solo al bloquear la primera vez
            // (nunca al arrancar). El plazo garantiza que el bloqueo nunca queda sin hacer.
            lockAfterProbe = true;
            probeAuthTools();
            if (!probeDeadline.running)
                probeDeadline.restart();
            return;
        }
        performLock();
    }

    function lockStep(): string {
        return LockAuth.lockStep(systemdRunChecked, systemdRunAvailable, helperChecked, helperPath);
    }

    function resumeLockAfterProbe(): void {
        if (lockAfterProbe && lockStep() !== "wait")
            performLock();
    }

    // Se agotó el plazo de la comprobación: lo que no respondió cuenta como ausente y se
    // usa el bloqueo de reserva (swaylock) en vez de quedarse sin bloquear.
    function expireProbes(): void {
        if (!lockAfterProbe)
            return;
        const settled = LockAuth.settleProbes(systemdRunChecked, systemdRunAvailable, helperChecked, helperPath);
        systemdRunProbe.starting = false;
        helperProbe.starting = false;
        systemdRunAvailable = settled.systemdRunAvailable;
        systemdRunChecked = settled.systemdRunChecked;
        helperPath = settled.helperPath;
        helperChecked = settled.helperChecked;
        if (systemdRunProbe.running)
            systemdRunProbe.running = false;
        if (helperProbe.running)
            helperProbe.running = false;
        performLock();
    }

    function performLock(): void {
        lockAfterProbe = false;
        probeDeadline.stop();
        if (sessionLock.locked)
            return;
        // Solo se abre la sesión nativa con las dos herramientas comprobadas y presentes.
        if (lockStep() !== "lock") {
            errorKey = "lock.auth_unavailable";
            triggerFallbackLock();
            return;
        }
        const screens = Quickshell.screens;
        activeScreenName = focusedOutput || (screens.length > 0 ? screens[0].name : "");
        errorKey = "";
        authenticating = false;
        coolingDown = false;
        cooldownTimer.stop();
        authTimeout.stop();
        LockAuth.clear();
        unlocking = false;
        lockPending = true;
        sessionLock.locked = true;
        if (sessionLock.secure) {
            lockPending = false;
            setLockMarker(true);
        } else {
            lockVerifyTimer.restart();
        }
    }

    function clearError(): void {
        if (errorKey !== "")
            errorKey = "";
    }

    function failAuthStart(): void {
        authTimeout.stop();
        authStarting = false;
        authTimedOut = false;
        authProcess.stdinEnabled = false;
        LockAuth.clear();
        clearInputsRequested();
        authenticating = false;
        coolingDown = false;
        cooldownTimer.stop();
        errorKey = "lock.auth_unavailable";
        refocusRequested();
    }

    function failAuthAttempt(key: string, cooldownMs: int): void {
        authTimeout.stop();
        authStarting = false;
        authTimedOut = false;
        authProcess.stdinEnabled = false;
        LockAuth.clear();
        clearInputsRequested();
        authenticating = false;
        errorKey = key || "lock.failed";
        if (cooldownMs > 0) {
            coolingDown = true;
            cooldownTimer.interval = cooldownMs;
            cooldownTimer.restart();
        } else {
            coolingDown = false;
            refocusRequested();
        }
    }

    function authenticate(secret: string): void {
        if (!sessionLock.locked || authenticating || coolingDown || !secret) {
            clearInputsRequested();
            return;
        }
        // La sesión solo se abre con las herramientas ya comprobadas (performLock): sin ellas no hay orden.
        const command = systemdRunAvailable ? LockAuth.buildCommand(helperPath, currentUsername) : null;
        if (!command) {
            failAuthStart();
            return;
        }
        authenticating = true;
        authStarting = true;
        authTimedOut = false;
        errorKey = "";
        LockAuth.begin(secret);
        authProcess.command = command;
        authProcess.stdinEnabled = true;
        authTimeout.restart();
        authProcess.running = true;
    }

    Timer {
        id: cooldownTimer

        interval: LockAuth.RETRY_DELAY_MS
        repeat: false
        onTriggered: {
            lockScreen.coolingDown = false;
            if (sessionLock.locked)
                lockScreen.refocusRequested();
        }
    }

    Timer {
        id: authTimeout

        interval: LockAuth.AUTH_TIMEOUT_MS
        repeat: false
        onTriggered: {
            if (!lockScreen.authenticating)
                return;
            lockScreen.authTimedOut = true;
            LockAuth.clear();
            lockScreen.clearInputsRequested();
            if (authProcess.running && Number(authProcess.processId) > 0) {
                authProcess.stdinEnabled = false;
                authProcess.signal(9);
            } else {
                lockScreen.stopAuthProcess();
                lockScreen.failAuthAttempt("lock.failed", LockAuth.RETRY_DELAY_MS);
            }
        }
    }

    Timer {
        id: probeDeadline

        interval: LockAuth.PROBE_TIMEOUT_MS
        repeat: false
        onTriggered: lockScreen.expireProbes()
    }

    Timer {
        id: lockVerifyTimer

        interval: LockAuth.LOCK_VERIFY_MS
        repeat: false
        onTriggered: {
            if (!lockScreen.lockPending)
                return;
            if (sessionLock.locked) {
                lockScreen.lockPending = false;
                lockScreen.setLockMarker(true);
                return;
            }
            if (!sessionLock.secure)
                lockScreen.triggerFallbackLock();
        }
    }

    Process {
        id: systemdRunProbe

        property bool starting: false
        stdinEnabled: false
        onStarted: starting = false
        onRunningChanged: {
            if (!running && starting) {
                starting = false;
                lockScreen.systemdRunAvailable = false;
                lockScreen.systemdRunChecked = true;
                lockScreen.resumeLockAfterProbe();
            }
        }
        onExited: (code, status) => {
            starting = false;
            lockScreen.systemdRunAvailable = status === 0 && code === 0;
            lockScreen.systemdRunChecked = true;
            lockScreen.resumeLockAfterProbe();
        }
    }

    Process {
        id: helperProbe

        property bool starting: false
        stdinEnabled: false
        onStarted: starting = false
        onRunningChanged: {
            if (!running && starting) {
                starting = false;
                lockScreen.helperPath = "";
                lockScreen.helperChecked = true;
                lockScreen.resumeLockAfterProbe();
            }
        }
        onExited: (code, status) => {
            starting = false;
            if (status === 0 && code === 0) {
                lockScreen.helperPath = LockAuth.UNIX_CHKPWD_PATHS[lockScreen.helperProbeIndex];
                lockScreen.helperChecked = true;
                lockScreen.resumeLockAfterProbe();
                return;
            }
            lockScreen.helperProbeIndex++;
            Qt.callLater(lockScreen.startNextHelperProbe);
        }
    }

    Process {
        id: userProbe

        command: ["/usr/bin/id", "-un"]
        stdinEnabled: false
        stdout: StdioCollector { id: userOutput }
        onExited: (code, status) => {
            if (code !== 0 || status !== 0)
                return;
            const candidate = userOutput.text.trim();
            if (LockAuth.validUsername(candidate))
                lockScreen.probedUsername = candidate;
        }
    }

    Process {
        id: lockStateCheck

        command: ["/usr/bin/python3", "-B", lockScreen.helper, "lock-state", "check"]
        stdinEnabled: false
        stdout: StdioCollector { id: lockStateOutput }
        onExited: (code, status) => {
            if (code !== 0 || status !== 0)
                return;
            try {
                const parsed = JSON.parse(lockStateOutput.text);
                if (parsed && parsed.locked === true)
                    lockScreen.lock();
            } catch (error) {
            }
        }
    }

    Process {
        id: lockStateWrite

        stdinEnabled: false
        onExited: {
            if (lockScreen.pendingLockMarker !== "") {
                const nextOp = lockScreen.pendingLockMarker;
                lockScreen.pendingLockMarker = "";
                Qt.callLater(() => {
                    lockStateWrite.command = ["/usr/bin/python3", "-B", lockScreen.helper, "lock-state", nextOp];
                    lockStateWrite.running = true;
                });
            }
        }
    }

    Process {
        id: fallbackProcess

        command: ["/usr/bin/python3", "-B", lockScreen.helper, "session", "lock-fallback"]
        stdinEnabled: false
        stdout: StdioCollector { id: fallbackOutput }
        onExited: (code, status) => {
            if (code !== 0 || status !== 0) {
                lockScreen.fallbackFailed("wallpaper.lock_failed");
                return;
            }
            try {
                const parsed = JSON.parse(fallbackOutput.text);
                if (parsed && parsed.message)
                    lockScreen.fallbackFailed(parsed.message);
            } catch (error) {
                lockScreen.fallbackFailed("wallpaper.lock_failed");
            }
        }
    }

    Process {
        id: currentProcess

        command: ["/usr/bin/python3", "-B", lockScreen.helper, "current"]
        stdout: StdioCollector { id: currentOutput }
        onExited: (code, status) => {
            if (code !== 0 || status !== 0)
                return;
            try {
                const parsed = JSON.parse(currentOutput.text);
                if (parsed && parsed.current)
                    lockScreen.currentWallpapers = parsed.current;
            } catch (error) {
            }
        }
    }

    Process {
        id: authProcess

        stdinEnabled: false

        onStarted: {
            lockScreen.authStarting = false;
            const payload = LockAuth.takePayload();
            lockScreen.clearInputsRequested();
            if (payload === null) {
                stdinEnabled = false;
                lockScreen.stopAuthProcess();
                return;
            }
            write(payload);
            stdinEnabled = false;
        }

        onRunningChanged: {
            if (!running && lockScreen.authStarting)
                lockScreen.failAuthStart();
        }

        onExited: (code, status) => {
            authTimeout.stop();
            lockScreen.authStarting = false;
            stdinEnabled = false;
            LockAuth.clear();
            lockScreen.clearInputsRequested();
            if (lockScreen.authTimedOut) {
                lockScreen.failAuthAttempt("lock.failed", LockAuth.RETRY_DELAY_MS);
                return;
            }
            const verdict = LockAuth.classifyExit(code, status);
            if (verdict.ok && sessionLock.locked) {
                lockScreen.authenticating = false;
                lockScreen.coolingDown = false;
                cooldownTimer.stop();
                lockScreen.errorKey = "";
                lockScreen.unlocking = true;
                lockScreen.setLockMarker(false);
                sessionLock.locked = false;
            } else {
                lockScreen.failAuthAttempt(verdict.errorKey, verdict.cooldownMs);
            }
        }
    }

    WlSessionLock {
        id: sessionLock

        locked: false

        onSecureChanged: {
            if (secure) {
                lockScreen.lockPending = false;
                lockVerifyTimer.stop();
                lockScreen.setLockMarker(true);
            }
        }

        onLockedChanged: {
            if (!locked) {
                const rejected = !lockScreen.unlocking && lockScreen.lockPending;
                lockScreen.unlocking = false;
                lockScreen.lockPending = false;
                lockVerifyTimer.stop();
                cooldownTimer.stop();
                authTimeout.stop();
                lockScreen.coolingDown = false;
                lockScreen.authenticating = false;
                lockScreen.authStarting = false;
                lockScreen.authTimedOut = false;
                lockScreen.errorKey = "";
                LockAuth.clear();
                lockScreen.clearInputsRequested();
                lockScreen.stopAuthProcess();
                if (rejected)
                    lockScreen.triggerFallbackLock();
            }
        }

        surface: Component {
            WlSessionLockSurface {
                id: surface

                color: lockScreen.opaqueBackgroundColor

                Rectangle {
                    id: surfaceRoot

                    readonly property bool isActiveScreen: surface.screen
                        ? surface.screen.name === lockScreen.effectiveActiveScreen : false

                    anchors.fill: parent
                    color: lockScreen.opaqueBackgroundColor

                    Image {
                        id: wallpaperImage

                        anchors.fill: parent
                        visible: false
                        asynchronous: true
                        cache: true
                        smooth: true
                        source: surfaceRoot.width > 0 && surfaceRoot.height > 0 ? lockScreen.backgroundUrl : ""
                        sourceSize.width: Math.max(1, Math.min(960, Math.round(surfaceRoot.width / 2)))
                        sourceSize.height: Math.max(1, Math.min(540, Math.round(surfaceRoot.height / 2)))
                        fillMode: lockScreen.backgroundMode === "fit" ? Image.PreserveAspectFit
                            : lockScreen.backgroundMode === "center" ? Image.Pad
                            : lockScreen.backgroundMode === "tile" ? Image.Tile
                            : Image.PreserveAspectCrop
                    }

                    MultiEffect {
                        anchors.fill: parent
                        visible: wallpaperImage.status === Image.Ready
                        source: wallpaperImage.status === Image.Ready ? wallpaperImage : null
                        blurEnabled: true
                        blur: 1.0
                        blurMax: 64
                        autoPaddingEnabled: false
                    }

                    Rectangle {
                        anchors.fill: parent
                        color: Qt.rgba(0, 0, 0, 0.35)
                    }

                    MouseArea {
                        anchors.fill: parent
                        onPressed: mouse => {
                            if (surface.screen)
                                lockScreen.activeScreenName = surface.screen.name;
                            if (lockBox.visible)
                                lockBox.focusInput();
                            mouse.accepted = false;
                        }
                    }

                    LockBox {
                        id: lockBox

                        anchors.centerIn: parent
                        visible: surfaceRoot.isActiveScreen
                        active: surfaceRoot.isActiveScreen
                        authenticating: lockScreen.authenticating || lockScreen.coolingDown
                        errorText: lockScreen.errorKey ? I18n.t(lockScreen.errorKey) : ""
                        onSubmitted: secret => lockScreen.authenticate(secret)
                        onEdited: lockScreen.clearError()
                    }

                    Connections {
                        target: surfaceRoot.Window.window
                        ignoreUnknownSignals: true

                        function onActiveChanged(): void {
                            if (surfaceRoot.Window.active && surface.screen) {
                                lockScreen.activeScreenName = surface.screen.name;
                                lockBox.focusInput();
                            }
                        }
                    }

                    Connections {
                        target: lockScreen

                        function onClearInputsRequested(): void {
                            lockBox.clear();
                        }

                        function onRefocusRequested(): void {
                            if (surfaceRoot.isActiveScreen)
                                lockBox.focusInput();
                        }
                    }
                }
            }
        }
    }
}
