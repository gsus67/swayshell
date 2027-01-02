// Transient in-memory handoff and argv builder for lock-screen authentication.
// Passwords are never persisted, logged, or placed in argv or environment.
var SYSTEMD_RUN_PATH = "/usr/bin/systemd-run";
var UNIX_CHKPWD_PATHS = ["/usr/bin/unix_chkpwd", "/usr/sbin/unix_chkpwd"];
var MAX_USERNAME_LENGTH = 256;
// Caracteres no permitidos en nombres NSS/passwd: control, espacios, "/" y ":".
// El nombre se pasa como argumento directo (sin shell), así que se admiten
// mayúsculas, puntos y nombres de dominio (p. ej. usuario@dominio).
var INVALID_USERNAME_CHAR_RE = /[\x00-\x1f\x7f-\x9f\s\/:]/;
var ALL_DIGITS_RE = /^[0-9]+$/;
var RETRY_DELAY_MS = 2000;
// unix_chkpwd sale con PAM_AUTH_ERR cuando rechaza la contraseña; otro final es un fallo técnico.
var PAM_AUTH_ERR = 7;
var AUTH_TIMEOUT_MS = 10000;
// Plazo de la comprobación de herramientas al bloquear (pasado el cual se recurre al respaldo),
// plazo del respaldo (pasado el cual se toma el bloqueo nativo) y espera del compositor tras
// tomar el bloqueo nativo. `swayshellctl lock` espera más que TOOLS_TIMEOUT_MS (lib/swayshell/wallpapers.py).
var TOOLS_TIMEOUT_MS = 2000;
var FALLBACK_TIMEOUT_MS = 3000;
var LOCK_VERIFY_MS = 500;

var _pending = "";
var _sent = false;

function validUsername(name) {
    if (typeof name !== "string" || name.length === 0 || name.length > MAX_USERNAME_LENGTH)
        return false;
    if (name === "." || name === ".." || name[0] === "-")
        return false;
    if (ALL_DIGITS_RE.test(name))
        return false;
    return !INVALID_USERNAME_CHAR_RE.test(name);
}

function resolveUsername(probedUser, userEnv, lognameEnv) {
    const candidates = [probedUser, userEnv, lognameEnv];
    for (let i = 0; i < candidates.length; i++) {
        const candidate = typeof candidates[i] === "string" ? candidates[i].trim() : "";
        if (validUsername(candidate))
            return candidate;
    }
    return "";
}

function authToolsMissing(systemdRunChecked, systemdRunAvailable, helperChecked, helperPath) {
    return (Boolean(systemdRunChecked) && !systemdRunAvailable)
        || (Boolean(helperChecked) && !validHelperPath(helperPath));
}

// Qué debe hacer el bloqueo según las comprobaciones hechas hasta ahora:
// "fallback" si ya falta una herramienta o no hay nombre de usuario válido tras
// comprobarlo, "lock" si las herramientas están presentes y hay nombre válido,
// "wait" si aún falta alguna comprobación.
function lockStep(systemdRunChecked, systemdRunAvailable, helperChecked, helperPath, usernamePending, username) {
    if (authToolsMissing(systemdRunChecked, systemdRunAvailable, helperChecked, helperPath))
        return "fallback";
    if (username !== undefined && !validUsername(username))
        return Boolean(usernamePending) ? "wait" : "fallback";
    return Boolean(systemdRunChecked) && Boolean(helperChecked) ? "lock" : "wait";
}

function validHelperPath(path) {
    return typeof path === "string" && UNIX_CHKPWD_PATHS.indexOf(path) !== -1;
}

function buildCommand(helperPath, username, runnerPath) {
    const runner = runnerPath === undefined ? SYSTEMD_RUN_PATH : runnerPath;
    if (runner !== SYSTEMD_RUN_PATH)
        return null;
    if (!validHelperPath(helperPath) || !validUsername(username))
        return null;
    return [
        runner,
        "--user",
        "--pipe",
        "--quiet",
        "--collect",
        "--wait",
        "--",
        helperPath,
        username,
        "nonull",
    ];
}

function begin(secret) {
    _pending = typeof secret === "string" ? secret : "";
    _sent = false;
}

function takePayload() {
    if (_sent || _pending === "") {
        _pending = "";
        return null;
    }
    const payload = _pending + "\0";
    _pending = "";
    _sent = true;
    return payload;
}

function clear() {
    _pending = "";
    _sent = false;
}

function classifyExit(exitCode, exitStatus) {
    if (exitStatus === 0 && exitCode === 0) {
        return {
            ok: true,
            errorKey: "",
            cooldownMs: 0,
        };
    }
    return {
        ok: false,
        errorKey: exitStatus === 0 && exitCode === PAM_AUTH_ERR ? "lock.failed" : "lock.verify_error",
        cooldownMs: RETRY_DELAY_MS,
    };
}
