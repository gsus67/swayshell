"""Project rules (AGENTS.md, rule 1): no SwayFX, COPR/third-party repositories or pipe-to-shell downloads."""

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCANNED = ("shell/", "bin/", "lib/", "scripts/", "systemd/", "config/")
FORBIDDEN = ("swayfx", "copr enable", "dnf copr", "copr.fedorainfracloud")
# A real pipe (not `||`) into a shell, optionally through sudo: `curl x | sh`, `wget -qO- x | sudo bash`.
# The pipe must be preceded by whitespace (a command before it), so `case` alternatives such as
# `sh|dash|ksh)` do not match. The shell name must end the word, so `| sha256sum` and `|| shortName` do not match.
PIPE_TO_SHELL = re.compile(
    r"(?<=\s)(?<!\|)\|(?!\|)\s*(?:sudo\s+)?(?:/(?:usr/)?bin/)?(?:sh|bash|zsh|dash)(?![\w./-])", re.IGNORECASE)
# Approved exception (AGENTS.md rule 1a): the only COPR allowed is `jdxcode/mise`, in this file and only
# through these exact literals. Any other COPR in the same file still fails.
ALLOWED_LITERALS = {
    "shell/modules/startmenu/maintenance.py": ("jdxcode/mise", "copr.fedorainfracloud.org:jdxcode:mise"),
}


def tracked_files():
    listing = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, check=True).stdout
    for name in filter(None, listing.decode().split("\0")):
        if name.startswith(SCANNED) and (ROOT / name).is_file():
            yield name


def line_findings(name, line):
    lowered = line.lower()
    for literal in ALLOWED_LITERALS.get(name, ()):
        lowered = lowered.replace(literal, "")
    for term in FORBIDDEN:
        if term in lowered:
            yield f"{term!r}"
    if PIPE_TO_SHELL.search(line):
        yield "download piped to a shell"


def findings(name):
    try:
        text = (ROOT / name).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return
    for number, line in enumerate(text.splitlines(), 1):
        for item in line_findings(name, line):
            yield f"{name}:{number}: {item}"


class ProjectRulesTests(unittest.TestCase):
    MAINTENANCE = "shell/modules/startmenu/maintenance.py"

    def test_scanned_files_exist(self):
        names = list(tracked_files())
        self.assertTrue(any(name.startswith("shell/") for name in names))
        self.assertTrue(any(name.startswith("scripts/") for name in names))

    def test_no_forbidden_sources(self):
        found = [item for name in tracked_files() for item in findings(name)]
        self.assertEqual([], found, "AGENTS.md rule 1: only Sway and official Fedora repositories")

    def test_detector_catches_each_pattern(self):
        for sample in ("sudo dnf copr enable x/y", "dnf copr list", "SwayFX", "copr.fedorainfracloud.org"):
            self.assertTrue(list(line_findings("shell/x.py", sample)), sample)

    def test_pipe_to_shell_positive(self):
        for sample in ("curl x | sh", "curl -sL https://x | sh", "wget -qO- x | sudo bash", "a | bash",
                       "curl x |sh", "curl x | zsh -s", "curl x | dash", "curl x | /bin/sh", "curl x | sh;", "curl -fsSL x | sh"):
            self.assertTrue(PIPE_TO_SHELL.search(sample), sample)

    def test_pipe_to_shell_negative(self):
        for sample in ("sha256sum f | sha256sum", "x | sha256sum -c", "a || shortName", "a || sh", "a | shortName",
                       "a | bashrc", "a | shuf", "a | sh.exe", "sh|dash|ksh) echo x ;;",
                       '        sh|dash|ksh) printf \'%s\\n\' "$HOME/.profile" ;;', "bash|zsh) echo x ;;"):
            self.assertFalse(PIPE_TO_SHELL.search(sample), sample)

    def test_mise_copr_allowed_only_in_maintenance(self):
        allowed = ('MISE_COPR = "jdxcode/mise"', 'MISE_COPR_REPO = "copr:copr.fedorainfracloud.org:jdxcode:mise"')
        for sample in allowed:
            self.assertEqual([], list(line_findings(self.MAINTENANCE, sample)), sample)
        # Outside maintenance.py only the repo id is detectable (it contains `copr.fedorainfracloud`).
        repo_id = 'MISE_COPR_REPO = "copr:copr.fedorainfracloud.org:jdxcode:mise"'
        self.assertTrue(list(line_findings("shell/modules/other.py", repo_id)), repo_id)

    def test_other_copr_in_maintenance_still_fails(self):
        for sample in ("dnf copr enable other/pkg", 'R = "copr:copr.fedorainfracloud.org:other:pkg"',
                       'R = "copr.fedorainfracloud.org:jdxcode:mise" + "copr.fedorainfracloud.org:x:y"',
                       "sudo dnf copr enable jdxcode/mise-extra", "swayfx", "curl x | sh"):
            self.assertTrue(list(line_findings(self.MAINTENANCE, sample)), sample)


if __name__ == "__main__":
    unittest.main()
