"""Load the catalogs shared with QML and format named placeholders."""

import argparse
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from functools import cache
import json
from pathlib import Path
import re
import sys
import termios


CATALOG_DIR = Path(__file__).resolve().parents[2] / "i18n"
DEFAULT_LANGUAGE = "es"
LANGUAGES = ("es", "en")
_language = ContextVar("swayshell_language", default=DEFAULT_LANGUAGE)
_placeholder = re.compile(r"\{([a-zA-Z_][a-zA-Z_0-9]*)\}")


def normalize_language(lang):
    return lang if isinstance(lang, str) and lang in LANGUAGES else DEFAULT_LANGUAGE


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


def confirm(key, **args):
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
