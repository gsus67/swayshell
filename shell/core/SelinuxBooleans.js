.pragma library

// Groups, descriptions and filters for the SELinux boolean list. The groups come from the technical
// name alone (the backend gives nothing else), so a boolean that matches none is "other". The
// "modified" group is not guessed from the name: it holds the names that `semanage boolean -l -C`
// reported, and it is empty until that read was explicitly asked for.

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

// The booleans that have a plain-language text, as `selinux.booldesc_<name>` in the i18n files. The
// list is closed (a test keeps it equal to the keys of both languages), so a name the backend
// reports never builds a text key out of free text.
const described = [
    "httpd_can_network_connect", "httpd_can_network_connect_db", "httpd_can_network_relay",
    "httpd_can_sendmail", "httpd_can_connect_ftp", "httpd_can_connect_ldap", "httpd_can_network_memcache",
    "httpd_can_check_spam", "httpd_enable_homedirs", "httpd_read_user_content", "httpd_enable_cgi",
    "httpd_builtin_scripting", "httpd_execmem", "httpd_unified", "httpd_use_nfs", "httpd_use_cifs",
    "httpd_use_fusefs", "httpd_tty_comm", "httpd_setrlimit", "httpd_ssi_exec", "httpd_dbus_avahi",
    "httpd_graceful_shutdown", "httpd_verify_dns", "httpd_anon_write", "httpd_use_gpg",
    "virt_use_nfs", "virt_use_samba", "virt_use_usb", "virt_use_fusefs", "virt_use_sanlock",
    "virt_use_execmem", "virt_use_comm", "virt_use_xserver", "virt_sandbox_use_all_caps",
    "virt_sandbox_use_sys_admin", "virt_transition_userdomain", "virt_read_qemu_ga_data",
    "virt_rw_qemu_ga_data", "virt_qemu_ga_run_unconfined",
    "container_connect_any", "container_manage_cgroup", "container_use_devices", "container_read_certs",
    "container_use_cephfs",
    "ssh_sysadm_login", "ssh_keysign", "ssh_chroot_rw_homedirs",
    "use_nfs_home_dirs", "use_samba_home_dirs", "use_fusefs_home_dirs", "use_ecryptfs_home_dirs",
    "samba_enable_home_dirs", "samba_export_all_ro", "samba_export_all_rw", "samba_share_nfs",
    "samba_create_home_dirs", "samba_run_unconfined", "smbd_anon_write",
    "nfs_export_all_ro", "nfs_export_all_rw", "ftpd_anon_write", "ftpd_full_access", "ftpd_use_nfs",
    "ftpd_use_cifs", "tftp_anon_write", "rsync_export_all_ro",
    "selinuxuser_execmod", "selinuxuser_execstack", "selinuxuser_ping", "selinuxuser_tcp_server",
    "selinuxuser_udp_server", "selinuxuser_rw_noexattrfile", "selinuxuser_mysql_connect_enabled",
    "selinuxuser_postgresql_connect_enabled",
    "deny_execmem", "deny_ptrace", "polyinstantiation_enabled", "domain_kernel_load_modules",
    "mmap_low_allowed", "secure_mode_insmod", "secure_mode_policyload", "mount_anyfile", "nis_enabled",
    "daemons_dump_core", "daemons_use_tty", "daemons_enable_cluster_mode", "fips_mode",
    "cron_can_relabel", "cron_userdomain_transition", "mozilla_plugin_can_network_connect",
    "openvpn_can_network_connect", "openvpn_enable_homedirs", "squid_connect_any",
    "named_write_master_zones", "xdm_sysadm_login", "user_exec_content", "sysadm_exec_content",
    "xguest_exec_content", "antivirus_can_scan_system", "git_cgi_enable_homedirs",
    "spamassassin_can_network", "postfix_local_write_mail_spool", "use_lpd_server", "sanlock_use_nfs",
    "authlogin_nsswitch_use_ldap", "authlogin_yubikey", "dhcpd_use_ldap", "zebra_write_config",
    "xserver_object_manager", "unconfined_mozilla_plugin_transition", "smartmon_3ware"
];

function categoryOf(name) {
    const text = String(name || "").toLowerCase();
    for (const rule of rules) {
        if (rule[1].test(text))
            return rule[0];
    }
    return "other";
}

// The i18n key of the plain-language text of a boolean, or "" when it has none (the interface then
// shows the technical name alone).
function descriptionKey(name) {
    const text = typeof name === "string" ? name : "";
    return described.indexOf(text) >= 0 ? "selinux.booldesc_" + text : "";
}

// The search text as it is compared: lower case, spaces and dashes as underscores.
function normalize(text) {
    return String(text || "").trim().toLowerCase().replace(/[\s-]+/g, "_");
}

// A text for searching words: lower case, without accents, spaces collapsed.
function fold(text) {
    return String(text || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase()
        .replace(/\s+/g, " ").trim();
}

// The booleans that match the search and the group ("all" matches every group). The search looks at
// the technical name and, when `options.describe` gives a text for the name, at that text too.
// `options.modified` is the list of names the explicit read found, or null before it: the group
// "modified" shows nothing then.
function filter(booleans, query, category, options) {
    const needle = normalize(query);
    const words = fold(query);
    const describe = options && typeof options.describe === "function" ? options.describe : null;
    const modified = options && Array.isArray(options.modified) ? options.modified : null;
    const result = [];
    for (const entry of booleans || []) {
        if (category === "modified") {
            if (modified === null || modified.indexOf(entry.name) < 0)
                continue;
        } else if (category && category !== "all" && categoryOf(entry.name) !== category) {
            continue;
        }
        if (needle !== "" && entry.name.toLowerCase().indexOf(needle) < 0
                && (describe === null || fold(describe(entry.name)).indexOf(words) < 0))
            continue;
        result.push(entry);
    }
    return result;
}

// How many booleans each group has, "all" included; only the groups found are listed. When the
// names that the read of the saved changes reported are given, "modified" counts those that exist in
// the list.
function counts(booleans, modifiedNames) {
    const found = {all: 0};
    const modified = Array.isArray(modifiedNames) ? modifiedNames : null;
    if (modified !== null)
        found.modified = 0;
    for (const entry of booleans || []) {
        const category = categoryOf(entry.name);
        found[category] = (found[category] || 0) + 1;
        found.all += 1;
        if (modified !== null && modified.indexOf(entry.name) >= 0)
            found.modified += 1;
    }
    return found;
}

// The groups to offer: "all" first, "modified" second (it is offered before the read too, because
// choosing it is what asks for the read), then the ones that have at least one boolean.
function available(booleans) {
    const found = counts(booleans);
    return ["all", "modified"].concat(categories.filter(category => (found[category] || 0) > 0));
}
