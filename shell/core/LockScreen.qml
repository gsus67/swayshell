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
    // Marca propia de «`id -un` aún cuenta»: la apaga su plazo aunque el proceso
    // tarde en morir, para que un `id -un` que no muere no bloquee la verificación.
    property bool usernamePending: false
    property bool authStarting: false
    property bool authTimedOut: false
    property bool lockPending: false
    property bool lockAwaitingTools: false
    property bool nativeLastResort: false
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
    // El respaldo (swaylock) terminó con la sesión bloqueada: quien necesite saberlo no espera a `secure`.
    signal fallbackLocked()
    signal clearInputsRequested()
    signal refocusRequested()

    // Regla 2 (#323): al arrancar solo se lanza lo imprescindible. Recuperar un
    // bloqueo pendiente tras un fallo es de seguridad y no puede esperar al primer
    // bloqueo: si el shell cayó con la sesión bloqueada, ha de volver a bloquearla
    // sin que nadie lo pida, así que `lock-state check` sigue lanzándose aquí. El
    // nombre de usuario (`id -un`) solo hace falta para verificar una contraseña,
    // y eso exige antes un bloqueo: lo lanza lock() (también el de la recuperación),
    // antes de las comprobaciones de herramientas, y authenticate() no verifica
    // mientras siga en curso.
    Component.onCompleted: {
        refreshWallpaper();
        checkLockRecovery();
    }

    onSystemdRunCheckedChanged: continueLock()
    onHelperCheckedChanged: continueLock()
    onUsernamePendingChanged: continueLock()

    Component.onDestruction: {
        cooldownTimer.stop();
        authTimeout.stop();
        lockVerifyTimer.stop();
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
        // Con el índice avanzado, la siguiente ruta ya está en camino.
        if (!helperChecked && !helperProbe.running && helperProbeIndex === 0)
            startNextHelperProbe();
    }

    function startNextHelperProbe(): void {
        if (helperProbeIndex >= LockAuth.UNIX_CHKPWD_PATHS.length) {
            helperPath = "";
            helperChecked = true;
            return;
        }
        helperProbe.starting = true;
        helperProbe.command = ["/usr/bin/test", "-x", LockAuth.UNIX_CHKPWD_PATHS[helperProbeIndex]];
        helperProbe.running = true;
    }

    // Solo lo lanza lock(), nunca el arranque (#323).
    function probeUsername(): void {
        // Un `id -un` abandonado que sigue vivo no se relanza: su salida se ignora y
        // mientras tanto se recurre a $USER/$LOGNAME.
        if (probedUsername || userProbe.running)
            return;
        userProbe.abandoned = false;
        userProbe.starting = true;
        usernamePending = true;
        userProbe.running = true;
    }

    // Vencido el plazo, `id -un` deja de contar y se mata (SIGKILL si ya tiene pid):
    // su salida tardía no cambia el nombre.
    function abandonUsernameProbe(): void {
        usernamePending = false;
        if (!userProbe.running)
            return;
        userProbe.abandoned = true;
        if (Number(userProbe.processId) > 0)
            userProbe.signal(9);
        else
            userProbe.running = false;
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

    // lastResort: aún no se ha pedido el bloqueo nativo; se toma si el respaldo
    // no puede actuar o no termina a tiempo. Tras un rechazo de Sway no se reintenta.
    function triggerFallbackLock(lastResort: bool): void {
        lockAwaitingTools = false;
        lockPending = false;
        nativeLastResort = lastResort;
        lockVerifyTimer.stop();
        lockRejected();
        if (fallbackProcess.abandoned)
            fallbackProcess.retry = true;
        else
            startFallback();
    }

    function startFallback(): void {
        if (!fallbackProcess.running) {
            fallbackProcess.starting = true;
            fallbackProcess.running = true;
        }
    }

    // Detiene un respaldo pendiente. Basta con matar este proceso: la unidad que
    // lanza swaylock comprueba antes que quien lo pidió siga vivo (lock_exec.py).
    function stopFallback(): void {
        fallbackProcess.retry = false;
        if (!fallbackProcess.running)
            return;
        fallbackProcess.abandoned = true;
        if (Number(fallbackProcess.processId) > 0)
            fallbackProcess.signal(9);
        else
            fallbackProcess.running = false;
    }

    // El resultado de un respaldo detenido no cuenta; si entretanto hizo falta
    // otro, se lanza al salir este.
    function fallbackEnded(failure: string): void {
        if (!fallbackProcess.abandoned) {
            finishFallback(failure);
            return;
        }
        fallbackProcess.abandoned = false;
        if (fallbackProcess.retry) {
            fallbackProcess.retry = false;
            Qt.callLater(lockScreen.startFallback);
        }
    }

    function finishFallback(failure: string): void {
        const lastResort = nativeLastResort;
        nativeLastResort = false;
        if (!failure)
            fallbackLocked();
        // Ya bloqueada por otro intento: el fallo del respaldo no deja nada pendiente.
        if (!failure || sessionLock.locked)
            return;
        if (!lastResort) {
            fallbackFailed(failure);
            return;
        }
        lockRequested();
        takeNativeLock();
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
        lockPending = true;
        lockAwaitingTools = true;
        if (!systemdRunChecked || !helperChecked)
            probeAuthTools();
        continueLock();
    }

    // Sin las herramientas de autenticación o sin nombre de usuario válido el
    // bloqueo nativo no se podría deshacer: la primera vez espera a comprobarlos
    // antes de bloquear, con un plazo tras el que recurre al respaldo. Si ya
    // consta que falta algo, no espera al resto (LockAuth.lockStep).
    function continueLock(): void {
        if (!lockAwaitingTools)
            return;
        const step = LockAuth.lockStep(
            systemdRunChecked, systemdRunAvailable, helperChecked, helperPath,
            usernamePending, currentUsername
        );
        if (step === "fallback") {
            errorKey = "lock.auth_unavailable";
            triggerFallbackLock(true);
            return;
        }
        if (step === "lock") {
            stopFallback();
            takeNativeLock();
        }
    }

    function takeNativeLock(): void {
        lockAwaitingTools = false;
        nativeLastResort = false;
        if (sessionLock.locked)
            return;
        const screens = Quickshell.screens;
        activeScreenName = focusedOutput || (screens.length > 0 ? screens[0].name : "");
        errorKey = (LockAuth.authToolsMissing(systemdRunChecked, systemdRunAvailable, helperChecked, helperPath)
            || (!usernamePending && !LockAuth.validUsername(currentUsername)))
            ? "lock.auth_unavailable" : "";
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

    // Lo escrito durante la pausa no borra el motivo del fallo: Intro aún no envía.
    function clearError(): void {
        if (!coolingDown && errorKey !== "")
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
        // `id -un` manda sobre $USER y $LOGNAME: mientras responde (como mucho
        // TOOLS_TIMEOUT_MS, luego se detiene y se recurre a ellos) no se verifica contra
        // un nombre no confirmado. La contraseña no se conserva: se descarta y se avisa
        // para que se escriba de nuevo.
        if (!probedUsername && usernamePending) {
            errorKey = "lock.username_pending";
            clearInputsRequested();
            refocusRequested();
            return;
        }
        // Tras el último recurso puede seguir sin responder una comprobación: se prueba
        // la ruta pendiente, para que la sesión se pueda desbloquear.
        const effectiveHelper = helperPath || (!helperChecked ? LockAuth.UNIX_CHKPWD_PATHS[helperProbeIndex] : "");
        const runnerReady = systemdRunAvailable || !systemdRunChecked;
        const command = runnerReady ? LockAuth.buildCommand(effectiveHelper, currentUsername) : null;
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
                lockScreen.failAuthAttempt("lock.verify_timeout", LockAuth.RETRY_DELAY_MS);
            }
        }
    }

    // Repetir el bloqueo durante la espera no alarga el plazo.
    Timer {
        interval: LockAuth.TOOLS_TIMEOUT_MS
        running: lockScreen.lockAwaitingTools
        onTriggered: {
            lockScreen.errorKey = "lock.auth_unavailable";
            lockScreen.triggerFallbackLock(true);
        }
    }

    // `id -un` colgado (NSS/sssd) no puede dejar la sesión sin poder desbloquearse:
    // vencido el plazo se detiene y la verificación recurre a $USER/$LOGNAME.
    Timer {
        interval: LockAuth.TOOLS_TIMEOUT_MS
        running: lockScreen.usernamePending
        onTriggered: lockScreen.abandonUsernameProbe()
    }

    // Un respaldo que no termina no deja la sesión abierta.
    Timer {
        interval: LockAuth.FALLBACK_TIMEOUT_MS
        running: lockScreen.nativeLastResort
        onTriggered: {
            lockScreen.stopFallback();
            lockScreen.lockRequested();
            lockScreen.takeNativeLock();
        }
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
                lockScreen.triggerFallbackLock(false);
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
            }
        }
        onExited: (code, status) => {
            starting = false;
            lockScreen.systemdRunAvailable = status === 0 && code === 0;
            lockScreen.systemdRunChecked = true;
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
            }
        }
        onExited: (code, status) => {
            starting = false;
            if (status === 0 && code === 0) {
                lockScreen.helperPath = LockAuth.UNIX_CHKPWD_PATHS[lockScreen.helperProbeIndex];
                lockScreen.helperChecked = true;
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
        property bool starting: false
        property bool abandoned: false
        onStarted: starting = false
        onRunningChanged: {
            if (!running && starting) {
                starting = false;
                lockScreen.usernamePending = false;
            }
        }
        onExited: (code, status) => {
            starting = false;
            if (abandoned) {
                abandoned = false;
                return;
            }
            if (code === 0 && status === 0) {
                const candidate = userOutput.text.trim();
                if (LockAuth.validUsername(candidate))
                    lockScreen.probedUsername = candidate;
            }
            lockScreen.usernamePending = false;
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

        property bool starting: false
        property bool abandoned: false
        property bool retry: false

        // Sin "session": no escribe nada protegido y este es el proceso que se detiene.
        command: ["/usr/bin/python3", "-B", lockScreen.helper, "lock-fallback"]
        stdinEnabled: false
        stdout: StdioCollector { id: fallbackOutput }
        onStarted: starting = false
        onRunningChanged: {
            if (!running && starting) {
                starting = false;
                lockScreen.fallbackEnded("wallpaper.lock_failed");
            }
        }
        onExited: (code, status) => {
            starting = false;
            if (code !== 0 || status !== 0) {
                lockScreen.fallbackEnded("wallpaper.lock_failed");
                return;
            }
            let failure = "wallpaper.lock_failed";
            try {
                const parsed = JSON.parse(fallbackOutput.text);
                failure = parsed?.message ?? "";
            } catch (error) {
            }
            lockScreen.fallbackEnded(failure);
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
                lockScreen.failAuthAttempt("lock.verify_timeout", LockAuth.RETRY_DELAY_MS);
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
                    lockScreen.triggerFallbackLock(false);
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
                        authenticating: lockScreen.authenticating
                        coolingDown: lockScreen.coolingDown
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
