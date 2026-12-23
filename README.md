# token-thrift

A Claude Code skill that finds where your tokens went, then cuts the waste without hiding failures.

- **Measure.** `tokens.py` reads the transcripts already on your machine: cost share of cache reads, cache writes and output, tokens per tool, largest results, repeated reads, cache rebuilds, subagent share. It prints counts only and sends nothing. `report --names` adds the paths of files read repeatedly, if you ask for them.
- **Slim output.** `slim.py -- pytest -v` runs a command and shows a shorter version. Same exit code, problems kept, a marker at every cut, and the complete output saved to a file.
- **Slim a process.** A workflow for recurring jobs: profile, fix the largest item, then compare tokens and result quality.
- **Optional hook.** Applies the slimming automatically to test, build and install commands. Off until you install it.

Python 3.9+, standard library only. No account, key, service or telemetry.

## Install

```
npx skills add hamzaalisayeed-eng/token-thrift
```

or as a plugin, inside Claude Code:

```
/plugin marketplace add hamzaalisayeed-eng/token-thrift
/plugin install token-thrift@token-thrift
```

or copy `skills/token-thrift` into `~/.claude/skills/`.

## Quick start

Ask Claude: "Where did my tokens go this week?" or "Make our review loop cheaper without missing bugs."

Or run the scripts yourself from `skills/token-thrift/scripts` (`python3` on macOS and Linux):

```
python tokens.py report --days 7
python tokens.py sessions
python tokens.py compare <session-before> <session-after>
python slim.py -- pytest -v
python slim.py doctor
python hookctl.py install --dry-run
```

## Best practices

**Use it when** you keep hitting usage limits, a recurring job (review loop, build loop, research pipeline) feels expensive, or test and build logs fill your sessions. **Skip it for** short one-off tasks. Measuring and tuning costs tokens too.

Prompts that work well:

- "Use token-thrift to show where my tokens went in the last 7 days, and tell me the one thing worth fixing."
- "Profile session `<id>` and suggest a leaner version of that workflow. Keep every check."
- "Compare these two sessions, on tokens and on whether the results were equally good."
- "Run the test suite through slim.py and explain any failure."

**A routine that gives good results**

1. Measure first with `tokens.py report --days 7`. Guesses about where tokens go are often wrong.
2. Look at the largest `~carried` item. That is a result's size times the requests that carried it along, so an early, medium-sized result can matter more than a huge late one. Check the cost shares at the top as well: a big token count at the cheap cache-read rate may not matter.
3. Change one thing. With two changes at once you cannot tell which one helped, or which one hurt.
4. Run the same task again and use `tokens.py compare`. Check the result as carefully as the count. If quality dropped, undo the change.

**When to turn on the hook.** Try `slim.py` by hand for a few days first. If the report shows test, build or install output near the top and you were happy with what `slim.py` kept, turn it on. Leave it off if you use rtk, context-mode or another tool that rewrites output.

| | Windows | macOS and Linux |
| :- | :- | :- |
| Preview | `python hookctl.py install --dry-run` | `python3 hookctl.py install --dry-run` |
| Turn on | `python hookctl.py install` | `python3 hookctl.py install` |
| Pause | `python hookctl.py disable` | `python3 hookctl.py disable` |

**When a failure is unexplained,** open the saved log. Its path is in the last line of slimmed output, and it is always complete. That is faster than running the command again.

**Clean up** with `slim.py clean` after working with output that contained secrets. Old logs are otherwise removed on a schedule (see [Limitations](#limitations)).

**What not to cut**

- The final full test run, and the review steps that find real bugs.
- Reasoning effort, or a stronger model, on hard problems. A failed attempt costs more than it saved.
- Text you are about to edit, and diffs you will apply.
- Clear answers. A cryptic reply that needs a follow-up question resends the whole conversation.

**Common mistakes:** quoting characters removed from one command as money saved, judging a change from a single run, allowlisting `slim.py` in permissions (it can run anything), and slimming a command that has a quiet flag of its own.

The skill prints a short version of this once, on first use. `tokens.py tips` shows it again.

## Measured reductions

One run of each command with and without `slim.py`, Windows 11, Python 3.14, 2026-12-23. Characters of output, including the marker line:

| Command | Raw | Slimmed |
| :- | -: | -: |
| `pytest -v`, 300 tests pass | 24,720 | 585 |
| `pytest -v`, 2 of 300 fail | 25,862 | 1,949 |
| `node --test`, 1 of 200 fails | 5,611 | 1,187 |
| `pip install --dry-run jupyter` | 16,110 | 1,898 |
| `git clone --progress --depth 1` of a mid-size repository | 14,055 | 312 |
| `pytest -q`, 300 tests pass | 426 | 187 |
| `node --test --test-reporter=tap` | 18,013 | 18,013 (format not covered, passed through) |
| `git log --stat -n 5` | 14,963 | 14,963 (data, left alone) |

These are the noisy cases, chosen to show the filter working. **They are not a percentage off your bill.** Command output is one part of the context, and in Claude Code most of a session's tokens are cheap cache reads. Note the `pytest -q` row too: the tool's own quiet flag usually beats any filter, and the skill says so. We have not measured the effect on whole-task cost.

## Compared with other tools

Star counts as of December 2026. The issues linked are what users reported to those projects; some may be fixed by the time you read this.

| | What it does well | What this does differently |
| :- | :- | :- |
| [rtk](https://github.com/rtk-ai/rtk) (91k) | Fast Rust proxy, very many commands and agents | rtk rewrites the command before it runs. Users report hidden failures ([#5570](https://github.com/rtk-ai/rtk/issues/5570), [#5119](https://github.com/rtk-ai/rtk/issues/5119)), condensed file contents written back to disk ([#5481](https://github.com/rtk-ai/rtk/issues/5481)) and overstated savings ([#2805](https://github.com/rtk-ai/rtk/issues/2805)). Here the hook acts after the command, data commands are never touched, every cut is marked, and no lifetime "saved" counter exists |
| [caveman](https://github.com/JuliusBrussee/caveman) (128k) | Terse replies, popular and simple | An independent test found no measurable cost effect ([#1519](https://github.com/JuliusBrussee/caveman/issues/1519)), since output is only part of cost. This skill does not change how Claude writes |
| [context-mode](https://github.com/mksglu/context-mode) (44k) | Keeps large tool output in a searchable store | Needs an MCP server and a database. This is plain files and does much less: no index, no session memory |
| [skills_ai-agent-saving-tech](https://github.com/otnc/skills_ai-agent-saving-tech) | Compact, sensible habits and a setup audit | Advice based on settings. This starts from what your transcripts recorded |

Choose rtk if you want broad command coverage across many agents, and context-mode if you want searchable output storage. Do not run either together with this hook.

## Limitations

- Lines are removed only when they match a known noise format. The exception is output over the size budget (24,000 characters, 9,000 after a failure), where the middle is trimmed. Lines that look like problems, and lines unlike their neighbours, are kept. In a test with 30 problem messages written after the word list was fixed, the word list alone recognised 6, and the unlike-neighbours rule kept all of them in 300 generated logs. That is good evidence, not a guarantee. `--budget 0` turns trimming off.
- Token figures marked `~` are text length divided by four. Real tokenizers differ, sometimes a lot, for code and non-English text.
- Cost shares use list prices from 2026-12-23. They are not a bill or a plan-limit formula. Models behind a gateway are listed separately, because their prices are unknown.
- Claude Code's transcript format is internal and can change. Claude Code deletes old transcripts, so long histories may be missing.
- The hook works on successful commands only. Claude Code does not let hooks replace failed output.
- A failed command with no recognised error line is marked `no recognised error line`. Only proven pass and progress lines are removed from it, plus trimming if it is over budget. Open the saved file if the cause is unclear.
- `slim.py` merges stdout and stderr and shows output when the command ends. After 30 seconds it prints the path of the live log. It is not for interactive programs.
- Allowlisting `slim.py` in your permissions would allow any command through it. Do not.
- Raw outputs may contain whatever your commands print, secrets included. They stay in your temp folder, are pruned after 7 days or 200 MB, and `slim.py clean` deletes them. `TOKEN_THRIFT_RAW_DIR` moves them.
- The tests are set up to run on Windows, macOS and Linux with Python 3.9 and 3.14 (`.github/workflows/tests.yml`). So far they have passed on Windows only; macOS and Linux runs are pending. The hook has been tried in a live Claude Code session on Windows only.
- The path of the saved log is printed. It contains no user name on macOS and Linux with the default temp folder. On Windows the temp folder itself is inside your user profile, so set `TOKEN_THRIFT_RAW_DIR` if you paste output in public.

## Troubleshooting

| Symptom | Fix |
| :- | :- |
| `no transcripts at ...` | Set `CLAUDE_CONFIG_DIR`, or pass `--root` |
| `python` not found, or it opens the Microsoft Store | Use `python3` or `py`, or install Python from python.org |
| Output was not shortened | Unknown format, data (JSON, diffs, path lists, search results), or under 10% saving. Above 10,000 bytes `slim.py` gives the reason on stderr |
| `is a batch file and an argument has characters cmd.exe would interpret` | Use `command 2>&1 \| python slim.py -` |
| Hook problems | `python hookctl.py status`, then `references/hook.md` |

Turn slimming off anywhere with `TOKEN_THRIFT=0`.

## Uninstall

If you installed the hook, remove it first: `python hookctl.py uninstall`. Then `npx skills remove token-thrift`, `/plugin uninstall token-thrift@token-thrift`, or delete the folder. `python slim.py clean` deletes saved outputs. The first-use marker is one empty file in a `token-thrift` folder in your user cache (`%LOCALAPPDATA%`, `~/Library/Caches` or `~/.cache`).

## Tests

```
python tests/run.py          # up to 3 worker processes
```

`python -m unittest discover -s tests` runs the same tests one after another. They include 3,000 seeded random outputs with planted failure lines. `FUZZ_RUNS=20000` runs more.

## Credits

Ideas and hard lessons from rtk, caveman, context-mode and skills_ai-agent-saving-tech, and above all from the people who wrote careful issues for them. All code and text here is original. MIT licence.
