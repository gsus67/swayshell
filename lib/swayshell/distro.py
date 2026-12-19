"""Distribution detection from os-release, shared by the start menu and the about panel.

Fedora also ships pacman files, so the only thing that names Arch is os-release.
"""

import platform


def os_release():
    try:
        return platform.freedesktop_os_release()
    except (OSError, UnicodeError):
        # Missing or unreadable (permissions, invalid UTF-8): no known distribution.
        return {}


def distribution_of(os_info):
    """"fedora", "arch" or "" for an os-release mapping."""
    os_id = os_info.get("ID", "")
    if os_id == "fedora":
        return "fedora"
    if os_id == "arch" or "arch" in os_info.get("ID_LIKE", "").split():
        return "arch"
    return ""


def distribution():
    return distribution_of(os_release())


def is_arch():
    return distribution() == "arch"
