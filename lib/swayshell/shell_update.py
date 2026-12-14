"""Preview and apply fast-forward updates from the official swayshell repository."""

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import tempfile

from swayshell.i18n import confirm, t


GIT = "/usr/bin/git"
ORIGIN = "https://github.com/gsus67/swayshell.git"
OPTIONS = (
    "-c", "core.filemode=true",
    "-c", "core.autocrlf=false",
    "-c", "core.eol=lf",
    "-c", "core.ignorecase=false",
    "-c", "core.symlinks=true",
    "-c", "core.hooksPath=/dev/null",
    "-c", "core.fsmonitor=false",
    "-c", "http.followRedirects=false",
    "-c", "submodule.recurse=false",
    "-c", "protocol.allow=never",
    "-c", "gc.auto=0",
)
FETCH = ("fetch", "--no-tags", "--no-recurse-submodules", "--no-auto-maintenance")
CONFIG_KEYS = {
    "core.repositoryformatversion", "core.bare", "core.logallrefupdates", "core.precomposeunicode",
    # Git writes these keys in normal clones. OPTIONS overrides every value.
    "core.filemode", "core.autocrlf", "core.eol", "core.ignorecase", "core.symlinks",
    "core.safecrlf", "core.hookspath", "core.fsmonitor", "extensions.objectformat",
    "extensions.refstorage", "remote.origin.url", "remote.origin.fetch", "user.name", "user.email",
    "pull.ff", "pull.rebase",
}
BRANCH_KEY = re.compile(r"branch\..+\.(remote|merge|rebase)")
OID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
ANSI_ESCAPE = re.compile(
    # Strip string controls before their introducers, including unterminated strings.
    r"(?:\x1b\]|\x9d).*?(?:\x07|\x1b\\|\x9c|$)"
    r"|(?:\x1b[P_X^]|[\x90\x98\x9e\x9f]).*?(?:\x1b\\|\x9c|$)"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|\x1b[ -/]*[0-~]|[\x80-\x9f]",
    re.DOTALL,
)
TECHNICAL_PREFIX = re.compile(
    r"(?:build|chore|ci|docs|feat|fix|perf|refactor|revert|style|test)(?:\([^()]*\))?!?:\s*", re.IGNORECASE)
MERGE_SUBJECT = re.compile(r"merge\s+pull\s+request\b", re.IGNORECASE)
SUBJECT_LIMIT = 15


class UpdateError(Exception):
    """Carries a localized error key without including untrusted Git output."""


@dataclass(frozen=True)
class Checkout:
    worktree: Path
    git_dir: Path
    common_dir: Path

    @property
    def args(self):
        return ("--git-dir", str(self.git_dir), "--work-tree", str(self.worktree))


def git_args(*args):
    return [GIT, *OPTIONS, *args]


def run_git(args, *, error="startmenu.shell_update_git_failed", accepted=(0,), alternates=None):
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null",
        GIT_ALLOW_PROTOCOL="https", GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0",
        GIT_NO_REPLACE_OBJECTS="1", GIT_GRAFT_FILE="/dev/null", GIT_ATTR_NOSYSTEM="1",
        LC_ALL="C",
    )
    if alternates:
        env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = json.dumps(str(alternates), ensure_ascii=False)
    try:
        result = subprocess.run(  # noqa: S603 - absolute Git, isolated configuration and validated arguments
            args, cwd="/", env=env, stdin=subprocess.DEVNULL, capture_output=True,
            check=False, timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise UpdateError(error) from exc
    if result.returncode not in accepted:
        raise UpdateError(error)
    # Decode explicitly: text mode translates embedded CR into record separators.
    result.stdout = result.stdout.decode("utf-8", errors="replace")
    result.stderr = result.stderr.decode("utf-8", errors="replace")
    return result


def locate(path):
    error = "startmenu.shell_update_no_git"
    try:
        worktree = path.resolve(strict=True)
        marker = worktree / ".git"
        if not (marker.is_dir() or marker.is_file()):
            raise UpdateError(error)
        directory = run_git(git_args("rev-parse", "--resolve-git-dir", str(marker)), error=error).stdout.rstrip("\n")
        git_dir = Path(directory).resolve(strict=True)
        common_dir = git_dir
        common = git_dir / "commondir"
        if common.exists():
            common_dir = (git_dir / common.read_text(encoding="utf-8").rstrip("\n")).resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise UpdateError(error) from exc
    return Checkout(worktree, git_dir, common_dir)


def available(path):
    try:
        locate(path)
    except UpdateError:
        return False
    return True


def checkout_state(repo):
    # Read raw repository configuration before running commands that can honor it.
    config_error = "startmenu.shell_update_config"
    config_file = str(repo.common_dir / "config")
    config = {}
    result = run_git(git_args("config", "--file", config_file, "--no-includes", "--null", "--list"), error=config_error)
    for record in result.stdout.split("\0"):
        if not record:
            continue
        key, _, value = record.partition("\n")
        if key not in CONFIG_KEYS and not BRANCH_KEY.fullmatch(key):
            raise UpdateError(config_error)
        config.setdefault(key, []).append(value)
    if config.get("remote.origin.url") != [ORIGIN]:
        raise UpdateError("startmenu.shell_update_origin")

    branch_error = "startmenu.shell_update_branch"
    ref = run_git(git_args(*repo.args, "symbolic-ref", "--quiet", "HEAD"), error=branch_error).stdout.strip()
    branch = ref.removeprefix("refs/heads/")
    upstream, *duplicates = config.get(f"branch.{branch}.merge", [""])
    if (branch == ref or duplicates or config.get(f"branch.{branch}.remote") != ["origin"]
            or not upstream.startswith("refs/heads/")):
        raise UpdateError(branch_error)
    run_git(git_args("check-ref-format", upstream), error=branch_error)
    index = run_git(git_args(*repo.args, "ls-files", "-v", "--stage", "-z", "--")).stdout.split("\0")
    if any(entry.startswith("S ") or entry[:1].islower() or entry[2:9] == "160000 " for entry in index):
        raise UpdateError(config_error)
    status = run_git(git_args(*repo.args, "status", "--porcelain=v1", "-z", "--untracked-files=all",
                              "--ignored", "--ignore-submodules=none", "--")).stdout
    if any(entry and not (entry.startswith("!! ") and "__pycache__" in entry[3:].split("/")[:-1])
           for entry in status.split("\0")):
        raise UpdateError("startmenu.shell_update_dirty")
    return ref, upstream, commit(repo.args, "HEAD")


def commit(repo_args, name):
    value = run_git(git_args(*repo_args, "rev-parse", "--verify", "--end-of-options", f"{name}^{{commit}}")).stdout.strip()
    if not OID.fullmatch(value):
        raise UpdateError("startmenu.shell_update_git_failed")
    return value


def printable(value):
    return "".join(char for char in ANSI_ESCAPE.sub("", value) if char.isprintable())


def subjects(stdout):
    # Commit subjects are untrusted data: keep them plain, short and free of technical noise.
    lines = []
    for line in stdout.split("\n"):
        text = printable(line).strip()
        if not text or MERGE_SUBJECT.match(text):
            continue
        if prefix := TECHNICAL_PREFIX.match(text):
            text = text[prefix.end():].strip()
        if text:
            lines.append(text)
    return lines


def incoming_subjects(repo_args, current, latest, alternates):
    """Return the incoming commit subjects, or None when Git cannot list them."""
    try:
        result = run_git(git_args(*repo_args, "log", "--no-merges", "--format=%s", f"{current}..{latest}", "--"),
                         alternates=alternates, accepted=range(256))
    except UpdateError:
        print(t("startmenu.shell_update_log_failed"))
        return None
    if result.returncode:
        print(t("startmenu.shell_update_log_failed"))
        for line in (result.stdout + result.stderr).splitlines():
            if text := printable(line):
                print(text)
        return None
    return subjects(result.stdout)


def show_command(args):
    print(t("startmenu.terminal_command", command=printable(shlex.join(args))))


def update_checkout(path, *, assume_yes=False):
    repo = locate(path)
    state = checkout_state(repo)
    _, upstream, current = state
    host = printable(socket.gethostname())
    print(t("startmenu.terminal_action", action=t("startmenu.update_shell")))
    print(t("startmenu.terminal_source", host=host, source=ORIGIN))

    # Preview in a disposable repository so a decline or divergence leaves
    # the installed repository (including FETCH_HEAD and its objects) intact.
    with tempfile.TemporaryDirectory(prefix="swayshell-update-") as temp:
        preview = Path(temp) / "preview.git"
        object_format = run_git(git_args(*repo.args, "rev-parse", "--show-object-format")).stdout.strip()
        if object_format not in {"sha1", "sha256"}:
            raise UpdateError("startmenu.shell_update_git_failed")
        run_git(git_args("init", "--bare", "--template=", f"--object-format={object_format}", "--", str(preview)))
        preview_args = ("--git-dir", str(preview))
        fetch = git_args(*preview_args, *FETCH, "--", ORIGIN, upstream)
        show_command(fetch)
        run_git(fetch, error="startmenu.shell_update_fetch_failed")
        latest = commit(preview_args, "FETCH_HEAD")
        if latest == current:
            print(t("startmenu.shell_update_current"))
            return 0
        alternates = preview / "objects"
        ancestry = run_git(git_args(*repo.args, "merge-base", "--is-ancestor", current, latest),
                           accepted=(0, 1), alternates=alternates)
        if ancestry.returncode:
            raise UpdateError("startmenu.shell_update_diverged")
        changes = incoming_subjects(repo.args, current, latest, alternates)
        if changes:
            print(t("startmenu.shell_update_changes"))
            for subject in changes[:SUBJECT_LIMIT]:
                print(f"  • {subject}")
            if len(changes) > SUBJECT_LIMIT:
                print(t("startmenu.shell_update_more", count=len(changes) - SUBJECT_LIMIT))
        if not assume_yes and not confirm("startmenu.shell_update_confirm"):
            print(t("startmenu.shell_update_cancelled"))
            return 1

    fetch = git_args(*repo.args, *FETCH, "--no-write-fetch-head", "--", ORIGIN, latest)
    merge = git_args(*repo.args, "merge", "--ff-only", "--no-overwrite-ignore", "--", latest)
    cli = repo.worktree / "bin/swayshellctl"
    apply = [str(cli), "apply"]
    restart = [str(cli), "restart"]
    for command in (fetch, merge, apply, restart):
        show_command(command)
    if locate(path) != repo or checkout_state(repo) != state:
        raise UpdateError("startmenu.shell_update_changed")
    run_git(fetch, error="startmenu.shell_update_fetch_failed")
    if locate(path) != repo or checkout_state(repo) != state:
        raise UpdateError("startmenu.shell_update_changed")
    run_git(merge, error="startmenu.shell_update_merge_failed")
    run_cli(cli, apply, "startmenu.shell_update_apply_failed")
    run_cli(cli, restart, "startmenu.shell_update_restart_failed")
    print(t("startmenu.shell_update_done"))
    return 0


def run_cli(cli, command, error):
    try:
        if cli.resolve(strict=True) != cli or not cli.is_file() or not os.access(cli, os.X_OK):
            raise UpdateError(error)
        result = subprocess.run(command, check=False)  # noqa: S603 - validated absolute checkout CLI, fixed action
    except (OSError, RuntimeError) as exc:
        raise UpdateError(error) from exc
    if result.returncode:
        raise UpdateError(error)


def update(path, *, on_success=None, assume_yes=False):
    try:
        result = update_checkout(path, assume_yes=assume_yes)
        if result == 0 and on_success is not None:
            on_success()
        return result
    except UpdateError as error:
        print(t(str(error)))
    except (EOFError, KeyboardInterrupt):
        print(t("startmenu.maintenance_interrupted"))
    except OSError:
        print(t("startmenu.maintenance_exec_failed"))
    return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", type=Path, default=Path(__file__).resolve().parents[2],
                        help="Git checkout to update (default: installed checkout)")
    parser.add_argument("--yes", action="store_true", help="Update without asking for confirmation")
    args = parser.parse_args(argv)
    return update(args.path, assume_yes=args.yes)


if __name__ == "__main__":
    raise SystemExit(main())
