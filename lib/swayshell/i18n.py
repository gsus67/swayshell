"""Load the catalogs shared with QML and format named placeholders."""

import argparse
import json
import os
import re
import sys
import termios
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from functools import cache
from pathlib import Path

CATALOG_DIR = Path(__file__).resolve().parents[2] / "i18n"
DEFAULT_LANGUAGE = "es"
LANGUAGES = ("es", "en")
_language = ContextVar("swayshell_language", default=DEFAULT_LANGUAGE)
_placeholder = re.compile(r"\{([a-zA-Z_][a-zA-Z_0-9]*)\}")


def normalize_language(lang):
    return lang if isinstance(lang, str) and lang in LANGUAGES else DEFAULT_LANGUAGE


def system_language():
    """The language scripts/install.sh picks: first of LC_ALL, LC_MESSAGES, LANG with a value; en only for en, en_*, en-*, en.*, en@*."""
    value = next((os.environ[name] for name in ("LC_ALL", "LC_MESSAGES", "LANG") if os.environ.get(name)), "")
    return "en" if re.fullmatch(r"en(?:[_.@-].*)?", value, re.DOTALL) else DEFAULT_LANGUAGE


def language_or_system(lang):
    """`lang` if it is es or en; anything else (absent, invalid) is the system's language."""
    return lang if isinstance(lang, str) and lang in LANGUAGES else system_language()


@cache
def catalog(lang):
    try:
        data = json.loads((CATALOG_DIR / f"{normalize_language(lang)}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return {key: value for key, value in data.items() if isinstance(value, str)} if isinstance(data, dict) else {}


@contextmanager
def using_language(lang):
    token = _language.set(normalize_language(lang))
    try:
        yield
    finally:
        _language.reset(token)


def current_language():
    return _language.get()


def t(key, /, *, default=None, **args):
    message = catalog(_language.get()).get(key)
    if message is None:
        message = catalog(DEFAULT_LANGUAGE).get(key, key if default is None else default)
    return _placeholder.sub(lambda match: str(args[match[1]]) if match[1] in args else match[0], message)


def discard_typed_input():
    """Drops what was typed before a question is on screen, so that it cannot answer it."""
    # Flushing only fails when there is no terminal to hold typed input.
    with suppress(OSError, ValueError, termios.error):
        sys.stdout.flush()
        termios.tcflush(sys.stdin, termios.TCIFLUSH)


def window_prompt(key, **args):
    """The question as a window asks it: without the hint about which keys answer it."""
    return re.sub(r"\s*\[[sSyY]/[nN]\]\s*$", "", t(key, **args))


def confirm(key, *, review="", **args):
    """Ask yes or no; `review` is what was printed to decide, shown inside the question of a window."""
    # Imported here: task_progress imports config, which imports this module.
    from swayshell import task_progress

    if task_progress.active() is not None:
        # With the question, not from the log: that one reaches the window a moment later.
        return task_progress.ask("yesno", window_prompt(key, **args), text=review) is True
    if sys.stdin is None or not sys.stdin.isatty():
        return False
    # Enter accepts, so one typed during a download must not answer yes.
    discard_typed_input()
    try:
        answer = input(t(key, **args) + " ").strip().casefold()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in {"", "s", "si", "sí", "y", "yes"}


@contextmanager
def argparse_messages():
    # argparse uses gettext message IDs for its own help and diagnostics.
    original, plural = argparse._, argparse.ngettext

    def translate(message):
        return t("argparse." + message, default=message)

    argparse._ = translate
    argparse.ngettext = lambda one, many, count: translate(one if count == 1 else many)
    try:
        yield
    finally:
        argparse._, argparse.ngettext = original, plural
