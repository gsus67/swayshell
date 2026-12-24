"""Keeps the firewall tests off this computer's ufw configuration."""

import unittest
from pathlib import Path
from unittest.mock import patch


def forbid_host_ufw_reads(fw):
    """Call from setUpModule: a test that reads the host's ufw files fails."""
    real_read = fw._read_text_file

    def read(path, *args, **kwargs):
        if Path(path) in (fw.UFW_CONF_PATH, fw.UFW_DEFAULT_PATH):
            raise AssertionError("Test read a host file: " + str(path))
        return real_read(path, *args, **kwargs)

    guard = patch.object(fw, "_read_text_file", read)
    guard.start()
    unittest.addModuleCleanup(guard.stop)
