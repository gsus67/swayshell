.pragma library

// Groups and filters for the SELinux boolean list. The groups come from the technical name alone
// (the backend gives nothing else), so a boolean that matches none is "other" and nothing is
// inferred about whether it was changed or is saved.

const categories = ["web", "containers", "virt", "ssh", "files", "network", "other"];

// First matching rule wins; the order puts the narrow groups before the wide ones.
const rules = [
    ["web", /(^|_)(httpd|nginx|apache|apache2|php|mod|cgi)(_|$)/],
    ["containers", /(^|_)(container|containers|docker|podman|kubernetes|k8s|lxc)(_|$)/],
    ["virt", /(^|_)(virt|libvirt|qemu|xen|kvm|vmware|vbox)(_|$)/],
    ["ssh", /(^|_)(ssh|sshd|sftp)(_|$)/],
    ["files", /(^|_)(home|nfs|samba|smbd|cifs|fusefs|ftp|ftpd|rsync|tftp|mount|use_nfs|cdrom|usb)(_|$)/],
    ["network", /(^|_)(network|connect|bind|dns|mail|smtp|tcp|udp|nis|squid|dhcp|ldap|ntp|vpn|proxy|irc)(_|$)/]
];

function categoryOf(name) {
    const text = String(name || "").toLowerCase();
    for (const rule of rules) {
        if (rule[1].test(text))
            return rule[0];
    }
    return "other";
}

// The search text as it is compared: lower case, spaces and dashes as underscores.
function normalize(text) {
    return String(text || "").trim().toLowerCase().replace(/[\s-]+/g, "_");
}

// The booleans that match the search and the group ("all" matches every group).
function filter(booleans, query, category) {
    const needle = normalize(query);
    const result = [];
    for (const entry of booleans || []) {
        if (category && category !== "all" && categoryOf(entry.name) !== category)
            continue;
        if (needle !== "" && entry.name.toLowerCase().indexOf(needle) < 0)
            continue;
        result.push(entry);
    }
    return result;
}

// How many booleans each group has, "all" included; only the groups found are listed.
function counts(booleans) {
    const found = {all: 0};
    for (const entry of booleans || []) {
        const category = categoryOf(entry.name);
        found[category] = (found[category] || 0) + 1;
        found.all += 1;
    }
    return found;
}

// The groups to offer: "all" first, then the ones that have at least one boolean.
function available(booleans) {
    const found = counts(booleans);
    return ["all"].concat(categories.filter(category => (found[category] || 0) > 0));
}
