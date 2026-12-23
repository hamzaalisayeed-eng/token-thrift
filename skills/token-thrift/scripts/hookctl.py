#!/usr/bin/env python3
"""Turn the optional output-slimming hook on or off.

  hookctl.py install [--project DIR | --settings FILE] [--dry-run]
  hookctl.py uninstall [same options]
  hookctl.py disable | enable          pause without touching settings
  hookctl.py status [same options]
  hookctl.py allow "just test"         also slim this command

Default target: the user settings file (CLAUDE_CONFIG_DIR or ~/.claude, settings.json).
--project writes DIR/.claude/settings.local.json. A backup is made before each change.
The hook runs from a copy in token-thrift/ next to the user settings file. Run install again
after updating the skill.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_DIR = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
# The hook runs from its own copy. A plugin update moves the skill folder and deleting the skill
# removes it, and either would leave settings pointing at a missing script.
HOME = os.path.join(CONFIG_DIR, "token-thrift")
FILES = ("slim_hook.py", "slim.py", "slimlib.py")
HOOK = os.path.join(HOME, "slim_hook.py")
CONFIG = os.path.join(HOME, "hook-config.json")


def target(args):
    if args.settings:
        return os.path.abspath(args.settings)
    if args.project:
        return os.path.join(os.path.abspath(args.project), ".claude", "settings.local.json")
    return os.path.join(CONFIG_DIR, "settings.json")


def outdated():
    def body(path):
        try:
            with open(path, "rb") as fh:
                return fh.read()
        except OSError:
            return None
    return [f for f in FILES if body(os.path.join(HERE, f)) != body(os.path.join(HOME, f))]


def load(path):
    try:
        with open(path, encoding="utf-8-sig") as fh:
            text = fh.read()
    except FileNotFoundError:
        return {}
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError as exc:
        sys.exit("%s is not plain JSON (%s). Nothing was changed; fix it or add the hook by hand." % (path, exc))
    hooks = data.get("hooks", {}) if isinstance(data, dict) else None
    if not isinstance(hooks, dict) or not isinstance(hooks.get("PostToolUse", []), list):
        sys.exit("%s has an unexpected structure. Nothing was changed." % path)
    return data


def save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    backup = None
    if os.path.exists(path):
        backup = "%s.token-thrift-%s.bak" % (path, time.strftime("%Y%m%d-%H%M%S"))
        shutil.copy2(path, backup)
    real = os.path.realpath(path)  # keep a symlinked dotfiles setup intact
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(real), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    if backup:
        shutil.copymode(backup, tmp)
    os.replace(tmp, real)
    return backup


def ours(hook):
    parts = [str(hook.get("command", ""))] + [str(a) for a in hook.get("args") or []] if isinstance(hook, dict) else []
    return any("slim_hook.py" in p for p in parts)


def strip(data):
    groups = (data.get("hooks") or {}).get("PostToolUse")
    if not groups:
        return 0
    removed, left = 0, []
    for group in groups:
        entries = group.get("hooks") if isinstance(group, dict) else None
        if not isinstance(entries, list) or not any(ours(h) for h in entries):
            left.append(group)
            continue
        rest = [h for h in entries if not ours(h)]
        removed += len(entries) - len(rest)
        if rest:
            left.append(dict(group, hooks=rest))
    if removed:
        if left:
            data["hooks"]["PostToolUse"] = left
        else:
            del data["hooks"]["PostToolUse"]
            if not data["hooks"]:
                del data["hooks"]
    return removed


def neighbours(data):
    """Other hooks that may also rewrite Bash results or commands."""
    found = []
    for event in ("PreToolUse", "PostToolUse"):
        for group in (data.get("hooks") or {}).get(event) or []:
            if isinstance(group, dict) and str(group.get("matcher", "")) in ("", "*") or "Bash" in str(group.get("matcher", "")):
                found += [event for h in group.get("hooks") or [] if not ours(h)]
    return found


def config(update=None):
    try:
        with open(CONFIG, encoding="utf-8") as fh:
            conf = json.load(fh)
    except (OSError, ValueError):
        conf = {}
    if update:
        conf.update(update)
        os.makedirs(HOME, exist_ok=True)
        with open(CONFIG, "w", encoding="utf-8") as fh:
            json.dump(conf, fh)
    return conf


def selftest(hook):
    fake = "\n".join(["tests/test_a.py::test_%d PASSED [ 50%%]" % i for i in range(100)] + ["=== 100 passed in 1.0s ==="])
    event = {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": "pytest -v"},
             "tool_response": {"stdout": fake, "stderr": "", "interrupted": False, "isImage": False}}
    env = dict(os.environ, TOKEN_THRIFT_RAW_DIR=tempfile.mkdtemp(prefix="token-thrift-test-"))
    env.pop("TOKEN_THRIFT", None)
    try:
        out = subprocess.run([sys.executable, hook], input=json.dumps(event).encode(), stdout=subprocess.PIPE, timeout=20, env=env).stdout
        return bool(out) and "100 passed" in json.loads(out)["hookSpecificOutput"]["updatedToolOutput"]["stdout"]
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        return False
    finally:
        shutil.rmtree(env["TOKEN_THRIFT_RAW_DIR"], ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["install", "uninstall", "enable", "disable", "status", "allow"])
    ap.add_argument("value", nargs="?")
    ap.add_argument("--project", metavar="DIR")
    ap.add_argument("--settings", metavar="FILE")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if args.action in ("enable", "disable"):
        config({"disabled": args.action == "disable"})
        print("hook %sd (takes effect on the next command)" % args.action)
        return 0
    if args.action == "allow":
        if not args.value:
            ap.error('allow needs a command, for example: allow "just test"')
        extra = config().get("extra", [])
        config({"extra": extra + [args.value] if args.value not in extra else extra})
        print("also slimming: " + args.value)
        return 0
    path = target(args)
    data = load(path)
    if args.action == "status":
        count = strip(json.loads(json.dumps(data)))
        print("settings:  %s\ninstalled: %s\npaused:    %s" % (path, "yes" if count else "no", "yes" if config().get("disabled") else "no"))
        if count:
            print("self-test: " + ("ok" if config().get("disabled") or selftest(HOOK) else "FAILED"))
            if outdated():
                print("note: the installed copy differs from this skill version; run install again")
        if data.get("disableAllHooks"):
            print("note: disableAllHooks is true, so no hook runs")
        return 0
    removed = strip(data)
    if args.action == "uninstall":
        if not removed:
            print("no token-thrift hook in " + path)
    else:
        if not selftest(os.path.join(HERE, "slim_hook.py")):
            sys.exit("the hook failed its self-test; nothing was installed")
        others = neighbours(data)
        if others:
            print("note: other hooks also match Bash (%s). If one of them rewrites output or commands "
                  "(rtk, context-mode), use only one of the two." % ", ".join(sorted(set(others))))
        # Exec form (args) avoids shell quoting, which is what breaks Windows paths.
        data.setdefault("hooks", {}).setdefault("PostToolUse", []).append({
            "matcher": "Bash|PowerShell",
            "hooks": [{"type": "command", "command": sys.executable, "args": [HOOK], "timeout": 20}]})
    if args.dry_run:
        print("would write %s:\n%s" % (path, json.dumps(data.get("hooks", {}), indent=2)))
        return 0
    if args.action == "install" and HERE != HOME:
        os.makedirs(HOME, exist_ok=True)
        for name in FILES:
            shutil.copyfile(os.path.join(HERE, name), os.path.join(HOME, name))
    backup = save(path, data) if removed or args.action == "install" else None
    if args.action == "uninstall":
        if args.project or args.settings:
            print("the hook files stay in %s in case other settings use them" % HOME)
        elif os.path.isdir(HOME):
            shutil.rmtree(HOME, ignore_errors=True)
            print("deleted " + HOME)
        if not removed:
            return 0
    print("%s: %s%s" % ("removed from" if args.action == "uninstall" else "installed in", path,
                        "\nbackup: " + backup if backup else ""))
    if args.action == "install":
        print("Turn it off with: hookctl.py disable   Remove it with: hookctl.py uninstall")
    return 0


if __name__ == "__main__":
    sys.exit(main())
