"""Keep writable Linux files independent of the location of the application."""
import os
import sys


def _directory(variable, default):
    if sys.platform != "linux":
        return os.path.dirname(os.path.abspath(__file__))
    base = os.environ.get(variable, "")
    if not os.path.isabs(base):
        base = os.path.expanduser(default)
    return os.path.join(base, "fe-portrait-maker")


CONFIG_DIR = _directory("XDG_CONFIG_HOME", "~/.config")
DATA_DIR = _directory("XDG_DATA_HOME", "~/.local/share")
ERROR_LOG = os.path.join(_directory("XDG_STATE_HOME", "~/.local/state"), "error.log")
