#!/usr/bin/env python3
"""The few habits that matter most. Printed to stderr once per user, or on request.

  tips.py          show the tips now
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def state_dir():
    """A per-user cache folder. Not the temp folder, which is emptied and would bring the tips back."""
    override = os.environ.get("TOKEN_THRIFT_STATE_DIR")
    if override:
        return override
    home = os.path.expanduser("~")
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
    elif sys.platform == "darwin":
        base = os.path.join(home, "Library", "Caches")
    else:
        base = os.environ.get("XDG_CACHE_HOME") or os.path.join(home, ".cache")
    return os.path.join(base, "token-thrift")


def text():
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    lines = ["token-thrift tips (shown once; `tokens.py tips` repeats them):",
             "- Fix the largest ~carried item first, one change at a time. Compare quality as well as tokens.",
             "- Try a tool's own quiet flag before slim.py. Unexplained failure? Read the saved log."]
    if shutil.which("rtk"):
        lines.append("- rtk is installed: do not also install this skill's hook.")
    elif not os.path.exists(os.path.join(config, "token-thrift", "slim_hook.py")):
        lines.append("- Often run noisy tests or builds? Preview the automatic hook: hookctl.py install --dry-run")
    return "\n".join(lines) + "\n"


def once():
    """Show the tips the first time only. Any problem means saying nothing."""
    try:
        if os.environ.get("CI") or os.environ.get("TOKEN_THRIFT_NO_TIPS"):
            return
        folder = state_dir()
        os.makedirs(folder, exist_ok=True)
        # Exclusive creation: of several first runs at once, one shows the tips.
        os.close(os.open(os.path.join(folder, "tips-shown"), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        sys.stderr.write(text())
        sys.stderr.flush()
    except Exception:
        pass


if __name__ == "__main__":
    sys.stdout.write(text())
