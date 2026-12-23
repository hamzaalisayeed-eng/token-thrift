#!/usr/bin/env python3
"""PostToolUse hook: shorten the output of allowlisted commands before Claude reads it.

Why PostToolUse: the command has already run exactly as typed and approved. This hook cannot
change a command, approve one, or influence a permission decision. Claude Code does not let a
hook replace the output of a failed command, so failures always arrive in full.

Any problem inside the hook means "no change": it prints nothing and exits 0.
"""
import json
import os
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Commands whose output is a report, not data. Matched on the start of the normalised command.
ALLOW = (
    r"pytest|py\.test|tox|nox|python[\d.]* -m (?:pytest|unittest|pip)"
    r"|jest|vitest|mocha|node (?:\S+ )*--test"
    r"|(?:npm|pnpm|yarn|bun) (?:t|test|ci|i|install|add|run (?:test|build)\S*|build)"
    r"|go (?:test|build|vet|mod download)|gotestsum|cargo (?:test|build|check|clippy|nextest)"
    r"|pip3? install|uv (?:sync|pip install)|poetry install"
    r"|git (?:clone|fetch|pull|push|gc)"
    r"|make|ninja|cmake --build|mvn|mvnw|gradle|gradlew|dotnet (?:build|test|restore)|msbuild|docker (?:build|pull)"
)
MIN_CHARS = 2000


def config_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "hook-config.json")


def simple_command(command):
    """argv of a single plain command, or None. Pipes, redirects and substitutions mean the
    author already shaped the output, or that it goes somewhere we cannot see."""
    text = command.strip()
    text = re.sub(r"\s+2>&1\s*$", "", text)
    text = re.sub(r"^cd\s+(?:\"[^\"$`]*\"|'[^']*'|[^\s;&|<>\"'$`]+)\s*&&\s*", "", text)
    if re.search(r"[|;&<>`\n]|\$\(", text):
        return None
    try:
        argv = shlex.split(text)
    except ValueError:
        return None
    while argv and re.match(r"^[A-Za-z_]\w*=", argv[0]):
        if argv[0].startswith("TOKEN_THRIFT=0"):
            return None
        argv.pop(0)
    return argv or None


def main():
    if os.environ.get("TOKEN_THRIFT", "").lower() in ("0", "off", "false"):
        return
    extra = []
    try:
        with open(config_path(), encoding="utf-8") as fh:
            conf = json.load(fh)
        if conf.get("disabled"):
            return
        extra = [re.escape(x) for x in conf.get("extra", []) if isinstance(x, str) and x.strip()]
    except (OSError, ValueError, AttributeError):
        pass
    event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
    response = event.get("tool_response")
    if event.get("hook_event_name") != "PostToolUse" or event.get("tool_name") not in ("Bash", "PowerShell"):
        return
    if not isinstance(response, dict) or not isinstance(response.get("stdout"), str):
        return
    # Images, background tasks, timeouts and outputs Claude Code already moved to a file.
    if any(response.get(k) for k in ("isImage", "interrupted", "backgroundTaskId", "persistedOutputPath", "timedOutAfterMs")):
        return
    # e.g. "Some tests failed": Claude Code found a non-zero exit it treats as non-fatal.
    if response.get("returnCodeInterpretation"):
        return
    stdout, stderr = response["stdout"], response.get("stderr") or ""
    if len(stdout) + len(stderr) < MIN_CHARS:
        return
    argv = simple_command(str((event.get("tool_input") or {}).get("command", "")))
    if not argv:
        return
    import slim
    import slimlib
    key = slimlib.program_key(argv)
    if not re.match(r"(?:%s)(?=\s|$)" % "|".join([ALLOW] + extra), key):
        return

    new_out, info_out = slimlib.slim_text(stdout, key, budget=slim.BUDGET_OK)
    new_err, info_err = slimlib.slim_text(stderr, key, budget=slim.BUDGET_OK) if stderr else (stderr, {})
    before = len(stdout) + len(stderr)
    if len(new_out) + len(new_err) + 200 > before * 0.9:
        return
    raw, path = slim.new_raw_file()
    with raw:
        raw.write(stdout.encode("utf-8", "replace"))
        if stderr:
            raw.write(b"\n--- stderr ---\n" + stderr.encode("utf-8", "replace"))
    note = "%s%d -> %d chars by token-thrift hook; complete output: %s]" % (
        slimlib.MARK, before, len(new_out) + len(new_err), path)
    updated = dict(response)
    updated["stdout"] = new_out.rstrip("\n") + "\n" + note
    updated["stderr"] = new_err
    sys.stdout.write(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PostToolUse", "updatedToolOutput": updated}}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
