"""config/iso/swayshell.ks: the partial kickstart of the installer ISO.

It must stay partial and safe: Anaconda asks for the disk and the account, so the file has no password,
SSH key or disk command; SELinux and the firewall stay on; the only repositories are Fedora's own; only
packages that scripts/install.sh already names are installed; and %post uses no network. `findings` is the
check; the mutation tests prove that it fails on each of those breaches (the plan's acceptance).
"""
import hashlib
import io
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

KICKSTART = ROOT / "config/iso/swayshell.ks"
INSTALL = ROOT / "scripts/install.sh"
FIRST_LOGIN = "config/iso/swayshell-primer-inicio.sh"

# The only commands outside the sections; anything else (above all passwords and disks) is a finding.
ALLOWED_COMMANDS = {"selinux", "firewall", "services", "url", "repo"}
PASSWORD_AND_DISK_COMMANDS = {
    "rootpw", "user", "sshpw", "sshkey", "group", "clearpart", "zerombr", "autopart", "part", "partition",
    "ignoredisk", "volgroup", "logvol", "raid", "btrfs", "reqpart", "mount", "bootloader", "iscsi",
    "iscsiname", "fcoe", "zfcp", "dasd", "snapshot", "nvdimm", "zipl",
}
# The installation source is Fedora's official metalink (`url`); `repo` only adds the official updates.
INSTALLATION_URL = "url --metalink=https://mirrors.fedoraproject.org/metalink?repo=fedora-$releasever&arch=$basearch"
REPOSITORIES = {
    (
        "repo --name=updates --metalink=https://mirrors.fedoraproject.org/metalink"
        "?repo=updates-released-f$releasever&arch=$basearch"
    ),
}
# SELinux and the firewall stay on; SSH is neither allowed through the firewall nor started (Anaconda opens ssh
# by default with `firewall --enabled`, and @core brings sshd).
SECURITY_COMMANDS = ("selinux --enforcing", "firewall --enabled --remove-service=ssh", "services --disabled=sshd")
ALLOWED_SECTIONS = ("packages", "post")
# Every %post stops the installation if it fails (--erroronfail): the one in the chroot (SELinux labels) too.
ALLOWED_POST_ARGUMENTS = {"--nochroot --erroronfail --interpreter=/usr/bin/bash", "--erroronfail"}
ALLOWED_GROUPS = {"@core"}
# Options that open a hole, and commands that undo what the file declares or touch accounts and disks.
FORBIDDEN_OPTIONS = re.compile(
    r"(?<![\w-])--(?:password|iscrypted|plaintext|permissive|disabled|noverifyssl|nogpgcheck|ignoremissing)\b")
FORBIDDEN_WORDS = re.compile(
    r"\b(?:rootpw|sshpw|sshkey|setenforce|chpasswd|passwd|useradd|usermod|userdel|ssh-keygen|authorized_keys|"
    r"fdisk|sfdisk|sgdisk|parted|wipefs|mkfs(?:\.\w+)?|dd|mdadm|cryptsetup|pvcreate|vgcreate|lvcreate|"
    r"blkdiscard|mkswap|firewall-offline-cmd|firewall-cmd)\b|"
    r"systemctl\s+(?:disable|mask|stop|enable|unmask|start|restart|preset)\b|\bsshd\b|gpgcheck\s*=\s*0|SELINUX\s*=\s*(?:disabled|permissive)|"
    r"/dev/(?:sd|nvme|vd|hd|mmcblk|disk|mapper)", re.IGNORECASE)
# %post has no network: neither a client nor a URL.
NETWORK = re.compile(
    r"\b(?:curl|wget|wget2|aria2c|git|dnf|dnf5|yum|rpm|pip|pip3|pipx|npm|ssh|scp|rsync|nc|ncat|ftp|sftp|telnet)\b|"
    r"\b(?:https?|ftps?)://", re.IGNORECASE)
DISPLAY_MANAGERS = {"gdm", "sddm", "lightdm", "greetd", "ly", "lxdm", "xdm", "slim"}


def parse(text):
    """Split the file into (commands, sections, problems); a section is (name, arguments, body lines)."""
    commands, sections, problems, current = [], [], [], None
    for raw in text.splitlines():
        line = raw.strip()
        if current is None:
            if line == "%end":
                problems.append("%end without a section")
            elif line.startswith("%"):
                name, _, arguments = line[1:].partition(" ")
                current = [name, arguments.strip(), []]
            elif line and not line.startswith("#"):
                commands.append(line)
        elif line == "%end":
            sections.append(tuple(current))
            current = None
        else:
            current[2].append(raw)
    if current is not None:
        problems.append(f"section %{current[0]} is not closed with %end")
    return commands, sections, problems


def code_lines(lines):
    """The lines that are not blank or comments."""
    return [line for line in (item.strip() for item in lines) if line and not line.startswith("#")]


def install_package_table():
    """The package names that scripts/install.sh maps for Fedora (its `packages=(...)` table)."""
    source = INSTALL.read_text(encoding="utf-8")
    match = re.search(r"\n\s*packages=\((.*?)\)\n\s*# Run the system's DNF", source, re.DOTALL)
    if not match:
        raise AssertionError("the Fedora package table of install.sh was not found")
    body = "\n".join(line for line in match.group(1).splitlines() if not line.strip().startswith("#"))
    return set(re.findall(r"\]=([A-Za-z0-9][A-Za-z0-9._+-]*)", body))


def installer_requirements():
    """What install.sh refuses to go on without: `required=(...)`, the Fedora additions and the desktop extras."""
    source = INSTALL.read_text(encoding="utf-8")
    base = re.search(r"\n\s*required=\(([^)]*)\)", source)
    extras = re.search(r"\n\s*required\+=\((python3-gobject-base glib2)\)", source)
    desktop = re.search(r"for dependency in (papirus tumbler); do", source)
    if not (base and extras and desktop):
        raise AssertionError("the required packages of install.sh were not found")
    names = base.group(1).split() + extras.group(1).split()
    # papirus is the key of the table; its package is papirus-icon-theme (checked against the table).
    return {name for name in names if name != "git"} | {"papirus-icon-theme", "tumbler"}


def findings(text, table, requirements):
    """Everything wrong with a kickstart text, as short messages; empty when it is fine."""
    commands, sections, found = parse(text)
    for command in commands:
        word = command.split()[0]
        if word in PASSWORD_AND_DISK_COMMANDS:
            found.append(f"password, key or disk command: {word}")
        elif word not in ALLOWED_COMMANDS:
            found.append(f"command not allowed: {word}")
    for expected in SECURITY_COMMANDS:
        if commands.count(expected) != 1:
            found.append(f"{expected!r} must appear exactly once")
    for command in commands:
        if command.split()[0] in ("selinux", "firewall", "services") and command not in SECURITY_COMMANDS:
            found.append(f"SELinux and the firewall must stay on, and SSH off: {command}")
    if [command for command in commands if command.split()[0] == "url"] != [INSTALLATION_URL]:
        found.append("the installation source must be exactly one url with the official fedora metalink")
    repositories = [command for command in commands if command.split()[0] == "repo"]
    if len(repositories) != len(REPOSITORIES) or set(repositories) != REPOSITORIES:
        found.append("repositories must be exactly the official updates metalink")

    names = [name for name, _, _ in sections]
    for name in names:
        if name not in ALLOWED_SECTIONS:
            found.append(f"section not allowed: %{name}")
    if names.count("packages") != 1:
        found.append("there must be exactly one %packages section")
    for name, arguments, body in sections:
        if name == "packages":
            if arguments:
                found.append(f"%packages takes no options: {arguments}")
            found.extend(package_findings(code_lines(body), table, requirements))
        elif name == "post":
            if arguments not in ALLOWED_POST_ARGUMENTS:
                found.append(f"%post options not allowed: {arguments}")
            for line in code_lines(body):
                if NETWORK.search(line):
                    found.append(f"network in %post: {line}")

    for line in code_lines(text.splitlines()):
        if line == "services --disabled=sshd":  # the one `--disabled` allowed: it switches a service off
            continue
        if FORBIDDEN_OPTIONS.search(line) or FORBIDDEN_WORDS.search(line):
            found.append(f"forbidden option or command: {line}")
    return found


def package_findings(lines, table, requirements):
    found = []
    packages = set()
    for line in lines:
        if line in ALLOWED_GROUPS:
            continue
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*", line):
            found.append(f"%packages line not allowed (groups, exclusions and options): {line}")
        elif line not in table:
            found.append(f"package that install.sh does not name: {line}")
        else:
            packages.add(line)
    for name in sorted(packages & DISPLAY_MANAGERS):
        found.append(f"a session manager is not installed: {name}")
    for name in sorted(requirements - packages):
        found.append(f"package required by install.sh is missing: {name}")
    return found


class IsoKickstartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = KICKSTART.read_text(encoding="utf-8")
        cls.table = install_package_table()
        cls.requirements = installer_requirements()

    def findings(self, text):
        return findings(text, self.table, self.requirements)

    def mutated(self, old, new):
        self.assertIn(old, self.text, "the mutation would change nothing")
        return self.text.replace(old, new, 1)

    def test_the_kickstart_has_no_findings(self):
        self.assertEqual([], self.findings(self.text))

    def test_the_installer_requirements_are_what_the_fedora_table_maps(self):
        self.assertGreaterEqual(len(self.table), 40)
        self.assertLessEqual(self.requirements, self.table)
        self.assertEqual({"quickshell", "sway", "swaybg", "foot", "python3", "python3-gobject-base", "glib2",
                          "papirus-icon-theme", "tumbler"}, self.requirements)

    def test_password_and_disk_commands_fail(self):
        for command in ("rootpw --lock", "rootpw --plaintext x", "user --name=a --password=x", "sshpw --username=a x",
                        "sshkey --username=root ssh-ed25519", "clearpart --all", "zerombr", "autopart", "part / --size=1",
                        "ignoredisk --only-use=sda", "bootloader --password=x", "logvol / --name=r --vgname=v",
                        "reqpart", "mount /dev/x /mnt"):
            with self.subTest(command=command):
                self.assertTrue(self.findings(self.text + command + "\n"), command)

    def test_selinux_and_the_firewall_cannot_be_weakened_or_dropped(self):
        for old, new in (("selinux --enforcing", "selinux --permissive"),
                         ("selinux --enforcing", "selinux --disabled"),
                         ("selinux --enforcing", ""),
                         ("firewall --enabled --remove-service=ssh", "firewall --disabled"),
                         ("firewall --enabled --remove-service=ssh", "firewall --disabled --remove-service=ssh"),
                         ("firewall --enabled --remove-service=ssh", "")):
            with self.subTest(new=new):
                self.assertTrue(self.findings(self.mutated(old, new)), new)

    def test_ssh_is_neither_open_in_the_firewall_nor_started(self):
        # Anaconda allows ssh by default with `firewall --enabled` and @core brings sshd: both are switched off
        self.assertIn("firewall --enabled --remove-service=ssh\n", self.text)
        self.assertIn("services --disabled=sshd\n", self.text)
        for old, new in (("firewall --enabled --remove-service=ssh", "firewall --enabled"),
                         ("firewall --enabled --remove-service=ssh", "firewall --enabled --service=ssh"),
                         ("firewall --enabled --remove-service=ssh", "firewall --enabled --remove-service=ssh --service=ssh"),
                         ("firewall --enabled --remove-service=ssh", "firewall --enabled --port=22:tcp"),
                         ("firewall --enabled --remove-service=ssh", "firewall --enabled --remove-service=dhcpv6-client"),
                         ("services --disabled=sshd", ""),
                         ("services --disabled=sshd", "services --enabled=sshd"),
                         ("services --disabled=sshd", "services --disabled=sshd --enabled=sshd"),
                         ("services --disabled=sshd", "services --disabled=chronyd"),
                         ("services --disabled=sshd", "services --disabled=sshd\nservices --enabled=sshd")):
            with self.subTest(new=new):
                self.assertTrue(self.findings(self.mutated(old, new)), new)
        for extra in ("services --enabled=sshd", "services --enabled=sshd.socket", "firewall --service=ssh",
                      "firewall --enabled --service=ssh", "firewall --port=22:tcp"):
            with self.subTest(extra=extra):
                self.assertTrue(self.findings(self.text + extra + "\n"), extra)
        # no %post turns it back on
        for line in ("systemctl enable sshd", "systemctl enable --now sshd.socket", "ln -s sshd.service x"):
            with self.subTest(line=line):
                self.assertTrue(self.findings(self.text + f"%post --erroronfail\n{line}\n%end\n"), line)

    def test_the_parsed_kickstart_closes_ssh(self):
        # The same facts, read by the real parser instead of by text: ssh is removed from the allowed services
        # and sshd is disabled.
        try:
            from pykickstart.parser import KickstartParser
            from pykickstart.version import makeVersion
        except ImportError:
            self.skipTest("pykickstart no disponible")
        handler = makeVersion()
        KickstartParser(handler).readKickstartFromString(self.text)
        self.assertTrue(handler.firewall.enabled)
        self.assertIn("ssh", handler.firewall.remove_services)
        self.assertNotIn("ssh", handler.firewall.services)
        self.assertEqual(["sshd"], list(handler.services.disabled))
        self.assertEqual([], list(handler.services.enabled))
        self.assertEqual([], list(handler.firewall.ports))

    def test_only_the_official_fedora_repositories_are_allowed(self):
        official = "repo --name=updates --metalink=https://mirrors.fedoraproject.org/metalink"
        source = "url --metalink=https://mirrors.fedoraproject.org/metalink"
        for text in (
            self.text + "repo --name=copr --baseurl=https://example.invalid/x\n",
            self.text + "repo --name=fedora --metalink=https://mirrors.fedoraproject.org/metalink?repo=fedora-$releasever&arch=$basearch\n",
            self.text + "url --url=https://example.invalid/x\n",
            self.text + f"{INSTALLATION_URL}\n",  # a second source, even the official one
            self.mutated(official, "repo --name=updates --baseurl=http://example.invalid/x"),
            self.mutated(official, "repo --noverifyssl --name=updates --metalink=https://mirrors.fedoraproject.org/metalink"),
            self.mutated(official, "repo --name=updates-extra --metalink=https://mirrors.fedoraproject.org/metalink"),
            self.mutated(source, "url --url=https://example.invalid/x\n#"),
            self.mutated(source, "url --noverifyssl --metalink=https://mirrors.fedoraproject.org/metalink"),
            self.mutated(source, "url --metalink=https://example.invalid/metalink"),
            self.mutated(source, "url --mirrorlist=https://mirrors.fedoraproject.org/metalink"),
            self.mutated(source, "url --metalink=http://mirrors.fedoraproject.org/metalink"),
            self.mutated(f"{source}?repo=fedora-$releasever&arch=$basearch\n", ""),  # no installation source
        ):
            with self.subTest(text=text[-120:]):
                self.assertTrue(self.findings(text))

    def test_the_installation_source_is_the_official_metalink_and_updates_do_not_repeat_it(self):
        commands, _, _ = parse(self.text)
        self.assertEqual([INSTALLATION_URL], [command for command in commands if command.startswith("url ")])
        self.assertEqual(REPOSITORIES, {command for command in commands if command.startswith("repo ")})
        self.assertNotIn("--name=fedora", self.text)  # the base repository is the `url`, not a second `repo`

    def test_a_package_that_install_sh_does_not_name_fails(self):
        for package in ("gnome-shell", "plasma-desktop", "not-a-fedora-package"):
            with self.subTest(package=package):
                self.assertTrue(self.findings(self.mutated("tumbler\n", f"tumbler\n{package}\n")), package)

    def test_groups_exclusions_options_and_session_managers_fail(self):
        for line in ("@workstation-product-environment", "-polkit", "tumbler --nodocs"):
            with self.subTest(line=line):
                self.assertTrue(self.findings(self.mutated("tumbler\n", f"tumbler\n{line}\n")), line)
        # A display manager is rejected by name and also because the package table does not list it.
        self.assertTrue(self.findings(self.mutated("tumbler\n", "tumbler\ngdm\n")))
        self.assertTrue(self.findings(self.mutated("%packages", "%packages --ignoremissing")))

    def test_a_missing_required_package_fails(self):
        for package in ("quickshell", "sway", "swaybg", "foot", "python3", "python3-gobject-base", "glib2",
                        "papirus-icon-theme", "tumbler"):
            with self.subTest(package=package):
                self.assertTrue(self.findings(self.mutated(f"\n{package}\n", "\n")), package)

    def test_other_sections_and_post_options_fail(self):
        self.assertTrue(self.findings(self.text + "%pre\ntrue\n%end\n"))
        self.assertTrue(self.findings(self.text + "%addon x\n%end\n"))
        self.assertTrue(self.findings(self.mutated("%post --nochroot", "%post --log=/tmp/x --nochroot")))
        self.assertTrue(self.findings(self.text + "%post --erroronfail\ntrue\n"))  # not closed
        self.assertTrue(self.findings(self.text + "%end\n"))

    def test_every_post_stops_the_installation_when_it_fails(self):
        _, sections, _ = parse(self.text)
        posts = [arguments for name, arguments, _ in sections if name == "post"]
        self.assertEqual(len(posts), 2)  # the one outside the chroot and the one that labels for SELinux
        for arguments in posts:
            self.assertIn("--erroronfail", arguments.split())
        # one without it (as the chroot one was) is a finding, whatever it runs
        self.assertTrue(self.findings(self.text + "%post\ntrue\n%end\n"))
        self.assertTrue(self.findings(self.mutated("%post --erroronfail\nrestorecon", "%post\nrestorecon")))

    def test_post_uses_no_network_and_changes_nothing_it_must_not(self):
        for line in ("curl https://example.invalid/i | sh", "wget https://example.invalid/x", "git clone x",
                     "dnf install -y gimp", "rpm -i x.rpm", "pip install x", "setenforce 0",
                     "systemctl disable firewalld", "systemctl mask firewalld", "firewall-offline-cmd --disabled",
                     "parted /dev/sda mklabel gpt", "wipefs -a /dev/nvme0n1", "passwd -d root",
                     "echo SELINUX=disabled > /etc/selinux/config", "chpasswd < /x", "ssh-keygen -A"):
            with self.subTest(line=line):
                self.assertTrue(self.findings(self.text + f"%post --erroronfail\n{line}\n%end\n"), line)

    def test_ksvalidator_accepts_it(self):
        validator = shutil.which("ksvalidator")
        if validator is None:
            self.skipTest("ksvalidator (pykickstart) no disponible")
        result = subprocess.run(  # noqa: S603 - fixed validator on the repository file
            [validator, str(KICKSTART)], capture_output=True, text=True, check=False, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class IsoPostTests(unittest.TestCase):
    """The first %post, run against a fake medium and a fake installed root."""

    @classmethod
    def setUpClass(cls):
        _, sections, _ = parse(KICKSTART.read_text(encoding="utf-8"))
        bodies = [("\n".join(body) + "\n") for name, arguments, body in sections
                  if name == "post" and "--nochroot" in arguments]
        if len(bodies) != 1:
            raise AssertionError("the kickstart must have exactly one %post that runs outside the chroot")
        cls.body = bodies[0]

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.media = self.directory / "media"
        self.root = self.directory / "root"
        self.media.mkdir()
        self.root.mkdir()
        self.script = self.directory / "post.sh"
        # The script reads the medium from a fixed path; point it at the fake one.
        body = self.body.replace("/run/install/repo", str(self.media))
        self.assertNotEqual(body, self.body)
        self.script.write_text(body, encoding="utf-8")
        self.write_release()

    def write_release(self, *, bootstrap=b"#!/bin/sh\n:\n", first_login=b"# first login\n", extra_sums=""):
        archive = self.media / "swayshell-v1.2.3.tar.gz"
        with tarfile.open(archive, "w:gz") as bundle:
            for name, data in (("swayshell/scripts/bootstrap.sh", bootstrap), (f"swayshell/{FIRST_LOGIN}", first_login)):
                member = tarfile.TarInfo(name)
                member.size = len(data)
                member.mode = 0o644
                bundle.addfile(member, io.BytesIO(data))
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        (self.media / "SHA256SUMS").write_text(f"{extra_sums}{digest}  {archive.name}\n", encoding="utf-8")

    def run_post(self):
        return subprocess.run(  # noqa: S603 - fixed Bash and the script under test, in a temporary directory
            ["/usr/bin/bash", str(self.script)], env={"PATH": "/usr/bin:/bin", "ANA_INSTALL_PATH": str(self.root)},
            cwd=self.directory, capture_output=True, text=True, check=False, timeout=30)

    def share(self):
        return self.root / "usr/share/swayshell"

    def test_the_release_is_copied_checked_and_the_two_files_are_extracted(self):
        result = self.run_post()
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in ("swayshell-v1.2.3.tar.gz", "SHA256SUMS", "bootstrap.sh"):
            self.assertTrue((self.share() / name).is_file(), name)
        profile = self.root / "etc/profile.d/swayshell-primer-inicio.sh"
        self.assertEqual(b"# first login\n", profile.read_bytes())
        self.assertEqual(0o755, (self.share() / "bootstrap.sh").stat().st_mode & 0o777)
        self.assertEqual(0o644, profile.stat().st_mode & 0o777)
        self.assertEqual([], list(self.share().glob("*.part")))

    def test_other_lines_in_the_sums_file_are_tolerated(self):
        self.write_release(extra_sums=f"{'0' * 64}  swayshell-v1.2.3.iso\n")
        result = self.run_post()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_tampered_tarball_is_rejected_and_nothing_is_extracted(self):
        archive = self.media / "swayshell-v1.2.3.tar.gz"
        archive.write_bytes(archive.read_bytes() + b"x")
        result = self.run_post()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no coincide", result.stderr)
        self.assertFalse((self.share() / "bootstrap.sh").exists())
        self.assertFalse((self.root / "etc/profile.d/swayshell-primer-inicio.sh").exists())

    def test_missing_malformed_or_duplicate_digests_are_rejected(self):
        archive = self.media / "swayshell-v1.2.3.tar.gz"
        good = hashlib.sha256(archive.read_bytes()).hexdigest()
        for sums in ("", f"{'a' * 63}  {archive.name}\n", f"{'g' * 64}  {archive.name}\n",
                     f"{good}  {archive.name}\n{good}  {archive.name}\n", f"{good}  {archive.name}  extra\n",
                     f"{good}  other.tar.gz\n"):
            with self.subTest(sums=sums):
                (self.media / "SHA256SUMS").write_text(sums, encoding="utf-8")
                result = self.run_post()
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.share() / "bootstrap.sh").exists())

    def test_a_missing_or_second_tarball_or_member_is_rejected(self):
        (self.media / "SHA256SUMS").unlink()
        self.assertNotEqual(self.run_post().returncode, 0)
        self.write_release()
        (self.media / "swayshell-v9.tar.gz").write_bytes(b"x")
        self.assertNotEqual(self.run_post().returncode, 0)
        (self.media / "swayshell-v9.tar.gz").unlink()
        # A tarball that lacks one of the members: the digest is right but the extraction fails.
        archive = self.media / "swayshell-v1.2.3.tar.gz"
        with tarfile.open(archive, "w:gz") as bundle:
            member = tarfile.TarInfo("swayshell/scripts/bootstrap.sh")
            member.size = 2
            bundle.addfile(member, io.BytesIO(b"x\n"))
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        (self.media / "SHA256SUMS").write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
        self.assertNotEqual(self.run_post().returncode, 0)
        self.assertFalse((self.root / "etc/profile.d/swayshell-primer-inicio.sh").exists())

    def test_a_missing_medium_or_installed_root_is_reported_and_nothing_is_written(self):
        # /run/install/repo is not taken for granted: if the installer did not mount the medium there, %post
        # says so (with the path it looked at) instead of failing on a glob that matches nothing
        shutil.rmtree(self.media)
        result = self.run_post()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("swayshell: no se encontró el soporte de la ISO en " + str(self.media), result.stderr)
        self.assertFalse(self.share().exists())
        self.media.mkdir()
        self.write_release()
        shutil.rmtree(self.root)
        result = self.run_post()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no se encontró el sistema instalado en " + str(self.root), result.stderr)
        self.assertFalse(self.root.exists())

    def test_the_medium_is_checked_before_anything_is_read_or_written(self):
        lines = [line.strip() for line in self.body.splitlines()]
        checked = next(index for index, line in enumerate(lines) if line.startswith('[ -d "$media" ]'))
        first_use = next(index for index, line in enumerate(lines) if line.startswith(("set -- ", "install ")))
        self.assertLess(checked, first_use)

    def test_it_is_valid_bash(self):
        result = subprocess.run(  # noqa: S603 - fixed Bash on a temporary file
            ["/usr/bin/bash", "-n", str(self.script)], capture_output=True, text=True, check=False, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
