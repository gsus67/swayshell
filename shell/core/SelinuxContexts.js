.pragma library

// Pure helpers of the SELinux file contexts and ports page: the closed lists, the same checks the
// helper (lib/swayshell/selinux.py) makes, and the exact commands a preview may show. The helper
// validates every request again; these checks only keep a malformed one from being sent and make the
// interface refuse a preview that is not the command of the request on screen.

const fileTypes = ["httpd_sys_content_t", "httpd_sys_rw_content_t", "httpd_cache_t", "samba_share_t",
    "public_content_t", "public_content_rw_t", "user_home_t", "container_file_t", "virt_image_t"];
const portTypes = ["ssh_port_t", "http_port_t", "dns_port_t", "smtp_port_t", "vnc_port_t", "syncthing_port_t"];
const protocols = ["tcp", "udp"];
const roots = [["srv"], ["mnt"], ["media"], ["var", "www"], ["home"]];
const criticalFirst = ["etc", "usr", "bin", "sbin", "lib", "lib64", "boot", "dev", "proc", "sys", "run"];
const suffix = "(/.*)?";
const maxPath = 4096;
const maxLocalPorts = 1024;
const componentRule = /^[A-Za-z0-9._@+-]{1,255}$/;
const typeRule = /^[A-Za-z][A-Za-z0-9_]{0,127}$/;

// The seconds the helper allows a rule step (semanage) and a relabel step (restorecon).
const ruleSeconds = 160;
const relabelSeconds = 300;
// The seconds the helper allows the read of the local port rules.
const loadSeconds = 75;

function isText(value) {
    return typeof value === "string";
}

// The components of an absolute path strictly below one of the allowed roots, or null.
function components(path) {
    if (!isText(path) || path.length > maxPath || path.charAt(0) !== "/")
        return null;
    const parts = path.slice(1).split("/");
    for (const part of parts) {
        if (!componentRule.test(part) || part === "." || part === ".." || part.indexOf(".+") >= 0)
            return null;
    }
    if (criticalFirst.indexOf(parts[0]) >= 0)
        return null;
    for (const root of roots) {
        if (parts.length > root.length && root.every((name, index) => parts[index] === name))
            return parts;
    }
    return null;
}

function validPath(path) {
    return components(path) !== null;
}

// {base, suffix: bool} of a rule text.
function splitPattern(pattern) {
    if (isText(pattern) && pattern.length > suffix.length && pattern.endsWith(suffix))
        return {base: pattern.slice(0, pattern.length - suffix.length), suffix: true};
    return {base: pattern, suffix: false};
}

// A path of the grammar, with at most the one suffix and no `+` (it repeats a character in the
// regular expression semanage reads).
function validPattern(pattern) {
    if (!isText(pattern) || pattern.length > maxPath)
        return false;
    const split = splitPattern(pattern);
    return components(split.base) !== null && split.base.indexOf("+") < 0;
}

function patternBase(pattern) {
    return validPattern(pattern) ? splitPattern(pattern).base : "";
}

// `path` is the base of `pattern` or lies below it (never wider).
function pathInside(path, pattern) {
    const inside = components(path);
    const wanted = components(patternBase(pattern));
    return inside !== null && wanted !== null && wanted.every((name, index) => inside[index] === name);
}

function validFileType(type) {
    return fileTypes.indexOf(type) >= 0;
}

function validPortType(type) {
    return portTypes.indexOf(type) >= 0;
}

function validProtocol(protocol) {
    return protocols.indexOf(protocol) >= 0;
}

function portNumber(token) {
    if (!/^[1-9][0-9]{0,4}$/.test(token))
        return 0;
    const number = Number(token);
    return number >= 1 && number <= 65535 ? number : 0;
}

// `N` (1-65535) or `N-M` with N < M, no sign and no leading zeros.
function validPort(port) {
    if (!isText(port))
        return false;
    const dash = port.indexOf("-");
    if (dash < 0)
        return portNumber(port) > 0;
    const first = portNumber(port.slice(0, dash));
    const last = portNumber(port.slice(dash + 1));
    return first > 0 && last > 0 && first < last;
}

// A single port the cross-link to the firewall can carry: ranges are not prefilled.
function singlePort(port) {
    return validPort(port) && port.indexOf("-") < 0;
}

function sameKeys(request, names) {
    const keys = Object.keys(request).sort();
    return keys.length === names.length && names.slice().sort().every((name, index) => name === keys[index]);
}

// The shapes of a request the page makes (the same fields the helper's `revert` and `retry` use).
function validRequest(request) {
    if (!request || typeof request !== "object" || Array.isArray(request) || !isText(request.action))
        return false;
    switch (request.action) {
    case "set-context":
        return sameKeys(request, ["action", "pattern", "type", "relabelPath"]) && validPattern(request.pattern)
            && validFileType(request.type)
            && (request.relabelPath === null || (validPath(request.relabelPath)
                && pathInside(request.relabelPath, request.pattern)));
    case "remove-context":
        return sameKeys(request, ["action", "pattern"]) && validPattern(request.pattern);
    case "relabel":
        return sameKeys(request, ["action", "path", "scope"]) && validPath(request.path)
            && (request.scope === "recursive" || request.scope === "single");
    case "set-port":
        return sameKeys(request, ["action", "protocol", "port", "type"]) && validProtocol(request.protocol)
            && validPort(request.port) && validPortType(request.type);
    case "remove-port":
        return sameKeys(request, ["action", "protocol", "port"]) && validProtocol(request.protocol)
            && validPort(request.port);
    case "list-local-ports":
        return sameKeys(request, ["action"]);
    }
    return false;
}

function requestKey(request) {
    return JSON.stringify(request);
}

function sameRequest(first, second) {
    return Boolean(first) && Boolean(second) && requestKey(first) === requestKey(second);
}

// What the user sees of a request as text parameters, never a command.
function describe(request) {
    switch (request.action) {
    case "set-context":
        return {pattern: request.pattern, type: request.type, path: request.relabelPath || ""};
    case "remove-context":
        return {pattern: request.pattern};
    case "relabel":
        return {path: request.path};
    case "set-port":
        return {protocol: request.protocol, port: request.port, type: request.type};
    case "remove-port":
        return {protocol: request.protocol, port: request.port};
    }
    return {};
}

// ---- Rules of the ports (the list the helper handed back) ---------------------------------------

// A list of {type, protocol, port} that the helper may hand back, or null if it is not one.
function validRules(rules) {
    if (!Array.isArray(rules) || rules.length > maxLocalPorts)
        return null;
    const seen = {};
    const list = [];
    for (const rule of rules) {
        if (!rule || typeof rule !== "object" || Array.isArray(rule) || !sameKeys(rule, ["type", "protocol", "port"])
                || !isText(rule.type) || !typeRule.test(rule.type) || !validProtocol(rule.protocol)
                || !validPort(rule.port))
            return null;
        const key = rule.protocol + "/" + rule.port;
        if (seen[key] === true)
            return null;
        seen[key] = true;
        list.push({type: rule.type, protocol: rule.protocol, port: rule.port});
    }
    return list;
}

function withRule(rules, rule) {
    return rules.filter(entry => entry.protocol !== rule.protocol || entry.port !== rule.port).concat([rule]);
}

function withoutRule(rules, protocol, port) {
    return rules.filter(entry => entry.protocol !== protocol || entry.port !== port);
}

function filterRules(rules, query) {
    const text = String(query || "").trim().toLowerCase();
    if (text === "")
        return rules.slice();
    return rules.filter(rule => (rule.type + " " + rule.protocol + " " + rule.port).toLowerCase().indexOf(text) >= 0);
}

// ---- Arguments and the exact commands -----------------------------------------------------------

// The arguments the helper takes after the action name. `rules` (a list or null) is the last JSON
// argument of the port actions: the preflight compares the request with it, nothing more.
function cliArguments(request, rules) {
    const json = Array.isArray(rules) ? [JSON.stringify(rules)] : [];
    switch (request.action) {
    case "set-context":
        return request.relabelPath ? [request.pattern, request.type, request.relabelPath]
            : [request.pattern, request.type];
    case "remove-context":
        return [request.pattern];
    case "relabel":
        return [request.path, request.scope];
    case "set-port":
        return [request.protocol, request.port, request.type].concat(json);
    case "remove-port":
        return [request.protocol, request.port].concat(json);
    }
    return [];
}

// shlex.quote: a word of only these characters stays as it is, anything else goes in single quotes.
function quote(text) {
    const word = String(text);
    if (word !== "" && /^[A-Za-z0-9_@%+=:,./-]+$/.test(word))
        return word;
    return "'" + word.split("'").join("'\"'\"'") + "'";
}

// The regular expression semanage receives: each `.` of the path is escaped.
function fcontextRegex(pattern) {
    const split = splitPattern(pattern);
    return split.base.split(".").join("\\.") + (split.suffix ? suffix : "");
}

// The steps a request may show, as [program, arguments]: the exact argv after pkexec.
function stepsFor(request, withRelabel) {
    switch (request.action) {
    case "set-context": {
        const steps = [["semanage", ["fcontext", "-a", "-t", request.type, fcontextRegex(request.pattern)]]];
        if (request.relabelPath)
            steps.push(["restorecon", ["-R", request.relabelPath]]);
        return steps;
    }
    case "remove-context": {
        const steps = [["semanage", ["fcontext", "-d", fcontextRegex(request.pattern)]]];
        if (withRelabel)
            steps.push(["restorecon", ["-R", patternBase(request.pattern)]]);
        return steps;
    }
    case "relabel":
        return [["restorecon", (request.scope === "recursive" ? ["-R"] : []).concat([request.path])]];
    case "set-port":
        return [["semanage", ["port", "-a", "-t", request.type, "-p", request.protocol, request.port]]];
    case "remove-port":
        return [["semanage", ["port", "-d", "-p", request.protocol, request.port]]];
    case "list-local-ports":
        return [["semanage", ["port", "-l", "-C"]]];
    }
    return [];
}

function lineMatches(line, step) {
    if (!isText(line) || line.length > 20000)
        return false;
    const rest = step[1].map(quote).join(" ");
    return ["/usr/bin/", "/usr/sbin/"].some(directory =>
        line === "/usr/bin/pkexec " + directory + step[0] + " " + rest);
}

// The preview answers with `commands`, one per step. They must be exactly what the request would
// run (pkexec, the official program, the escaped expression, the quoted path), in that order: a
// remove may add the relabel of its folder, a set-context has the relabel only if it was asked for.
function commandsMatch(commands, request) {
    if (!Array.isArray(commands) || commands.length === 0 || commands.length > 2)
        return false;
    const withRelabel = request.action === "remove-context" && commands.length === 2;
    const steps = stepsFor(request, withRelabel);
    return steps.length === commands.length && steps.every((step, index) => lineMatches(commands[index], step));
}

// The reversion the helper typed: nothing, or the opposite request of the same rule.
function revertMatches(revert, request) {
    if (revert === null || revert === undefined)
        return true;
    if (!revert || typeof revert !== "object" || Array.isArray(revert) || !validRequest(revert))
        return false;
    switch (request.action) {
    case "set-context":
        return revert.action === "remove-context" && revert.pattern === request.pattern;
    case "remove-context":
        return revert.action === "set-context" && revert.pattern === request.pattern;
    case "set-port":
        return revert.action === "remove-port" && revert.protocol === request.protocol && revert.port === request.port;
    case "remove-port":
        return revert.action === "set-port" && revert.protocol === request.protocol && revert.port === request.port;
    }
    return false;
}

// A relabel or the same action that the helper offers after a partial result, for the same rule: a
// relabel belongs to the rule only when its path is the base of the rule or lies below it.
function retryMatches(retry, request) {
    if (retry === null || retry === undefined)
        return true;
    if (!validRequest(retry) || !validRequest(request))
        return false;
    if (retry.action === "relabel") {
        if (request.action === "relabel")
            return sameRequest(retry, request);
        return (request.action === "set-context" || request.action === "remove-context")
            && pathInside(retry.path, request.pattern);
    }
    return sameRequest(retry, request);
}

// The relabel that follows a rule change, as the helper builds it (null when there is none):
// `steps` is the number of commands of the previewed plan.
function relabelAfter(request, steps) {
    let path = null;
    if (request && request.action === "set-context")
        path = request.relabelPath;
    else if (request && request.action === "remove-context" && steps > 1)
        path = patternBase(request.pattern);
    if (!path)
        return null;
    const relabel = {action: "relabel", path: path, scope: "recursive"};
    return validRequest(relabel) && retryMatches(relabel, request) ? relabel : null;
}

// The seconds a request may take: the rule step and the relabel step each have their own limit.
function seconds(request, relabelCount) {
    switch (request.action) {
    case "relabel":
        return relabelSeconds;
    case "list-local-ports":
        return loadSeconds;
    case "set-context":
        return ruleSeconds + (request.relabelPath ? relabelSeconds : 0);
    case "remove-context":
        return ruleSeconds + (relabelCount > 1 ? relabelSeconds : 0);
    }
    return ruleSeconds;
}

// The command text of the whole card (steps joined by a line break, as the helper does).
function joined(commands) {
    return commands.join("\n");
}
