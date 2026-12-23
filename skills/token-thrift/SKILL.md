---
name: token-thrift
description: Measures where Claude Code tokens actually went and slims down a process so it uses fewer without losing quality. Use when the user hits or nears a usage limit, asks why a session or workflow is expensive, wants to cut tokens, cost or context for a recurring job (review loop, build loop, research or subagent pipeline), asks about cache misses, or wants noisy command output (tests, installs, builds) shortened. Not for writing shorter prose, and not for summarising documents.
---

# Token thrift

Goal: the same result for fewer tokens. A cheaper run that needs a second attempt was not cheaper, so measure first, change what the measurement points at, and check the result as well as the cost.

`SKILL` below is this skill's folder. Scripts need Python 3.9+ and nothing else. Use `python3` where `python` is missing.

The first run prints a few tips to stderr. Relay them once, in your own words. `tokens.py tips` repeats them.

## 1. Measure

```
python SKILL/scripts/tokens.py report --days 7        # add --project NAME, --session ID, --json, --names
python SKILL/scripts/tokens.py sessions               # find session ids
```

It reads the transcripts on this machine and prints counts only, unless `--names` is given to show the paths of files read repeatedly. Usage totals are recorded values. Anything marked `~` is estimated from text length: use it for ranking and never quote it as billing.

How to read it:

- Every request sends the whole context again, so what a result costs is its size times the requests that follow it. That is the `~carried` column. A 10k-token file read early usually costs more than a 20k one read at the end.
- Carried tokens are mostly cache reads, billed at 2.5% to 10% of the input price depending on the model. A large token count with a small cost share is not the first thing to fix.
- "Cache rebuilds" is context paid for a second time. The cause is inferred from timing and model changes.
- Subagent cost is mostly start-up context plus finding out again what the parent already knew.

## 2. Slim the process

Pick the top one or two items by cost and leave the rest alone. Common fixes, best return first:

| Finding | Leaner version |
| :- | :- |
| Noisy tests, builds, installs | The tool's own quiet flag (`pytest -q`, `npm ci --silent`), else `slim.py` |
| Whole-file reads | Search, then read the range. Read whole when you will edit most of it |
| Same file read again unchanged | Work from the copy in context |
| Many small calls | Batch independent calls into one turn: fewer requests, less re-reading |
| Subagents re-deriving context | Pass paths, facts and a length cap for the answer, or do the work inline |
| Cache rebuilds | See `references/caching.md` |
| Long session, new topic | `/clear`. For the same topic, `/compact <focus>` at a natural break while the cache is warm |
| Large CLAUDE.md or always-on rules | Move occasional instructions into a skill |

For a recurring job, follow `references/process-slimming.md`: profile, rewrite, then compare tokens and quality on the same task.

## 3. Slim command output

```
python SKILL/scripts/slim.py -- pytest -v             # runs it, same exit code
pytest -v 2>&1 | python SKILL/scripts/slim.py -       # filters stdin, runs nothing
```

It removes lines it can positively identify as noise (passing tests, progress, dependency steps), folds repeats, leaves a marker at each cut, and prints the path of the complete output. JSON, diffs, file contents, path lists and search results pass through unchanged, with a note on stderr when large. It recognises test reports by content, so `make test` works too. If a marker covers something you need, search the saved file; do not run the command again.

Two limits matter:

- With unfamiliar tools, output over the size budget (24,000 characters, or 9,000 after a failure) has its middle trimmed. Lines that look like problems, or unlike their neighbours, stay. That is a strong heuristic, not a proof. When a failure is unexplained, or the marker says `no recognised error line`, read the saved file, or use `--budget 0`.
- `slim.py -- X` runs X, so permission rules see `python`, not X. Never use it to run something the user's rules would block or ask about, and never suggest allowlisting `slim.py`. The pipe form keeps X visible to the rules; add `set -o pipefail` to keep its exit code.

## Optional hook

`scripts/hookctl.py install` makes slimming automatic for an allowlist of test, build and install commands. It edits the user's settings, so run it only when they ask for that, and show them `--dry-run` first. It rewrites results after a command succeeds. It cannot change or approve commands, and it never touches the output of a failed command. `hookctl.py disable` pauses it and `hookctl.py uninstall` removes it. Details, other hooks and troubleshooting: `references/hook.md`.

## When cheaper is worse

Say so plainly when the user asks for one of these:

- Skipping or narrowing verification. Run the focused test while iterating, and the full suite once before finishing.
- Lower effort or a smaller model on hard work. One failed attempt costs more than the thinking it saved. Good for mechanical steps.
- Clipped, cryptic replies. Output is often a small share of cost, and one clarifying turn resends the whole context.
- Compressing what you are about to edit, or a diff you will apply. Approximations end up in files.

Report savings as measured before and after, with the method. A percentage of characters removed from one command is not a percentage off the bill.
