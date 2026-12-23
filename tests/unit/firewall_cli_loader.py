"""Loads the terminal firewall script as a fresh module for the tests."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_firewall_cli(name="firewall_cli"):
    """A fresh copy of shell/core/firewall_cli.py, loaded from its path.

    Each call executes the script again, so a test that patches the module
    never sees another test's changes.
    """
    spec = importlib.util.spec_from_file_location(name, ROOT / "shell/core/firewall_cli.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    return cli
