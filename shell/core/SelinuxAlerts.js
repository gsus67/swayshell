.pragma library
.import "SelinuxContexts.js" as Contexts

// Pure helpers of the SELinux denial alerts: the shape of the helper's answer, the typed fields of a
// suggestion and the exact commands a preview may show. The helper validates every request again;
// these checks only make the interface drop a malformed answer and refuse a preview that is not the
// command of the fix on screen.

const maxAlerts = 200;
const maxSuggestions = 20;
const responseLimit = 16777216;
const installHint = "sudo dnf install setroubleshoot-server";
// What the helper runs to read the alerts (as the user), shown before it runs.
const readCommand = "/usr/bin/sealert -l '*'";
const kinds = ["safe", "advanced", "discarded"];
const listKeys = ["", "selinux.alert.more_alerts", "selinux.alert.more_suggestions"];
const normalizationRule = /^selinux\.alert\.norm_[a-z_]{1,64}$/;
const reasonRule = /^selinux\.alert\.reason_[a-z_]{1,64}$/;
const rejectedReason = "selinux.alert.reason_rejected";
const homeReason = "selinux.alert.reason_home";
const nameRule = /^[A-Za-z][A-Za-z0-9_]{0,127}$/;
// The longest text of each field of an alert (twice what the helper keeps: characters outside the
// basic plane count as two here).
const textLimits = {source: 512, permission: 128, class: 128, target: 1024, advice: 800};
const optionalTexts = ["plugin", "firstSeen", "lastSeen"];
const maxOriginal = 8192;

function isText(value) {
    return typeof value === "string";
}

function isObject(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
}

function validName(name) {
    return isText(name) && nameRule.test(name);
}

function isSwitch(value) {
    return value === "on" || value === "off";
}

// A copy with only the typed fields of one of the four operations, each validated, or null.
function fieldsOf(fields) {
    if (!isObject(fields))
        return null;
    switch (fields.operation) {
    case "boolean":
        return validName(fields.name) && isSwitch(fields.value) && typeof fields.persistent === "boolean"
            ? {operation: "boolean", name: fields.name, value: fields.value, persistent: fields.persistent} : null;
    case "restorecon":
        return Contexts.validPath(fields.path) && typeof fields.recursive === "boolean"
            ? {operation: "restorecon", path: fields.path, recursive: fields.recursive} : null;
    case "fcontext":
        return Contexts.validPattern(fields.pattern) && Contexts.validFileType(fields.type)
                && !Contexts.exposesHome(fields.pattern, fields.type)
            ? {operation: "fcontext", pattern: fields.pattern, type: fields.type} : null;
    case "port":
        return Contexts.validProtocol(fields.protocol) && Contexts.validPort(fields.port)
            && Contexts.validPortType(fields.type)
            ? {operation: "port", protocol: fields.protocol, port: fields.port, type: fields.type} : null;
    }
    return null;
}

// Why fields that did not pass are only shown: a type that would open a home has its own reason.
function rejectionOf(fields) {
    return isObject(fields) && fields.operation === "fcontext" && Contexts.validPattern(fields.pattern)
            && Contexts.validFileType(fields.type) && Contexts.exposesHome(fields.pattern, fields.type)
        ? homeReason : rejectedReason;
}

// One suggestion, or null. One marked safe whose fields do not pass is only shown, with the reason.
function suggestionOf(entry) {
    if (!isObject(entry) || kinds.indexOf(entry.kind) < 0 || !isText(entry.original)
            || entry.original.length > maxOriginal || !Array.isArray(entry.normalizations)
            || entry.normalizations.length > 8
            || !entry.normalizations.every(key => isText(key) && normalizationRule.test(key))
            || !(entry.reason === null || (isText(entry.reason) && reasonRule.test(entry.reason))))
        return null;
    const fields = entry.kind === "safe" ? fieldsOf(entry.fields) : null;
    const rejected = entry.kind === "safe" && fields === null;
    return {
        kind: rejected ? "advanced" : entry.kind,
        fields: fields,
        normalizations: entry.normalizations.slice(),
        reason: rejected ? rejectionOf(entry.fields) : entry.reason,
        original: entry.original,
        copyable: entry.copyable === true
    };
}

function alertOf(entry, index) {
    if (!isObject(entry) || entry.id !== index || typeof entry.labelRule !== "boolean"
            || !Array.isArray(entry.suggestions) || entry.suggestions.length > maxSuggestions)
        return null;
    const alert = {id: index, labelRule: entry.labelRule};
    for (const name of Object.keys(textLimits)) {
        if (!isText(entry[name]) || entry[name].length > textLimits[name])
            return null;
        alert[name] = entry[name];
    }
    for (const name of optionalTexts) {
        if (!(entry[name] === null || (isText(entry[name]) && entry[name].length <= 128)))
            return null;
        alert[name] = entry[name];
    }
    const count = entry.count;
    const confidence = entry.confidence;
    if (!(count === null || (Number.isInteger(count) && count >= 0 && count <= 999999999))
            || !(confidence === null || (typeof confidence === "number" && confidence >= 0 && confidence <= 100)))
        return null;
    alert.count = count;
    alert.confidence = confidence;
    alert.suggestions = entry.suggestions.map(suggestionOf);
    return alert.suggestions.indexOf(null) < 0 ? alert : null;
}

// {alerts, total, truncated, messageKey} of a good answer of `alerts`, or null.
function parseAlerts(parsed) {
    if (!isObject(parsed) || parsed.ok !== true || parsed.status !== "ok" || listKeys.indexOf(parsed.messageKey) < 0
            || !Array.isArray(parsed.alerts) || parsed.alerts.length > maxAlerts
            || parsed.total !== parsed.alerts.length || typeof parsed.truncated !== "boolean")
        return null;
    const alerts = parsed.alerts.map(alertOf);
    if (alerts.indexOf(null) >= 0)
        return null;
    return {alerts: alerts, total: parsed.total, truncated: parsed.truncated, messageKey: parsed.messageKey};
}

// The request of the file contexts page that makes the same change as a fix, or null (a boolean and
// the mode have none).
function requestOf(fields) {
    switch (fields.operation) {
    case "restorecon":
        return {action: "relabel", path: fields.path, scope: fields.recursive ? "recursive" : "single"};
    case "fcontext":
        return {action: "set-context", pattern: fields.pattern, type: fields.type,
                relabelPath: Contexts.patternBase(fields.pattern)};
    case "port":
        return {action: "set-port", protocol: fields.protocol, port: fields.port, type: fields.type};
    }
    return null;
}

// The steps ([program, arguments]) of a fix; "enforcing" is the only change of mode.
function stepsOf(fields) {
    switch (fields.operation) {
    case "boolean":
        return [["setsebool", (fields.persistent ? ["-P"] : []).concat([fields.name, fields.value])]];
    case "enforcing":
        return [["setenforce", ["1"]]];
    }
    const request = requestOf(fields);
    return request === null ? [] : Contexts.stepsFor(request, false);
}

// What can be asked for again after a partial or uncertain fix, as requests of the file contexts page.
// `answer` is the partial answer of the helper: only what belongs to the same rule is taken from it.
// With a null `answer` nothing is known, so it is the whole change (the preflight refuses what is
// already there) and the relabel that follows it.
function retriesOf(fields, answer) {
    const request = requestOf(fields);
    if (request === null)
        return {retry: null, relabelRetry: null};
    if (answer === null)
        // The number of steps only matters for a removal, which no fix is.
        return {retry: request, relabelRetry: Contexts.relabelAfter(request, 0)};
    const retry = answer.retry ?? null;
    const relabel = answer.relabelRetry ?? null;
    return {retry: Contexts.retryMatches(retry, request) ? retry : null,
        relabelRetry: relabel && relabel.action === "relabel" && Contexts.retryMatches(relabel, request)
            ? relabel : null};
}

function commandsMatch(commands, steps) {
    return Array.isArray(commands) && steps.length > 0 && commands.length === steps.length
        && steps.every((step, index) => Contexts.lineMatches(commands[index], step));
}

// The reversion the helper typed: nothing, or the opposite of the same fix.
function revertMatches(revert, fields) {
    if (revert === null || revert === undefined)
        return true;
    switch (fields.operation) {
    case "boolean":
        return isObject(revert) && revert.action === "set-boolean" && revert.name === fields.name
            && isSwitch(revert.value) && revert.value !== fields.value
            && revert.scope === (fields.persistent ? "permanent" : "session");
    case "fcontext":
        return Contexts.revertMatches(revert, {action: "set-context", pattern: fields.pattern});
    case "port":
        return Contexts.revertMatches(revert, {action: "set-port", protocol: fields.protocol, port: fields.port});
    }
    return false;
}

function appliedKeyOf(fields) {
    const keys = {boolean: "selinux.boolean_applied", restorecon: "selinux.relabel_applied",
        fcontext: "selinux.context_relabeled", port: "selinux.port_applied",
        enforcing: "selinux.enforcing_applied"};
    return keys[fields.operation] || "";
}

// The seconds the helper may take, with every step it may run.
function deadlineSeconds(fields) {
    switch (fields.operation) {
    case "boolean":
        return fields.persistent ? 160 : 75;
    case "restorecon":
        return Contexts.relabelSeconds;
    case "fcontext":
        // The rule and its relabel read the mode before each: one more read than the margin includes.
        return Contexts.ruleSeconds + Contexts.readSeconds + Contexts.relabelSeconds;
    case "port":
        return Contexts.ruleSeconds;
    }
    return 75;
}
