# Changelog

## 1.0.0

- `tokens.py`: local transcript analyser (report, sessions, compare, file).
- `slim.py`: output-slimming wrapper and stdin filter that keeps the raw output.
- `slim_hook.py` and `hookctl.py`: optional PostToolUse hook with install, pause and uninstall.
- Test reports are recognised by content, so `make test` or `python run_tests.py` slims like the runner itself.
- A failure with no recognised error line loses only proven pass and progress lines and says so. It used to print everything without a note.
- Path lists and search results are recognised by content and left alone. JSON, NDJSON and diff detection is stricter.
- Large output that passes through unchanged is announced on stderr with the reason.
- `tokens.py report --names`: opt-in paths for repeated reads.
- First-use tips on stderr, shown once. `tokens.py tips` repeats them.
- Saved logs are in a private folder whose name does not include the user name.
- On macOS and Linux, a stopped command gets 3 seconds to clean up, and signals ignored through `nohup` stay ignored.
- `tests/run.py`: runs all tests on up to 3 workers.
- Process-slimming workflow and prompt caching reference.
