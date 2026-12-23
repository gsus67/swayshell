// Transient in-memory handoff and argv builder for lock-screen authentication.
// Passwords are never persisted, logged, or placed in argv or environment.
var SYSTEMD_RUN_PATH = "/usr/bin/systemd-run";
var UNIX_CHKPWD_PATHS = ["/usr/bin/unix_chkpwd", "/usr/sbin/unix_chkpwd"];
var USERNAME_RE = /^[a-z_][a-z0-9_-]*\$?$/;
var RETRY_DELAY_MS = 2000;
var AUTH_TIMEOUT_MS = 10000;
var TOOLS_TIMEOUT_MS = 2000;
var FALLBACK_TIMEOUT_MS = 3000;

var _pending = "";
var _sent = false;

function validUsername(name) {
    return typeof name === "string" && name.length > 0 && name.length <= 64 && USERNAME_RE.test(name);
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
        errorKey: "lock.failed",
        cooldownMs: RETRY_DELAY_MS,
    };
}
