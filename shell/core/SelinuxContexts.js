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
const maxSentPolicyRules = 256;
// The read-only lists (the same limits as lib/swayshell/selinux.py): rules of the local file
// contexts, ports of the whole policy and the length of a pattern and of a context.
const maxFileRules = 512;
const maxPolicyPorts = 4096;
const maxPatternLength = 512;
const maxContextLength = 256;
const maxTypeLength = 128;
// The most the helper can answer to `list-file-rules` and `list-policy-ports`, from the bounds above.
// The helper prints its JSON with ensure_ascii: a character outside the BMP is written as two \uXXXX
// escapes, so any character of a pattern, a context or a type is at most 12 characters of the answer.
// The margin of a rule is its keys, quotes, values and separators; the one of the answer is the rest
// (`ok`, `messageKey`, and the command shown for the policy ports).
const escapedCharacterMax = 12;
const fileRuleMargin = 64;
const policyPortMargin = 128;
const answerMargin = 1024;
const fileRulesResponseLimit = maxFileRules * ((maxPatternLength + maxContextLength) * escapedCharacterMax + fileRuleMargin) + answerMargin;
const policyPortsResponseLimit = maxPolicyPorts * (maxTypeLength * escapedCharacterMax + policyPortMargin) + answerMargin;
// `all` or the flag of the file type column of a rule (the helper's `FILE_TYPES`).
const ruleFileTypes = ["all", "--", "-d", "-c", "-b", "-s", "-l", "-p"];
const ruleFileTypeKeys = {"all": "all", "--": "file", "-d": "dir", "-c": "char", "-b": "block", "-s": "socket",
    "-l": "link", "-p": "pipe"};
const labelStatuses =["match", "mismatch", "unknown"];
const contextRule = /^[A-Za-z0-9_:.,-]{1,256}$/;
const noContext = "<<none>>";
const componentRule = /^[A-Za-z0-9._@+-]{1,255}$/;
const typeRule = /^[A-Za-z][A-Za-z0-9_]{0,127}$/;

// The seconds the helper allows a rule step (semanage) and a relabel step (restorecon).
const ruleSeconds = 160;
const relabelSeconds = 300;
// The seconds the helper allows the read of a list of port rules (local or policy).
const loadSeconds = 75;
// The seconds one read of the mode (`getenforce`) may take: every preflight makes one. The margin of
// the service (SelinuxContextsService.qml) includes the first; the plans that read it more often add
// the others (see `seconds`).
const readSeconds = 10;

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

// The rule text of a path typed in the form: with the subfolders box on it gets the suffix, unless
// the path already ends in it (that includes them already: it is not added twice).
function rulePattern(path, subfolders) {
    return subfolders && !splitPattern(path).suffix ? path + suffix : path;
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

// A whole home of /home (/home/user).
function wholeHome(pattern) {
    const parts = components(splitPattern(pattern).base);
    return parts !== null && parts[0] === "home" && parts.length === 2;
}

// Something hidden in /home (keys, sessions, settings): it carries its own labels.
function hiddenInHome(pattern) {
    const parts = components(splitPattern(pattern).base);
    return parts !== null && parts[0] === "home" && parts.slice(1).some(name => name.startsWith("."));
}

// The helper refuses a whole home and anything hidden in one, with any type (user_home_t too: the
// restorecon that follows would replace ssh_home_t and gpg_secret_t). Mirrors _exposes_home_path of
// lib/swayshell/selinux.py: only what the path itself says. The home of an account that only the
// accounts of the machine reveal (nested, or outside /home) is not known here: the interface does
// not read the accounts, and the helper refuses it when the rule is previewed
// (selinux.home_type_refused, whose text the interface shows in both languages).
function exposesHome(pattern) {
    return hiddenInHome(pattern) || wholeHome(pattern);
}

// The sentence that says who gets access with that rule.
function accessKey(type) {
    return validFileType(type) ? "selinux.ctx_access_" + type : "";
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
            && validFileType(request.type) && !exposesHome(request.pattern)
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
    case "list-policy-ports":
        return sameKeys(request, ["action"]);
    }
    return false;
}

// The two reads of the ports: both ask Polkit, and neither changes anything.
function isListing(request) {
    return Boolean(request) && (request.action === "list-local-ports" || request.action === "list-policy-ports");
}

// ---- The reads that need no privilege (nothing to preview, nothing to confirm) -----------------

// `list-file-rules` (the file of the local rules) and `check-label <path>` (matchpathcon): the
// requests the page may make as the user. The helper validates the path again.
function validReadRequest(request) {
    if (!request || typeof request !== "object" || Array.isArray(request) || !isText(request.action))
        return false;
    switch (request.action) {
    case "list-file-rules":
        return sameKeys(request, ["action"]);
    case "check-label":
        return sameKeys(request, ["action", "path"]) && validPath(request.path);
    }
    return false;
}

function readArguments(request) {
    return request.action === "check-label" ? [request.path] : [];
}

function sameReadRequest(first, second) {
    return Boolean(first) && Boolean(second) && requestKey(first) === requestKey(second);
}

function isContext(value) {
    return isText(value) && (value === noContext || (contextRule.test(value) && value.split(":").length >= 3));
}

// The characters (code points) of a text: a surrogate pair counts once, as the helper counts them.
function codePointCount(value) {
    let count = 0;
    for (let index = 0; index < value.length; index++) {
        const unit = value.charCodeAt(index);
        if (unit >= 0xD800 && unit <= 0xDBFF && index + 1 < value.length
                && value.charCodeAt(index + 1) >= 0xDC00 && value.charCodeAt(index + 1) <= 0xDFFF)
            index++;
        count++;
    }
    return count;
}

function printable(value) {
    return isText(value) && !/[\u0000-\u001f\u007f-\u009f\u2028\u2029]/.test(value);
}

// The rules the helper listed: a list of {pattern, fileType, context}, or null if it is not one.
function validFileRules(rules) {
    if (!Array.isArray(rules) || rules.length > maxFileRules)
        return null;
    const list = [];
    for (const rule of rules) {
        if (!rule || typeof rule !== "object" || Array.isArray(rule) || !sameKeys(rule, ["pattern", "fileType", "context"])
                || !printable(rule.pattern) || rule.pattern.charAt(0) !== "/"
                || codePointCount(rule.pattern) > maxPatternLength
                || ruleFileTypes.indexOf(rule.fileType) < 0 || !isContext(rule.context)
                || rule.context.length > maxContextLength)
            return null;
        list.push({pattern: rule.pattern, fileType: rule.fileType, context: rule.context});
    }
    return list;
}

// The i18n key of the name of a file type column of a rule.
function fileTypeKey(fileType) {
    return "selinux.ctx_ftype_" + (ruleFileTypeKeys[fileType] || "all");
}

// The whole answer of `check-label` for `path`: {path, status, current, expected} or null. Only a
// mismatch has a `current` (the label on disk, other than the expected one): a match compares
// without the SELinux user, so it never claims the label on disk, and an unreadable one has none.
function validLabel(label, path) {
    if (!label || typeof label !== "object" || Array.isArray(label)
            || !sameKeys(label, ["ok", "messageKey", "path", "status", "current", "expected"])
            || label.ok !== true || label.messageKey !== "" || label.path !== path || labelStatuses.indexOf(label.status) < 0
            || !isContext(label.expected))
        return null;
    if (label.status === "mismatch" ? !isContext(label.current) || label.current === label.expected
            : label.current !== "")
        return null;
    return {path: label.path, status: label.status, current: label.current, expected: label.expected};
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

// The ports of the whole policy (`list-policy-ports`): the same shape, but a type may own many
// ports and the list is taken as the policy gives it, so there is no dedupe and the limit is the
// policy's.
function validPolicyRules(rules) {
    if (!Array.isArray(rules) || rules.length > maxPolicyPorts)
        return null;
    const list = [];
    for (const rule of rules) {
        if (!rule || typeof rule !== "object" || Array.isArray(rule) || !sameKeys(rule, ["type", "protocol", "port"])
                || !isText(rule.type) || !typeRule.test(rule.type) || !validProtocol(rule.protocol)
                || !validPort(rule.port))
            return null;
        list.push({type: rule.type, protocol: rule.protocol, port: rule.port});
    }
    return list;
}

// The text search of the file rules list: the pattern, the file type and the context.
function filterFileRules(rules, query) {
    const text = String(query || "").trim().toLowerCase();
    if (text === "")
        return rules.slice();
    return rules.filter(rule => (rule.pattern + " " + rule.fileType + " " + rule.context).toLowerCase().indexOf(text) >= 0);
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

// The rules of the policy that share a port with a new one: the only ones its check needs, so the
// whole policy is never put in an argument. A list cut here still holds rules that are a conflict
// (only a handful of generic ranges can overlap a port without being one).
function overlappingRules(rules, protocol, port) {
    const bounds = spec => {
        const ends = String(spec).split("-");
        return {low: Number(ends[0]), high: Number(ends[ends.length - 1])};
    };
    const wanted = bounds(port);
    return rules.filter(rule => {
        const found = bounds(rule.port);
        return rule.protocol === protocol && found.low <= wanted.high && wanted.low <= found.high;
    }).slice(0, maxSentPolicyRules);
}

// ---- Arguments and the exact commands -----------------------------------------------------------

// The JSON arguments of `rules` (`{local, policy}` or null; removing has no `policy`), always the last
// ones of a port action: the preflight compares the request with them, nothing more. They go by
// position (the local list first), so `policy` without `local` sends none: the helper then refuses
// the change with `ports_not_loaded` instead of reading the policy as the local list.
function ruleArguments(rules) {
    if (!Array.isArray(rules?.local))
        return [];
    return [rules.local, rules.policy].filter(list => Array.isArray(list)).map(list => JSON.stringify(list));
}

// The arguments the helper takes after the action name.
function cliArguments(request, rules) {
    const json = ruleArguments(rules);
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
    case "list-policy-ports":
        return [["semanage", ["port", "-l"]]];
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

// The one command the helper shows for the read of the permissive domains (a read of the summary page,
// not a request of the contexts page): pkexec and the official program, nothing else.
function permissiveCommandMatches(line) {
    return lineMatches(line, ["semanage", ["permissive", "-l"]]);
}

// The one command the helper shows for the read of the booleans changed on this machine (a read of the
// booleans page): pkexec and the official program, nothing else.
function localBooleansCommandMatches(line) {
    return lineMatches(line, ["semanage", ["boolean", "-l", "-C"]]);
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

// The seconds a request may take: the rule step and the relabel step each have their own limit, and
// every preflight reads the mode first. Past the first read (in the margin of the service): a rule with
// a relabel reads it again before the relabel; the removal of a rule reads it for the rule and for
// its folder before the rule, and again before the relabel (so it adds one read even without it).
function seconds(request, relabelCount) {
    switch (request.action) {
    case "relabel":
        return relabelSeconds;
    case "list-local-ports":
    case "list-policy-ports":
        return loadSeconds;
    case "set-context":
        return ruleSeconds + (request.relabelPath ? readSeconds + relabelSeconds : 0);
    case "remove-context":
        return ruleSeconds + readSeconds + (relabelCount > 1 ? readSeconds + relabelSeconds : 0);
    }
    return ruleSeconds;
}

// The command text of the whole card (steps joined by a line break, as the helper does).
function joined(commands) {
    return commands.join("\n");
}
