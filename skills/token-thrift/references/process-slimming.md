# Slimming a recurring process

For a job that runs again and again: a review loop, a build-and-fix loop, a research pipeline, a scheduled task.

## Profile

1. Find one or more past runs: `tokens.py sessions`, then `tokens.py report --session ID`.
2. Write the job as a list of stages, with what each one needs and what it hands on. Waste usually sits at the hand-offs.
3. For each stage ask: what enters the context, how many later requests carry it, and does anything downstream use it?

`tokens.py file TEXT` counts the reads of files whose path contains TEXT. The report shows only a hash for each file, because paths can be private. Add `--names` to see the paths of files read repeatedly.

## Find the waste

- **Re-reading.** The same file read by the main thread and again by each subagent. Put the needed excerpt or line range in the brief.
- **Full reads for one fact.** Search first. Do not go too far: five partial reads of a file you must understand cost more than one full read.
- **Chatty tools.** Verbose flags, install logs, recursive listings, whole CI logs, screenshots where text would do.
- **Turn count.** Each request re-reads the context. Ten calls in one turn cost far less than ten turns.
- **Polling.** Each check on a background job is a full request. Wait for the completion notice.
- **Model work that code could do.** Counting, sorting, filtering, format checks. Write a script that prints the answer.
- **Subagents.** Worth it when a lot of reading condenses to a short answer, when work is independent, or when a fresh view is the point. Otherwise each one pays start-up context to learn what the parent knew.
- **Late verification.** A wrong direction found at the end is the most expensive waste of all. Move the cheapest check earlier.
- **Cache rebuilds.** See `caching.md`.

## Rewrite

Change the one or two largest items. Keep each stage's purpose and every check. Write the result where it will be used (skill, command, CLAUDE.md, script) and prefer removing instructions to adding "be brief" rules, which cost tokens on every request themselves.

## Compare

Use the same task, starting state, model and effort for both versions, in fresh sessions.

1. Decide before running what "as good" means: tests pass, the same known defects found, the same questions answered.
2. Run each version at least three times if the job is cheap enough. Identical runs commonly differ by tens of percent, so one pair proves little.
3. `tokens.py compare BEFORE AFTER` for each pair.
4. Judge quality without looking at the cost, ideally against a checklist or planted defects.

Then report: requests, cost units, quality result, number of runs. Count follow-up turns and reruns the leaner version caused. If quality fell, restore the stage responsible and say so. If the change is within the noise, say that too.

## Example: a review loop

Before: three subagents each read the full diff and every touched file, then the main thread reads the files again to check the findings. The full verbose test run repeats after every fix.

After: the main thread gets the diff once and gives each reviewer its hunks with paths and a cap on the answer. Findings come back as `path:line`, and only those ranges are opened. Focused tests run after each fix and the full suite once at the end.

Not cut: the number of review angles and the final full test run. Those are what the loop is for.
