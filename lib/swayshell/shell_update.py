"""Preview stable releases or explicit development updates, with recovery."""

import argparse
import base64
import fcntl
import json
import os
import re
import select
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from swayshell import task_progress, units
from swayshell.config import ConfigError, atomic_bytes, atomic_json, xdg_dir
from swayshell.i18n import confirm, t
from swayshell.sway_reload import deferred_stop
from swayshell.units import recovery_guard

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
    # The user's attributes and ignore files (also under XDG_CONFIG_HOME) must not touch the scripts.
    "-c", "core.attributesFile=/dev/null",
    "-c", "core.excludesFile=/dev/null",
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
SEMVER = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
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
URL_CREDENTIALS = re.compile(r"(?<=://)[^/\s'\"]+@")
SUBJECT_LIMIT = 60
# Versions without visible subjects still cost a Git call: keep a bounded margin.
VERSION_LIMIT = 2 * SUBJECT_LIMIT
HEALTH_CHECK = """
import importlib
from pathlib import Path
import pkgutil
import sys
root = Path(sys.argv[1])
sys.path.insert(0, str(root / 'lib'))
import swayshell
for module in pkgutil.iter_modules(swayshell.__path__, 'swayshell.'):
    importlib.import_module(module.name)
from swayshell.config import load_json, validate_config
from swayshell.manifest import discover
validate_config(load_json(root / 'config/config.default.json'))
modules, errors = discover(root / 'shell/modules', official_roots=(root / 'shell/modules',))
if not modules or errors:
    raise SystemExit(1)
"""


class UpdateError(Exception):
    """Carries a localized error key; the failed command and its output travel apart, as detail."""

    def __init__(self, key, detail=()):
        super().__init__(key)
        self.detail = tuple(detail)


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


def run_git(args, *, error="startmenu.shell_update_git_failed", accepted=(0,), alternates=None, show_stdout=True,
            detached=False):
    """`detached` keeps a command that writes the checkout out of reach of Ctrl+C and of a closed terminal."""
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
            check=False, timeout=120, start_new_session=detached,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        output = (*text_lines(getattr(exc, "stderr", None)), *error_detail(exc))
        raise UpdateError(error, command_lines(args, output)) from exc
    # Decode explicitly: text mode translates embedded CR into record separators.
    result.stdout = decoded(result.stdout)
    result.stderr = decoded(result.stderr)
    if result.returncode not in accepted:
        output = git_output_lines(result) if show_stdout else text_lines(result.stderr)
        raise UpdateError(error, command_lines(args, (*output, exit_line(result.returncode))))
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
        raise UpdateError(error, error_detail(exc)) from exc
    return Checkout(worktree, git_dir, common_dir)


def published_release(path):
    """The release tag of the official copy published without Git data, or None. Reads files only.

    scripts/bootstrap.sh publishes a release there as plain files: from a local file, such as the one
    an installation medium carries, the copy has no .git until the first update.
    """
    try:
        destination = Path.home() / ".local/share/swayshell-src"
        worktree = path.resolve(strict=True)
        if (destination.is_symlink() or worktree != destination.resolve(strict=True)
                or worktree.stat().st_uid != os.getuid() or os.path.lexists(worktree / ".git")):
            return None
        descriptor = os.open(worktree / "VERSION", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                return None
            data = source.read(65)
        if len(data) > 64:
            return None
        tag = "v" + data.decode("ascii").removesuffix("\n")
    except (OSError, RuntimeError, ValueError):
        return None
    return tag if SEMVER.fullmatch(tag) else None


def available(path):
    if published_release(path):
        return True
    try:
        locate(path)
    except UpdateError:
        return False
    return True


def checkout_state(repo):
    # Read raw repository configuration before running commands that can honor it.
    config_error = "startmenu.shell_update_config"
    # Git cannot be told to skip $GIT_DIR/info/attributes, and `eol` or `ident` there would rewrite the scripts.
    # Like scripts/bootstrap.sh, refuse the file even when it is empty: anything there is a local override.
    try:
        (repo.common_dir / "info/attributes").lstat()
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise UpdateError(config_error, error_detail(exc)) from exc
    else:
        raise UpdateError(config_error)
    config_file = str(repo.common_dir / "config")
    config = {}
    # A malformed file makes Git list the entries read so far, secrets included: never show them.
    result = run_git(git_args("config", "--file", config_file, "--no-includes", "--null", "--list"),
                     error=config_error, show_stdout=False)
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
    if local_changes(repo):
        raise UpdateError("startmenu.shell_update_dirty")
    return ref, upstream, commit(repo.args, "HEAD")


def local_changes(repo):
    """Porcelain entries for everything that differs from the index, except Python caches."""
    status = run_git(git_args(*repo.args, "status", "--porcelain=v1", "-z", "--untracked-files=all",
                              "--ignored", "--ignore-submodules=none", "--")).stdout
    return [entry for entry in status.split("\0")
            if entry and not (entry.startswith("!! ") and "__pycache__" in entry[3:].split("/")[:-1])]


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


def decoded(data):
    """Captured output as text: it may be bytes, already text or absent."""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data or ""


def text_lines(data):
    """Printable lines of captured output."""
    return tuple(text for line in decoded(data).splitlines() if (text := printable(line)))


def git_output_lines(result):
    return [text for line in (result.stdout + result.stderr).splitlines() if (text := printable(line))]


def command_lines(args, output=()):
    """Technical detail of a failed command: printed only after an error message."""
    command = "\n".join(map(printable, shlex.join(map(str, args)).split("\n")))
    return (t("startmenu.terminal_command", command=command), *output)


def exit_line(code):
    return t("startmenu.shell_update_exit_code", code=code)


def error_detail(error):
    """Technical lines of an exception: ours carry them; the others explain themselves."""
    if isinstance(error, UpdateError):
        return error.detail
    return tuple(text for line in str(error).split("\n") if (text := printable(line)))


def print_lines(lines, file=None):
    """Print technical detail, hiding the credentials of any URL."""
    for line in lines:
        print(URL_CREDENTIALS.sub("***@", line), file=file)


def progress(key):
    """Tell the next step, also as the sentence of the progress window when there is one."""
    sentence = t(key)
    task_progress.status(sentence)
    # Flushed: the commands that follow write to the same terminal on their own.
    print(sentence, flush=True)


def incoming_subjects(preview_args, current, latest):
    """Return the incoming commit subjects, or None when Git cannot list them."""
    command = git_args(*preview_args, "log", "--no-merges", "--format=%s", f"{current}..{latest}", "--")
    try:
        result = run_git(command, accepted=range(256))
    except UpdateError as exc:
        print(t("startmenu.shell_update_log_failed"))
        print_lines(exc.detail)
        return None
    if result.returncode:
        print(t("startmenu.shell_update_log_failed"))
        print_lines(command_lines(command, (*git_output_lines(result), exit_line(result.returncode))))
        return None
    return subjects(result.stdout)


def version_tags(preview_args, *filters):
    """Return {tag: commit} for vX.Y.Z tags in the preview, filtered by reachability."""
    fields = "%(refname:strip=2)%00%(objecttype)%00%(objectname)%00%(*objecttype)%00%(*objectname)"
    output = run_git(git_args(*preview_args, "for-each-ref", f"--format={fields}", *filters,
                              "refs/tags/v*")).stdout
    tags = {}
    for line in output.splitlines():
        name, kind, oid, peeled_kind, peeled = (line.split("\0") + [""] * 5)[:5]
        if peeled:
            kind, oid = peeled_kind, peeled
        # Tag names are untrusted: only plain vX.Y.Z names pointing to commits are shown.
        if SEMVER.fullmatch(name) and kind == "commit" and OID.fullmatch(oid):
            tags[name] = oid
    return tags


def semver_key(tag):
    return tuple(map(int, SEMVER.fullmatch(tag).groups()))


def version_label(preview_args, name):
    """Describe a commit by its newest reachable vX.Y.Z tag, or None without tags."""
    tags = version_tags(preview_args, f"--merged={name}")
    if not tags:
        return None
    tag = max(tags, key=semver_key)
    target = commit(preview_args, name)
    if tags[tag] == target:
        return tag
    count = run_git(git_args(*preview_args, "rev-list", "--count", "--no-merges",
                             f"{tags[tag]}..{target}", "--")).stdout.strip()
    if not count.isdigit():
        raise UpdateError("startmenu.shell_update_git_failed")
    return t("startmenu.shell_update_version_ahead", version=tag, count=int(count))


def installed_version(preview_args, name):
    """Version label for the update window; missing tags or Git errors only hide it."""
    try:
        return version_label(preview_args, name)
    except UpdateError:
        return None


def version_groups(preview_args, current, latest):
    """Group incoming subjects by vX.Y.Z tag, newest first; None when there are no tags."""
    tags = version_tags(preview_args, f"--merged={latest}", f"--no-merged={current}")
    if not tags:
        return None
    ordered = sorted(tags, key=semver_key)
    groups = []
    # Each commit belongs to the oldest new version that contains it; the rest is unreleased.
    ranges = [(None, latest, ordered)]
    ranges += [(tag, tags[tag], ordered[:index]) for index, tag in reversed(list(enumerate(ordered)))]
    shown = 0
    for tag, tip, older in ranges[:VERSION_LIMIT + 1]:
        if shown >= SUBJECT_LIMIT:
            break
        exclude = [current, *(tags[name] for name in older)]
        output = run_git(git_args(*preview_args, "log", "--no-merges", "--format=%s", tip,
                                  "--not", *exclude, "--")).stdout
        if lines := subjects(output):
            groups.append((tag, lines))
            shown += len(lines)
    return groups


def print_changes(changes, groups):
    print(t("startmenu.shell_update_changes"))
    shown = 0
    for tag, lines in groups or [(None, changes)]:
        if shown >= SUBJECT_LIMIT:
            break
        if groups:
            print(t("startmenu.shell_update_version_heading",
                    version=tag or t("startmenu.shell_update_unreleased")))
        for subject in lines[:SUBJECT_LIMIT - shown]:
            print(f"  • {subject}")
        shown += min(len(lines), SUBJECT_LIMIT - shown)
    if len(changes) > shown:
        print(t("startmenu.shell_update_more", count=len(changes) - shown))


def configured_channel():
    path = xdg_dir("XDG_CONFIG_HOME", ".config") / "config.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        channel = data.get("updateChannel", "stable")
    except (OSError, ValueError, AttributeError) as exc:
        raise UpdateError("startmenu.shell_update_channel_invalid", error_detail(exc)) from exc
    if channel not in ("stable", "main"):
        raise UpdateError("startmenu.shell_update_channel_invalid")
    return channel


@contextmanager
def update_lock():
    directory = xdg_dir("XDG_STATE_HOME", ".local/state")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if os.fstat(directory_fd).st_uid != os.getuid():
            raise UpdateError("startmenu.shell_update_state_unsafe")
        os.fchmod(directory_fd, 0o700)
        if stat.S_IMODE(os.fstat(directory_fd).st_mode) != 0o700:
            raise UpdateError("startmenu.shell_update_state_unsafe")
        descriptor = os.open("update.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600,
                             dir_fd=directory_fd)
    finally:
        os.close(directory_fd)
    try:
        os.fchmod(descriptor, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise UpdateError("startmenu.shell_update_locked") from exc
        yield directory
    finally:
        os.close(descriptor)


def check_state_links(directory):
    """Refuse linked state files: a restore would refuse them and leave the new version in place."""
    runtime = directory / "resolved.json"
    if runtime.is_symlink():
        raise UpdateError("startmenu.shell_update_state_link", (t("cli.state_symlink", path=runtime),))
    if (directory / "last-working.json").is_symlink():
        raise UpdateError("startmenu.shell_update_recovery_failed")


def save_checkpoint(repo, current, directory, installed):
    check_state_links(directory)
    runtime = directory / "resolved.json"
    published = runtime.exists()
    data = {"worktree": str(repo.worktree), "commit": current, "installed": installed,
            "runtime": base64.b64encode(runtime.read_bytes()).decode("ascii") if published else None,
            "runtimeModified": runtime.stat().st_mtime_ns if published else None}
    atomic_json(directory / "last-working.json", data)
    return data


@contextmanager
def update_signal_guard():
    """Turn termination into an interruption so the checkpoint is restored."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def interrupt(signum, frame):
        raise KeyboardInterrupt

    previous = {}
    try:
        for signum in (signal.SIGTERM, signal.SIGHUP):
            previous[signum] = signal.signal(signum, interrupt)
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def critical_step(notice):
    """Hold back termination until the command in progress has ended, then deliver it.

    An exception raised inside subprocess.run kills its child with SIGKILL, and a killed `git merge`
    leaves index.lock behind, which blocks the rollback. This only protects the updater: the command
    must also run in its own session, out of reach of the signals sent to the whole process group.
    `notice` is printed on Ctrl+C, so that the wait does not look like a key that did nothing.
    """
    if threading.current_thread() is not threading.main_thread():
        return nullcontext()

    def announce(signum):
        if signum == signal.SIGINT:
            # Raising from a signal handler would kill the command being protected.
            with suppress(OSError, RuntimeError, ValueError):
                print(notice, flush=True)

    return deferred_stop(announce)


def has_own_commits(repo, current, target, installed):
    """Whether the version being left holds the person's commits; None when that cannot be told."""
    if not isinstance(installed, str) or not OID.fullmatch(installed):
        return None
    # What the update brought and what origin publishes is not theirs.
    command = git_args(*repo.args, "rev-list", "--count", "--ignore-missing", current,
                       "--not", target, installed, "--remotes=origin")
    try:
        return run_git(command).stdout.strip() != "0"
    except UpdateError:
        return None


def restore_checkpoint(repo, data, directory):
    with recovery_guard():
        _restore_checkpoint(repo, data, directory)


def _restore_checkpoint(repo, data, directory):
    if (not isinstance(data, dict) or data.get("worktree") != str(repo.worktree)
            or not isinstance(data.get("commit"), str) or not OID.fullmatch(data["commit"])):
        raise UpdateError("startmenu.shell_update_no_checkpoint")
    # Resolve exclusively in the installed repository: no fetch or preview objects.
    try:
        target = commit(repo.args, data["commit"])
    except UpdateError as exc:
        raise UpdateError("startmenu.shell_update_no_checkpoint", exc.detail) from exc
    try:
        runtime = base64.b64decode(data["runtime"], validate=True) if data.get("runtime") is not None else None
    except (ValueError, TypeError) as exc:
        raise UpdateError("startmenu.shell_update_no_checkpoint") from exc
    modified = data.get("runtimeModified")  # absent from the checkpoints of earlier versions
    if modified is not None and (type(modified) is not int or not 0 <= modified < 2 ** 63):
        raise UpdateError("startmenu.shell_update_no_checkpoint")
    runtime_path = directory / "resolved.json"
    # Refused before touching the checkout: atomic_bytes follows links, and this state file is ours.
    if runtime_path.is_symlink():
        raise UpdateError("startmenu.shell_update_recovery_failed", (t("cli.state_symlink", path=runtime_path),))
    current = commit(repo.args, "HEAD")
    ancestry = run_git(git_args(*repo.args, "merge-base", "--is-ancestor", current, target), accepted=(0, 1))
    if ancestry.returncode:
        backup = "swayshell-backup-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        run_git(git_args(*repo.args, "branch", "--", backup, current),
                error="startmenu.shell_update_recovery_failed", detached=True)
        own = has_own_commits(repo, current, target, data.get("installed"))
        if own:
            keep_in_sight(t("startmenu.shell_update_backup", branch=backup))
        elif own is None:
            keep_in_sight(t("startmenu.shell_update_backup_unknown", branch=backup))
    # --keep refuses to overwrite concurrent tracked edits; never clean user files.
    # Git replaces the ignored signals of recovery_guard with its own handlers: detach it too.
    run_git(git_args(*repo.args, "reset", "--keep", target), error="startmenu.shell_update_recovery_failed",
            detached=True)
    if runtime is None:
        runtime_path.unlink(missing_ok=True)
    else:
        atomic_bytes(runtime_path, runtime)
        # Its date says when it was published: what was edited since then is still applied at startup.
        if modified is not None:
            os.utime(runtime_path, ns=(modified, modified))


@dataclass(frozen=True)
class Adoption:
    """Git data staged outside a published copy until the person confirms the update."""

    staged: Checkout
    tag: str
    commit: str
    changes: list[str]


def stage_adoption(worktree, tag, directory):
    """Build in `directory` the Git data of a quick install at `tag`; `worktree` is only read."""
    staging = directory / "staging"
    run_git(git_args("init", "--template=", "--initial-branch=main", "--", str(staging)))
    repo = Checkout(worktree, staging / ".git", staging / ".git")
    for key, value in (("remote.origin.url", ORIGIN),
                       ("remote.origin.fetch", "+refs/heads/main:refs/remotes/origin/main"),
                       ("branch.main.remote", "origin"), ("branch.main.merge", "refs/heads/main")):
        run_git(git_args(*repo.args, "config", key, value))
    ref = f"refs/tags/{tag}"
    fetch = git_args(*repo.args, *FETCH, "--depth=1", "--", ORIGIN, f"{ref}:{ref}")
    try:
        run_git(fetch, error="startmenu.shell_update_fetch_failed")
    except UpdateError as failure:
        # Only an origin that answers can tell that the tag is missing; without it, this fails the same way.
        listing = run_git(git_args(*repo.args, "ls-remote", "--tags", "--refs", "--", ORIGIN),
                          error="startmenu.shell_update_fetch_failed").stdout.splitlines()
        releases = [name for line in listing
                    if SEMVER.fullmatch(name := line.partition("\trefs/tags/")[2])]
        if tag in releases:
            raise
        if not releases:
            raise UpdateError("startmenu.shell_update_no_release", failure.detail) from None
        script = shlex.quote(str(worktree / "scripts/bootstrap.sh"))
        way_out = t("startmenu.shell_update_adopt_install", script=script, release=max(releases, key=semver_key))
        raise UpdateError("startmenu.shell_update_adopt_unpublished", (way_out, *failure.detail)) from None
    head = commit(repo.args, ref)
    run_git(git_args(*repo.args, "update-ref", "HEAD", head))
    run_git(git_args(*repo.args, "read-tree", head))
    return Adoption(repo, tag, head, local_changes(repo))


def apply_adoption(adoption, directory):
    """Give the published copy its Git data. A changed copy is moved aside whole, never edited."""
    worktree, git_dir = adoption.staged.worktree, adoption.staged.git_dir
    if not adoption.changes:
        os.rename(git_dir, worktree / ".git")
        return
    fresh = directory / "swayshell-src"
    fresh.mkdir()
    run_git(git_args("--git-dir", str(git_dir), "--work-tree", str(fresh), "checkout-index", "--all", "--index"),
            detached=True)
    os.chmod(fresh, stat.S_IMODE(worktree.stat().st_mode))
    os.rename(git_dir, fresh / ".git")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    previous = worktree.with_name(f"{worktree.name}.previous.{stamp}")
    with recovery_guard():
        os.rename(worktree, previous)
        try:
            os.rename(fresh, worktree)
        except BaseException:
            os.rename(previous, worktree)
            raise
    keep_in_sight(t("startmenu.shell_update_adopt_backup", path=previous))


def print_adoption(adoption):
    print(t("startmenu.shell_update_adopt", version=adoption.tag))
    if not adoption.changes:
        return
    print(t("startmenu.shell_update_adopt_changes"))
    for entry in adoption.changes[:SUBJECT_LIMIT]:
        print(f"  • {printable(entry[3:])}")
    if len(adoption.changes) > SUBJECT_LIMIT:
        print(t("startmenu.shell_update_more", count=len(adoption.changes) - SUBJECT_LIMIT))


def rollback_checkout(path, directory, *, assume_yes=False):
    if published_release(path):
        # Never updated: there is nothing to go back to.
        raise UpdateError("startmenu.shell_update_no_checkpoint")
    repo = locate(path)
    state = checkout_state(repo)
    checkpoint = directory / "last-working.json"
    try:
        # Only a regular file: not a link, nor a pipe that would block the read.
        if not stat.S_ISREG(checkpoint.lstat().st_mode):
            raise UpdateError("startmenu.shell_update_no_checkpoint")
        data = json.loads(checkpoint.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise UpdateError("startmenu.shell_update_no_checkpoint", error_detail(exc)) from exc
    if not assume_yes and not confirm("startmenu.shell_update_rollback_confirm"):
        print(t("startmenu.shell_update_cancelled"))
        return 1
    if checkout_state(repo) != state:
        raise UpdateError("startmenu.shell_update_changed")
    progress("startmenu.shell_update_restoring")
    with recovery_guard():
        restore_version(repo, data, directory, [str(repo.worktree / "bin/swayshellctl"), "restart"],
                        republish=True)
    print(t("startmenu.shell_update_restored"))
    return 0


def update_checkout(path, *, directory, assume_yes=False, channel=None):
    channel = configured_channel() if channel is None else channel
    if channel not in ("stable", "main"):
        raise UpdateError("startmenu.shell_update_channel_invalid")
    tag = published_release(path)
    if tag is None:
        repo = locate(path)
        state = checkout_state(repo)
        print_header(channel)
        # Interrupted (SIGTERM) or terminal closed (SIGHUP): the preview folder must not outlive it.
        with update_signal_guard(), task_progress.copied_output() as shown:
            return preview_update(path, repo, state, None, directory=directory, assume_yes=assume_yes,
                                  channel=channel, shown=shown)
    worktree = path.resolve(strict=True)
    print_header(channel)
    # A closed window or SIGTERM must remove the staging folder too.
    with update_signal_guard(), task_progress.copied_output() as shown, \
            tempfile.TemporaryDirectory(prefix=".swayshell-adopt-", dir=worktree.parent) as temp:
        adoption = stage_adoption(worktree, tag, Path(temp))
        print_adoption(adoption)
        return preview_update(path, adoption.staged, None, adoption,
                              directory=directory, assume_yes=assume_yes, channel=channel, shown=shown)


def print_header(channel):
    print(t("startmenu.terminal_action", action=t("startmenu.update_shell")))
    print(t("startmenu.shell_update_channel", channel=channel))
    progress("startmenu.shell_update_checking")


def keep_in_sight(sentence):
    """Print it and add it to the progress window's final sentence: Details stays folded."""
    task_progress.note(sentence, keep=True)
    discard_closed_output()  # also reached during a recovery, which a failed print would cut short
    print(sentence)


def nothing_to_apply(message):
    """Say why nothing changes, also as the last sentence of the progress window."""
    print(message)
    task_progress.note(message)
    return 0


def preview_update(path, repo, state, adoption, *, directory, assume_yes, channel, shown):
    """Show what would arrive and, once confirmed, apply it; `adoption` is set for a published copy."""
    current = adoption.commit if adoption else state[2]
    # Both channels fetch main and release tags (explicit refspecs; --no-tags stays): tags name the
    # versions, and a `--depth 1` checkout of main only links to a release through main's history.
    upstream = ("refs/heads/main:refs/remotes/origin/main",
                "refs/tags/v*:refs/tags/v*" if channel == "main" else "refs/tags/*:refs/tags/*")

    # Preview in a disposable repository so a decline or divergence leaves
    # the installed repository (including FETCH_HEAD and its objects) intact.
    with tempfile.TemporaryDirectory(prefix="swayshell-update-") as temp:
        preview = Path(temp) / "preview.git"
        object_format = run_git(git_args(*repo.args, "rev-parse", "--show-object-format")).stdout.strip()
        if object_format not in {"sha1", "sha256"}:
            raise UpdateError("startmenu.shell_update_git_failed")
        run_git(git_args("init", "--bare", "--template=", f"--object-format={object_format}", "--", str(preview)))
        preview_args = ("--git-dir", str(preview))
        fetch = git_args(*preview_args, *FETCH, "--", ORIGIN, *upstream)
        run_git(fetch, error="startmenu.shell_update_fetch_failed")
        if channel == "stable":
            tags = run_git(git_args(*preview_args, "tag", "--list")).stdout.splitlines()
            releases = [(tuple(map(int, match.groups())), tag) for tag in tags
                        if (match := SEMVER.fullmatch(tag))]
            if not releases:
                raise UpdateError("startmenu.shell_update_no_release")
            _, tag = max(releases)
            # Peel the exact published tag to a commit; reject trees and blobs.
            latest = commit(preview_args, f"refs/tags/{tag}")
            print(t("startmenu.shell_update_release", version=tag))
        else:
            latest = commit(preview_args, "refs/remotes/origin/main")
        if latest == current:
            version = installed_version(preview_args, current)
            return nothing_to_apply(t("startmenu.shell_update_current_version", version=version) if version
                                    else t("startmenu.shell_update_current"))
        alternates = preview / "objects"
        ancestry = run_git(git_args(*repo.args, "merge-base", "--is-ancestor", current, latest),
                           accepted=(0, 1), alternates=alternates)
        if ancestry.returncode:
            # Ask the preview: it is never shallow, so no parents are hidden. 128 is Git's status for
            # any fatal error. The expected one is a walk needing history that only a shallow checkout
            # lacks (main was rewritten); in a complete checkout it is a real failure (such as a
            # damaged object), shown as such instead of as a divergence.
            if channel == "stable":
                command = git_args(*preview_args, "merge-base", "--is-ancestor", latest, current)
                reverse = run_git(command, accepted=(0, 1, 128), alternates=repo.common_dir / "objects")
                if reverse.returncode == 128 and run_git(
                        git_args(*repo.args, "rev-parse", "--is-shallow-repository")).stdout.strip() != "true":
                    output = (*git_output_lines(reverse), exit_line(reverse.returncode))
                    raise UpdateError("startmenu.shell_update_git_failed", command_lines(command, output))
                if not reverse.returncode:
                    return nothing_to_apply(t("startmenu.shell_update_ahead_stable"))
            raise UpdateError("startmenu.shell_update_diverged")
        # The preview holds the full history of latest, so current is there too.
        installed, incoming = (installed_version(preview_args, name) for name in (current, latest))
        if installed or incoming:
            unknown = t("startmenu.shell_update_version_unknown")
            print(t("startmenu.shell_update_versions", current=installed or unknown, latest=incoming or unknown))
        changes = incoming_subjects(preview_args, current, latest)
        if changes:
            try:
                groups = version_groups(preview_args, current, latest)
            except UpdateError:
                groups = None
            print_changes(changes, groups)
        # Only when there is something to apply: up to date, the folder stays where it is.
        if adoption and adoption.changes:
            print(t("startmenu.shell_update_adopt_keep", path=adoption.staged.worktree))
        if not assume_yes and not confirm("startmenu.shell_update_confirm", review=shown.getvalue()):
            print(t("startmenu.shell_update_cancelled"))
            return 1

    # Where the Git data will be once a published copy is adopted.
    final = Checkout(repo.worktree, repo.worktree / ".git", repo.worktree / ".git") if adoption else repo
    fetch = (*FETCH, "--no-write-fetch-head", "--", ORIGIN, latest)
    merge = git_args(*final.args, "merge", "--ff-only", "--no-overwrite-ignore", "--", latest)
    cli = repo.worktree / "bin/swayshellctl"
    apply = [str(cli), "apply"]
    restart = [str(cli), "restart"]

    def unchanged():
        if adoption:
            return published_release(path) == adoption.tag and local_changes(repo) == adoption.changes
        return locate(path) == repo and checkout_state(repo) == state

    if not unchanged():
        raise UpdateError("startmenu.shell_update_changed")
    progress("startmenu.shell_update_downloading")
    run_git(git_args(*repo.args, *fetch), error="startmenu.shell_update_fetch_failed")
    if not unchanged():
        raise UpdateError("startmenu.shell_update_changed")
    # Before an adoption moves or changes the copy, not only before the merge.
    check_state_links(directory)
    # Translated now: the merge can restore or replace the catalogues.
    stopping = t("startmenu.shell_update_finishing_step")
    if adoption:
        # Only now, confirmed and with everything downloaded, is the copy touched.
        # Held back: the person must be told where their copy went before the update stops.
        with critical_step(stopping):
            apply_adoption(adoption, repo.git_dir.parents[1])
        repo = locate(path)
        if repo != final or checkout_state(repo)[2] != current:
            raise UpdateError("startmenu.shell_update_changed")
    checkpoint = save_checkpoint(repo, current, directory, latest)
    # Translated before the merge: the restored catalogues may not have the message.
    failed_restored = t("startmenu.shell_update_failed_restored")
    # The recovery stays inside: outside, termination would end the process before it restores.
    with update_signal_guard():
        try:
            progress("startmenu.shell_update_installing")
            with critical_step(stopping):
                run_git(merge, error="startmenu.shell_update_merge_failed", detached=True)
            progress("startmenu.shell_update_applying")
            with critical_step(stopping):
                run_cli(cli, apply, "startmenu.shell_update_apply_failed")
            health_check(repo)
            handler = repo.worktree / "shell/modules/startmenu/exe_handler.py"
            try:
                with critical_step(stopping):
                    run_cli(cli, ["/usr/bin/python3", "-IB", str(handler), "install"],
                            "install.default_app_failed")
            except (UpdateError, OSError, ConfigError) as exc:
                print(t("install.default_app_failed", name="Proton"), file=sys.stderr)
                print_lines(error_detail(exc), file=sys.stderr)
            progress("startmenu.shell_update_restarting")
            with critical_step(stopping):
                run_cli(cli, restart, "startmenu.shell_update_restart_failed")
        except (UpdateError, OSError, ConfigError, KeyboardInterrupt) as failure:
            try:
                try:
                    announce_and_restore(repo, checkpoint, directory, restart)
                except KeyboardInterrupt:
                    # A signal cut in before the guard was up: under it none can interrupt.
                    announce_and_restore(repo, checkpoint, directory, restart)
            except (UpdateError, OSError, ConfigError) as exc:
                second = error_detail(exc)
                # The second failure's own message, unless it is the one about to be shown.
                if isinstance(exc, UpdateError) and str(exc) != "startmenu.shell_update_recovery_failed":
                    second = (t(str(exc)), *second)
                raise UpdateError("startmenu.shell_update_recovery_failed",
                                  (*error_detail(failure), *second)) from exc
            task_progress.note(failed_restored)
            print(t("startmenu.shell_update_restored"))
            raise
    print(t("startmenu.shell_update_done"))
    return 0


def opens_panels(repo):
    """Whether the checkout's key helper handles the panel shortcuts (read, never run)."""
    try:
        return b"toggleStartMenu" in (repo.worktree / "scripts/sway-keys.sh").read_bytes()
    except OSError:
        return False


def announce_and_restore(repo, checkpoint, directory, command):
    """Restore under the guard, announcement included, so no signal can cut in between."""
    with recovery_guard():
        # A closed terminal makes printing fail: that must not stop the recovery.
        with suppress(OSError):
            progress("startmenu.shell_update_restoring")
        restore_version(repo, checkpoint, directory, command)


def has_external_modules(runtime_path):
    try:
        modules = json.loads(runtime_path.read_text(encoding="utf-8"))["modules"]
        return any(entry.get("external") for entry in modules.values())
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def restore_version(repo, checkpoint, directory, command, *, republish=False):
    """Return to the checkpoint, its installed user units included, and restart it.

    `republish` is for a manual rollback: the saved runtime predates what was changed or revoked since.
    """
    discard_closed_output()  # nothing printed on the way back may cut the recovery short
    # This process may predate the version being left: learn its units while they are still there.
    abandoned = units.source_hashes(repo.worktree)
    # An older sway-keys.sh rejects the panel actions that the bindings written for this one still send.
    # Translate now too: the restored catalogues may not have the message.
    had_panels = opens_panels(repo)
    warning = t("startmenu.shell_update_rollback_keys", path=repo.worktree / "scripts/install.sh")
    try:
        restore_checkpoint(repo, checkpoint, directory)
    finally:
        # Also after a partial restore: the checkout may already be the old one.
        if had_panels and not opens_panels(repo):
            keep_in_sight(warning)
    cli = repo.worktree / "bin/swayshellctl"
    health_check(repo)
    run_cli(cli, [str(cli), "--help"], "startmenu.shell_update_health_failed")
    failure = None
    # The restored checkout may predate the unit refresh of `restart`: do it from here.
    try:
        units.restore(repo.worktree, abandoned)
    except ConfigError as error:
        discard_closed_output()
        print(error)
        failure = error
    if republish:
        try:
            run_cli(cli, [str(cli), "apply"], "startmenu.shell_update_restart_failed")
        except UpdateError:
            # The saved runtime stays as the last one that worked, unless it would load external code unchecked.
            # `restart` then builds it again.
            if has_external_modules(directory / "resolved.json"):
                (directory / "resolved.json").unlink(missing_ok=True)
    # Restart even then: the running processes may still hold the abandoned version.
    run_cli(cli, command, "startmenu.shell_update_restart_failed")
    if failure:
        raise UpdateError("startmenu.shell_update_restart_failed") from failure


def health_check(repo):
    # A fresh interpreter avoids already-imported modules from the previous checkout.
    # -I isolates user Python paths; -B leaves the checkout untouched.
    run_cli(repo.worktree / "bin/swayshellctl",
            [sys.executable, "-I", "-B", "-c", HEALTH_CHECK, str(repo.worktree)],
            "startmenu.shell_update_health_failed")


def discard_closed_output():
    """Send the output to /dev/null once its terminal is closed: writing to it fails."""
    poller = select.poll()
    for descriptor in (1, 2):
        poller.register(descriptor, select.POLLOUT)
    closed = [descriptor for descriptor, events in poller.poll(0) if events & (select.POLLHUP | select.POLLERR)]
    if closed:
        null = os.open(os.devnull, os.O_WRONLY)
        for descriptor in closed:
            os.dup2(null, descriptor)
        os.close(null)


def run_cli(cli, command, error):
    try:
        if cli.resolve(strict=True) != cli:
            rejected = "startmenu.shell_update_cli_link"
        elif not cli.is_file():
            rejected = "startmenu.shell_update_cli_not_file"
        elif not os.access(cli, os.X_OK):
            rejected = "startmenu.shell_update_cli_not_executable"
        else:
            rejected = None
        if rejected:
            raise UpdateError(error, command_lines(command, (t(rejected, path=printable(str(cli))),)))
        # A restart also reloads and restarts units, and may undo it: give it time for all of that.
        timeout = units.RESTART_BUDGET + 60 if command[-1] == "restart" else 120
        # --help only proves that the CLI starts: its text is noise on screen.
        quiet = command[-1] == "--help"
        # The command inherits the output: in a closed terminal its first message would make it fail.
        discard_closed_output()
        # Its own session: a signal to the updater's process group must not cut apply or restart short.
        result = subprocess.run(command, check=False, timeout=timeout, capture_output=quiet,  # noqa: S603 - validated absolute checkout CLI, fixed action
                                start_new_session=True)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        output = (*text_lines(getattr(exc, "stderr", None)), *error_detail(exc))
        raise UpdateError(error, command_lines(command, output)) from exc
    if result.returncode:
        # Unless captured, its output already went to the terminal.
        output = (*text_lines(result.stderr), exit_line(result.returncode))
        raise UpdateError(error, command_lines(command, output))


def update(path, *, on_success=None, assume_yes=False, channel=None, rollback=False):
    try:
        if os.geteuid() == 0:
            # As root the checkout, its state and the user units would end up owned by root.
            raise UpdateError("cli.module_as_root")
        with update_lock() as directory:
            if rollback:
                result = rollback_checkout(path, directory, assume_yes=assume_yes)
            else:
                result = update_checkout(path, directory=directory, assume_yes=assume_yes, channel=channel)
        if result == 0 and on_success is not None:
            on_success()
        return result
    except UpdateError as error:
        print(t(str(error)))
        print_lines(error.detail)
    except (EOFError, KeyboardInterrupt):
        print(t("startmenu.maintenance_interrupted"))
    except (OSError, ConfigError) as error:
        print(t("startmenu.maintenance_exec_failed"))
        print_lines(error_detail(error))
    return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", type=Path, default=Path(__file__).resolve().parents[2],
                        help="Git checkout to update (default: installed checkout)")
    parser.add_argument("--yes", action="store_true", help="Update without asking for confirmation")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--channel", choices=("stable", "main"), help=t("startmenu.shell_update_channel_help"))
    mode.add_argument("--rollback", action="store_true", help=t("startmenu.shell_update_rollback"))
    args = parser.parse_args(argv)
    return update(args.path, assume_yes=args.yes, channel=args.channel, rollback=args.rollback)


if __name__ == "__main__":
    raise SystemExit(main())
