# The optional hook

`python SKILL/scripts/hookctl.py <command>`

| Command | Effect |
| :- | :- |
| `install --dry-run` | Show the settings change, write nothing |
| `install` | User settings. `--project DIR` uses that project's `settings.local.json` |
| `status` | Installed? Paused? Runs a self-test |
| `disable` / `enable` | Pause or resume at once, settings untouched |
| `allow "just test"` | Also slim this command |
| `uninstall` | Remove the hook (use the same `--project` as for install) |

`TOKEN_THRIFT=0` in the environment also turns slimming off, for the hook and for `slim.py`. As a prefix on one command (`TOKEN_THRIFT=0 pytest -v`) it makes the hook skip that command.

## Why it runs after the command

A PreToolUse hook could rewrite `pytest` into `slim pytest`. Claude Code evaluates permission rules against the rewritten input, so `Bash(pytest *)` rules would stop matching, and adding `permissionDecision: "allow"` to get past that would remove a safety check. In auto mode a changed command can also be denied.

This hook is PostToolUse. The command has run exactly as approved. The hook returns only `updatedToolOutput` and no permission field.

## What it touches

Results from the Bash and PowerShell tools, when all of these hold: the command succeeded; it is one plain command (a leading `cd dir &&` or `VAR=x` and a trailing `2>&1` are fine); it is on the allowlist of test, build, install and git transfer commands; the output is 2,000 characters or more; and slimming saves at least 10%.

It skips failed commands (Claude Code does not let a hook replace those), pipes and redirects, background tasks, images, and output so large that Claude Code already moved it to a file.

The hook adds one Python start to each Bash and PowerShell call (about 0.1 s on the Windows laptop it was built on).

## Troubleshooting

- **Nothing happens.** Run `status`. Check `/hooks` in Claude Code, and that `disableAllHooks` is not set. The command may not be on the allowlist, or may be below the size limit.
- **It worked, then stopped, or an error names a missing Python.** Settings store the full path of the Python that ran `install`. After upgrading or removing it, run `install` again.
- **After updating the skill**, run `install` again. The hook uses its own copy in `token-thrift/` beside the user settings file.
- **Another output tool is installed** (rtk, context-mode, a proxy). Two tools rewriting one result make it hard to know what was cut. Keep one.
- **Settings file has comments.** The installer refuses to edit it rather than lose them. Add the entry that `--dry-run` prints on a clean file by hand.
- **Something important was cut.** The complete output is at the path in the last line. Please report the line so that it can become a test.
