"""The accounts of a made-up machine, for the tests that judge a rule over a home folder.

`selinux._ACCOUNTS` reads the real accounts of the machine when a rule is judged: the tests put this
in its place so that they never depend on (or read) the machine that runs them.
"""

from unittest.mock import patch

from swayshell import selinux as se


def _components(home):
    return tuple(home.strip("/").split("/"))


class FakeAccounts:
    """`listed` homes, the home of each name in `names` and of each folder in `owners`.

    Every question is recorded in `asked`, to see what was asked and when. With nothing given it has
    no accounts.
    """

    def __init__(self, listed=(), names=None, owners=None):
        self.listed = [_components(home) for home in listed]
        self.names = {name: _components(home) for name, home in (names or {}).items()}
        self.owners = {path: _components(home) for path, home in (owners or {}).items()}
        self.asked = []

    def homes(self):
        self.asked.append("homes")
        return list(self.listed)

    def named(self, name):
        self.asked.append(("named", name))
        return self.names.get(name)

    def owner(self, path):
        self.asked.append(("owner", path))
        return self.owners.get(path)


def use(accounts=None):
    """Start putting `accounts` (none by default) in place of the real ones; returns the patcher."""
    patcher = patch.object(se, "_ACCOUNTS", accounts or FakeAccounts())
    patcher.start()
    return patcher
