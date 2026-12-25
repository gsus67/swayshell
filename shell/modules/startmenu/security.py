"""Opt-in SDDM configuration. Elevate only a fixed, isolated Python program."""

import json
import os
import pwd
import re
import subprocess
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
try:
    from swayshell import privileged_unit
except ImportError:  # A broken install: no change can be made, and none was started.
    privileged_unit = None

DROPIN = Path("/etc/sddm.conf.d/zz-swayshell-autologin.conf")
SESSION_ROOTS = (Path("/usr/share/wayland-sessions"), Path("/usr/share/xsessions"))
TOKEN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")
MARKER = "# swayshell: managed autologin\n"
CHANGE_TIMEOUT_SECONDS = 120

# This literal is passed to the system interpreter, never a writable script as root.
ROOT_HELPER = r'''
import fcntl
import os
from pathlib import Path
import pwd
import re
import stat
import sys
import tempfile

MARKER = "# swayshell: managed autologin\n"
TOKEN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")

def trusted(path, owner, directory=False):
    info = path.lstat()
    return (info.st_uid == owner and not info.st_mode & 0o022
            and (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)))

def configure(action, user, session, *, directory=Path("/etc/sddm.conf.d"),
              roots=(Path("/usr/share/wayland-sessions"), Path("/usr/share/xsessions")), owner=0,
              shells=Path("/etc/shells")):
    if action not in {"enable", "disable"}:
        raise ValueError("action")
    if action == "enable":
        if not TOKEN.fullmatch(user) or not TOKEN.fullmatch(session) or ".." in session:
            raise ValueError("identity")
        account = pwd.getpwnam(user)
        caller = os.environ.get("PKEXEC_UID", "")
        if (not caller.isascii() or not caller.isdecimal() or account.pw_uid < 1000
                or account.pw_uid != int(caller) or not session.endswith(".desktop")):
            raise ValueError("identity")
        allowed_shells = {line.strip() for line in shells.read_text().splitlines()
                  if line.strip() and not line.lstrip().startswith("#")}
        if (account.pw_shell not in allowed_shells or not Path(account.pw_shell).is_absolute()
                or Path(account.pw_shell).name in {"nologin", "false"}):
            raise ValueError("shell")
        if not any(trusted(root, owner, True) and trusted(root / session, owner)
                   for root in roots if (root / session).exists()):
            raise ValueError("session")
    if not directory.exists():
        if action == "disable":
            return
        directory.mkdir(mode=0o755)
    if not trusted(directory, owner, True):
        raise ValueError("directory")
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        target = directory / "zz-swayshell-autologin.conf"
        if target.exists() or target.is_symlink():
            if not trusted(target, owner):
                raise ValueError("ownership")
            content = target.read_text()
            pattern = re.escape(MARKER) + r"\[Autologin\]\nUser=[A-Za-z0-9_.-]+\nSession=[A-Za-z0-9_.-]+\.desktop\nRelogin=false\n"
            if not re.fullmatch(pattern, content):
                raise ValueError("marker")
        if action == "disable":
            target.unlink(missing_ok=True)
            os.fsync(fd)
            return
        content = MARKER + "[Autologin]\nUser=" + user + "\nSession=" + session + "\nRelogin=false\n"
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=directory, prefix=".swayshell-", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(content.encode())
                stream.flush()
                os.fchmod(stream.fileno(), 0o644)
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            os.fsync(fd)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    finally:
        os.close(fd)

if __name__ == "__main__":
    try:
        if os.geteuid() != 0 or len(sys.argv) != 4:
            raise ValueError("arguments")
        configure(*sys.argv[1:])
    except (OSError, ValueError, KeyError, UnicodeError):
        sys.exit(1)
'''


def read_enabled(dropin):
    """Only an absent file means disabled; anything unreadable or foreign is unknown."""
    if dropin.is_symlink():
        raise ValueError("drop-in is a symbolic link")
    try:
        text = dropin.read_text()
    except FileNotFoundError:
        return False
    if not text.startswith(MARKER + "[Autologin]\n"):
        raise ValueError("drop-in is not managed by this shell")
    return True


def probe(*, dropin=DROPIN, roots=SESSION_ROOTS, shells=Path("/etc/shells")):
    sessions = sorted({entry.name for root in roots for entry in root.glob("*.desktop")
                       if not entry.is_symlink() and entry.is_file() and TOKEN.fullmatch(entry.name)
                       and ".." not in entry.name})
    enabled = read_enabled(dropin)
    user = ""
    reason = "security.invalid_account"
    try:
        account = pwd.getpwuid(os.getuid())
        user = account.pw_name
        if account.pw_uid >= 1000:
            reason = "security.invalid_shell"
            allowed_shells = {line.strip() for line in shells.read_text().splitlines()
                              if line.strip() and not line.lstrip().startswith("#")}
            if (account.pw_shell in allowed_shells and Path(account.pw_shell).is_absolute()
                    and Path(account.pw_shell).name not in {"nologin", "false"}):
                reason = ""
    except (KeyError, OSError, UnicodeError):
        pass
    return {"user": user, "sessions": sessions, "canEnable": not reason, "reason": reason,
            "enabled": enabled}


class Interrupted(subprocess.SubprocessError):
    """The program started but waiting for it failed: what it did is unknown."""


def run_client(args, *, stdin, stdout, stderr, timeout):
    """Like `subprocess.run`, but any error before the start means that the program never ran.

    Once the process exists, every failure of the wait is `Interrupted` (or a timeout):
    that is the only way for the caller to know that the change may have been made.
    """
    with subprocess.Popen(args, stdin=stdin, stdout=stdout, stderr=stderr) as process:  # noqa: S603 - fixed argv
        try:
            process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            raise
        except Exception as error:  # reraises - any failure of the wait means the change may have been made: report Interrupted.
            process.kill()
            raise Interrupted(type(error).__name__ + ": " + str(error)) from error
        except BaseException:  # reraises - stop the client and let the interruption go on.
            process.kill()
            raise
    return subprocess.CompletedProcess(args, process.returncode)


def prepare(action, user, session, state):
    """The argv of the change, or an error key; nothing has been started yet."""
    if action not in {"enable", "disable"} or privileged_unit is None:
        return "security.failed"
    # Disabling only reduces risk, so it never depends on reading the current state.
    if action == "enable":
        state = probe() if state is None else state
        if not state.get("canEnable", False):
            return state.get("reason") or "security.invalid_account"
        if (user != state["user"] or not TOKEN.fullmatch(user)
                or session not in state["sessions"] or not TOKEN.fullmatch(session)
                or ".." in session):
            return "security.invalid"
    # The privileged program revalidates ownership, identity and session files.
    return ["/usr/bin/systemd-run", "--user", "--wait", "--pipe", "--quiet",
            "--collect", "--expand-environment=no", "--service-type=exec",
            *privileged_unit.unit_flags(CHANGE_TIMEOUT_SECONDS), "--",
            "/usr/bin/pkexec", "/usr/bin/python3", "-I", "-c", ROOT_HELPER,
            action, user if action == "enable" else "", session if action == "enable" else ""]


def change(action, user, session, *, runner=None, state=None):
    runner = runner or run_client
    try:
        args = prepare(action, user, session, state)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, UnicodeError):
        # Failed before anything ran: the change was not made, so it is not "uncertain".
        traceback.print_exc()  # The cause stays visible in the diagnostics.
        return "security.failed"
    if isinstance(args, str):
        return args
    try:
        # Only the status is used: no output is kept, so none can grow or fail to decode.
        result = runner(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, timeout=CHANGE_TIMEOUT_SECONDS)
        # A negative status is a signal that ended the client: what it did is unknown.
        if result.returncode >= 0:
            return "" if result.returncode == 0 else "security.failed"
    except (subprocess.TimeoutExpired, Interrupted):
        pass
    except (OSError, subprocess.SubprocessError):
        return "security.failed"
    except Exception:  # noqa: BLE001 - the runner reports a started client as Interrupted: this never started.
        traceback.print_exc()
        return "security.failed"
    # Only the client is dead: stop the unit too. The page reads the state again.
    # The answer stays "uncertain" whatever happens here; the journal keeps which unit was left and why.
    try:
        stop = privileged_unit.stop_argv(args)
        try:
            stopped = runner(stop, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             timeout=privileged_unit.STOP_CLIENT_SECONDS)
        except (OSError, subprocess.SubprocessError) as error:
            privileged_unit.report_stop_failure(stop[-1], type(error).__name__)
        else:
            if stopped.returncode not in privileged_unit.STOP_DONE:
                privileged_unit.report_stop_failure(stop[-1], "exit status " + str(stopped.returncode))
    except Exception:  # noqa: BLE001 - the unit was already launched: never report a plain failure.
        traceback.print_exc()
    return "security.uncertain"


def main(argv):
    if os.geteuid() == 0:
        print(json.dumps({"error": "security.invalid_account"}))
        return 1
    try:
        if argv == ["probe"]:
            print(json.dumps(probe()))
            return 0
        error = change(*argv) if len(argv) == 3 else "security.invalid"
    except Exception:  # noqa: BLE001 - CLI boundary: the interface always expects JSON.
        traceback.print_exc()
        error = "security.failed"
    print(json.dumps({"error": error}))
    return bool(error)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
