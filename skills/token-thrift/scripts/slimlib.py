"""Output slimming rules. Pure functions, no I/O.

Design contract (enforced by tests/):
  1. A line is only removed when it matches a rule that names it as noise.
     Unknown lines are kept, so an unfamiliar tool degrades to "not slimmed".
  2. A line that looks like a problem is never removed, whatever the budget.
     Identical consecutive copies may be folded into one copy plus a count.
  3. Structured output (JSON, diffs, file contents, path lists) is not touched.
  4. Every removal leaves a marker in place, so nothing disappears silently.
"""
import json
import re
from collections import Counter
from functools import lru_cache

MARK = "[slim: "

ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")

# Deliberately broad. A false positive costs a few tokens; a false negative hides a failure.
# Plain substrings come first because they are far cheaper than one large alternation.
WORDS = tuple("""error|errno|npm err|fail|fatal|warn|exception|traceback|panic|critical|severe|alert|emerg|abort
|denied|refused|forbidden|unauthoriz|unauthoris|timeout|timed out|time out|time-out|not found|no such|not allowed
|not in |cannot|can't|can not|couldn|could not|unable|undefined|undeclared|unresolved|unknown|unrecogni|missing
|invalid|illegal|unexpected|mismatch|segfault|segmentation|core dumped|killed|signal|out of memory|overflow|assert
|expected|actual|received|deprecat|conflict|reject|corrupt|leak|deadlock|vulnerab|broken|crash|stack trace
|stacktrace|caused by|incompatible|insufficient|exceed|skipping|exit code|exit status|exited|non-zero|nonzero
|no space|stopped|never |sanitizer|use-after|uninitiali
|reformat|obsolete|diverged|before you|already in use|already exists|interrupt|stopiteration|no tests|collected 0|different
|goroutine|fault|fuzz|problems found|issues found|exhaust|not met|not pass|did not|does not|do not|is not|lost connection|expired
|unavailable|too many|trap|quota|required|rate limit|try again|please |disconnect|unreachable|unsupported|violat|unsafe|insecure
|incorrect|wrong|malformed|failure|dropped|rollback|rolled back|retry|unhealthy|dead|hang|stuck|breakingerreur|échec|fehler|fallo|falló|ошибка|错误|失败|錯誤|失敗|エラー
|✗|✘|✖|✕|×|❌|⚠|●""".replace("\n", "").split("|"))
PATTERN = re.compile(
    r"\berr(?:s|ed)?\b|\brace\b|\boom\b|\bbad\b|\bnot ok\b|\bxpass(?:ed)?\b|^E\s|^\s*(?:at |File \")|^\s*\^+\s*$"
    r"|\bTS\d{3,5}\b|\b[EWCF]\d{3,4}\b"
    # A source position: "main.go:12:2: ..." or "app.ts(3,4)".
    r"|^\s*(?:[A-Za-z]:)?[^\s:()]+\.\w+(?::\d+[: ]|\(\d+,\d+\))",
    re.I,
)
# pytest progress dots with a failure (F), error (E) or unexpected pass (X) among them.
DOTS = re.compile(r"(?:^|\s)(?=[.sx]*[FEX])[.sxFEX]+(?:\s*\[\s*\d+%\])?\s*$")


NONZERO_BAD = re.compile(r"\b[1-9]\d*\s+(?:tests?\s+)?(?:fail\w*|errors?|broken|warnings?)\b", re.I)


class Rule:
    """strict=True: the shape itself proves the line is a pass/progress line, so a test
    called `test_error_path` that PASSED can go. strict=False yields to IMPORTANT."""

    __slots__ = ("label", "rx", "strict", "header")

    def __init__(self, label, pattern, strict=False, header=False):
        self.label, self.rx = label, re.compile(pattern)
        self.strict, self.header = strict, header


R = Rule
_DUR = r"(?:\s*\(?\d+(?:\.\d+)?\s*m?s\)?)?"

# name -> (command matcher, content sniffer, rules)
FORMATS = {
    "pytest": (
        r"^(?:pytest|py\.test|tox|nox)\b|-m (?:pytest|unittest)\b",
        r"(?m)^=+ (?:test session starts|FAILURES|short test summary info) =*|^\S+::\S+ (?:PASSED|FAILED)|^\w+ \([\w.]+\) \.\.\. (?:ok|FAIL|ERROR)$|^\S+\.py [.sxFEX]+ +\[ *\d+%\]$",
        [
            R("passing tests", r"^\S+::\S+ PASSED(?:\s+\[\s*\d+%\])?\s*$", True),
            R("passing tests", r"^\[gw\d+\] \[\s*\d+%\] PASSED \S+::\S+\s*$", True),
            R("passing tests", r"^\S+\.py [.sx]+\s*(?:\[\s*\d+%\])?\s*$", True),
            R("passing tests", r"^[.sx]{2,}\s*(?:\[\s*\d+%\])?\s*$", True),
            R("passing tests", r"^\w+ \([\w.]+\) \.\.\. ok\s*$", True),
        ],
    ),
    "js-test": (
        r"^(?:jest|vitest|mocha|ava|playwright)\b|^node (?:\S+ )*--test\b|(?:npm|pnpm|yarn|bun)(?: run)? (?:t|test)\b",
        r"(?m)^(?:Test Suites:|TAP version \d|PASS \S+\.[cm]?[jt]sx?\b|\s*Test Files\s+\d| RUN  v\d|\s*\d+ passing \(|ℹ tests \d)",
        [
            R("passing tests", r"^\s*[✓√✔] .+$", True),
            R("passing suites", r"^\s*PASS\s+\S+\.\w+" + _DUR + r"\s*$", True),
            R("passing tests", r"^ok \d+ (?:- )?[^#]*$", True),
        ],
    ),
    "go": (
        r"^go (?:test|build|vet|mod|get|install)\b|^gotestsum",
        r"(?m)^(?:=== RUN|--- (?:PASS|FAIL): )",
        [
            R("passing tests", r"^\s*=== (?:RUN|PAUSE|CONT)\s+\S+\s*$", True, header=True),
            R("passing tests", r"^\s*--- PASS: \S+ \([\d.]+s\)\s*$", True),
            R("module downloads", r"^go: (?:downloading|extracting) \S+ v\S+\s*$", True),
        ],
    ),
    "cargo": (
        r"^cargo\b|^rustc\b",
        r"(?m)^\s*(?:Compiling \S+ v\d|running \d+ tests?$)",
        [
            R("passing tests", r"^test \S+(?: - .*)? \.\.\. ok\s*$", True),
            R("build steps", r"^\s*(?:Compiling|Checking|Downloaded|Downloading|Fresh|Locking|Adding|Unpacking) \S+ v\d\S*(?: \(.*\))?\s*$", True),
        ],
    ),
    "pip": (
        r"^(?:pip3?|uv|poetry|pipx|conda|mamba)\b|-m pip\b",
        r"(?m)^(?:Collecting \S+|Requirement already satisfied: )",
        [
            R("dependency steps", r"^\s*(?:Collecting|Downloading|Using cached|Requirement already satisfied:|Obtaining) \S.*$"),
            R("dependency steps", r"^\s*(?:Preparing metadata|Getting requirements to build wheel|Installing build dependencies|Installing backend dependencies|Building wheel for \S+) .*?(?:started|finished with status 'done'|done)\s*$"),
            R("progress", r"^\s*[-━╸╺ ]{5,}.*\d+(?:\.\d+)?/\d+(?:\.\d+)? [kMG]?B.*$"),
        ],
    ),
    "npm": (
        r"^(?:npm|pnpm|yarn|bun) (?:i|ci|install|add|update)\b|^npx\b",
        r"(?m)^npm (?:http|sill|verb|timing) ",
        [
            R("npm chatter", r"^npm (?:http fetch|sill|verb|timing|info) .*$"),
            R("progress", r"^Progress: resolved \d+, .*(?<!done)$"),
        ],
    ),
    "git": (
        r"^git (?:clone|fetch|pull|push|gc|submodule|lfs|repack|checkout|switch)\b",
        r"(?m)^(?:remote: )?(?:Counting|Compressing|Receiving) objects:",
        [
            R("transfer progress", r"^(?:remote: )?(?:Enumerating|Counting|Compressing|Receiving|Writing|Unpacking) objects: .*$", True),
            R("transfer progress", r"^(?:remote: )?(?:Resolving deltas|Updating files|Checking out files): .*$", True),
        ],
    ),
    "build": (
        r"^(?:make|cmake|ninja|gradle|gradlew|mvn|mvnw|msbuild|dotnet|docker|tsc|webpack|vite|bazel|meson)\b"
        r"|(?:npm|pnpm|yarn|bun)(?: run)? build\b",
        r"(?m)^(?:\[\d+/\d+\] (?:Building|Compiling)|\[\s*\d+%\] Building|> Task :|\[INFO\] (?:Scanning|Downloading))",
        [
            R("build steps", r"^\[\s*\d+(?:%|/\d+)\] (?:Building|Compiling|Linking|Generating|Built target|Copying|Scanning) .*$"),
            R("build steps", r"^> Task :\S+(?: UP-TO-DATE| NO-SOURCE| FROM-CACHE)?\s*$"),
            R("downloads", r"^(?:\[INFO\] )?Download(?:ing|ed)(?: from \S+)?:? .*$"),
            R("layer progress", r"^#\d+ sha256:[0-9a-f]+ [\d.]+[kMG]?B / [\d.]+[kMG]?B.*$", True),
            R("layer progress", r"^\s*[0-9a-f]{12}: (?:Pulling fs layer|Waiting|Downloading|Verifying Checksum|Download complete|Extracting|Pull complete)\b.*$", True),
        ],
    ),
}
for _n, (_c, _s, _r) in list(FORMATS.items()):
    FORMATS[_n] = (re.compile(_c), re.compile(_s), _r)

PROGRESS = re.compile(
    r"^(?=.*[█▉▊▋▌▍▎▏▓▒░━╸#=]{3})\s*(?:\S+[: ]+)?(?:\d{1,3}(?:\.\d+)?%\s*)?[|\[(]?[█▉▊▋▌▍▎▏▓▒░━╸#=>. \-]{8,}[|\])]?\s*(?:\d{1,3}(?:\.\d+)?%.*|\d+/\d+.*)$"
    r"|^\s*[^|]{0,40}\d{1,3}%\|.*\|\s*\d+/\d+.*$"
)
LOGLIKE = re.compile(
    r"^\W{0,2}(?:\d{4}-\d\d-\d\d[T ]\d\d:\d\d|\d\d:\d\d:\d\d|(?:INFO|DEBUG|TRACE)\b)", re.I)
VOLATILE = re.compile(r"0x[0-9a-fA-F]+|\b[0-9a-f]{8,}\b|\d+(?:[.,:]\d+)*")

# These commands print data the reader needs exactly as is.
DATA_COMMANDS = re.compile(
    r"^(?:cat|bat|type|less|more|head|tail|sed|awk|cut|sort|uniq|ls|dir|find|fd|tree|rg|grep|egrep|ag|jq|yq"
    r"|curl|wget|echo|printf|env|printenv|diff|patch|base64|xxd|od|psql|sqlite3|mysql|gh|kubectl|aws|gcloud|az)\b"
    r"|^git (?:diff|show|log|status|blame|cat-file|ls-files|ls-tree|grep|format-patch|rev-list|rev-parse|stash|config|branch|tag|apply|am)\b")


def program_key(argv):
    """Normalise argv to 'pytest', 'npm run build', 'python -m pytest ...'."""
    if not argv:
        return ""
    prog = re.split(r"[\\/]", argv[0])[-1]
    prog = re.sub(r"\.(?:exe|cmd|bat|ps1|sh)$", "", prog, flags=re.I)
    rest = list(argv[1:])
    if prog in ("uv", "poetry", "pdm", "pipenv", "bundle", "pnpm", "yarn") and rest[:1] in (["run"], ["exec"], ["dlx"]) \
            and len(rest) > 1 and not (prog in ("pnpm", "yarn") and rest[1] in ("build", "test")):
        return program_key(rest[1:])
    if prog == "npx":
        while rest and rest[0].startswith("-"):
            rest.pop(0)
        return program_key(rest) if rest else "npx"
    if prog == "git":
        while rest and rest[0].startswith("-"):
            takes_value = rest[0] in ("-C", "-c", "--git-dir", "--work-tree")
            rest = rest[2 if takes_value else 1:]
    return " ".join([prog] + rest)


DATA_KINDS = ("data command", "binary", "json", "ndjson", "markup", "diff", "path list", "search results")


def is_data_command(key):
    return bool(DATA_COMMANDS.match(key))


PATH_LINE = re.compile(r"^(?:\./|/|~/|[A-Za-z]:[\\/])?[^\s:]*(?:[\\/]|\.\w{1,8}$)[^\s:]*$")
GREP_LINE = re.compile(r"^(?:[A-Za-z]:)?[^\s:]+(?::\d+[:-]|[^\s:]*\.\w{1,8}:)")
DIFF_START = re.compile(r"^(?:diff --git |--- |Index: |From [0-9a-f]{40} |@@ -|\*\*\* Begin Patch)")
DIFF_BODY = re.compile(r"(?m)^(?:diff --git |@@ -\d+(?:,\d+)? \+\d+|\*\*\* Begin Patch)")


def _parses(text):
    try:
        return isinstance(json.loads(text), (dict, list))
    except (ValueError, RecursionError):
        return False


def looks_structured(text):
    """Name the kind of data in `text`, or None. Data goes through byte for byte."""
    if "\x00" in text[:65536]:
        return "binary"
    head = text.lstrip("\ufeff \t\r\n")
    lines = [x.rstrip("\r") for x in head.split("\n") if x.strip()]
    if not lines:
        return None
    if head[0] in "{[":
        if _parses(head):
            return "json"
        # Every line must be a record, not only the first few. The last one may be cut short.
        if all(x.lstrip()[0] in "{[" for x in lines[:-1]) and all(_parses(x) for x in lines[:20] + lines[-20:-1]):
            return "ndjson" if len(lines) > 1 else None
    if head.startswith(("<?xml", "<!DOCTYPE", "<html", "<testsuite")):
        return "markup"
    if DIFF_START.match(lines[0]) and DIFF_BODY.search(text):
        return "diff"
    if detect(text):
        return None  # recognised tool report; a diff or JSON inside it is part of the report
    if DIFF_BODY.search("\n".join(lines[:20])):
        return "diff"
    # A few notices followed by a JSON document (npm and friends).
    late = re.search(r"(?m)^[\[{]\s*$", head)
    if late and head.count("\n", 0, late.start()) <= 20 and _parses(head[late.start():]):
        return "json"
    if len(lines) >= 5:
        if sum(1 for x in lines if len(x) < 500 and PATH_LINE.match(x)) >= 0.95 * len(lines):
            return "path list"
        if sum(1 for x in lines if GREP_LINE.match(x[:500])) >= 0.95 * len(lines):
            return "search results"
    return None


@lru_cache(maxsize=65536)
def is_important(line):
    low = line.lower()
    for word in WORDS:
        if word in low:
            return True
    if len(line) > 2000:  # keep pathological lines cheap
        line = line[:1000] + "\n" + line[-1000:]
    return bool(PATTERN.search(line) or DOTS.search(line))


def problem_positions(line, limit=10):
    low = line.lower()
    found = [low.find(w) for w in WORDS] + [m.start() for m in [PATTERN.search(line[:2000])] if m]
    found += [low.rfind(w) for w in WORDS]
    return sorted({p for p in found if p >= 0})[:limit]


def _split_overwrites(line):
    """A carriage return repaints the line. Keep the last paint, plus any earlier
    paint that carried a problem."""
    if "\r" not in line:
        return [line]
    parts = [p for p in line.split("\r") if p.strip()]
    if not parts:
        return [""]
    return [p for p in parts[:-1] if is_important(p) and not PROGRESS.match(p)] + [parts[-1]]


def detect(text, key=""):
    """Formats present, by command name or by content, so `make test` works like `pytest`."""
    names = [n for n, (cmd, _, _) in FORMATS.items() if key and cmd.search(key)]
    if len(text) > 600000:  # headers come first and summaries last
        text = text[:300000] + "\n" + text[-300000:]
    for n, (_, sniff, _) in FORMATS.items():
        if n not in names and sniff.search(text):
            names.append(n)
    return names


def _protected(lines):
    """Indices inside a failure report. Captured output there is evidence, not noise."""
    keep, inside = set(), False
    for i, line in enumerate(lines):
        if line[:1] not in ("=", "f", "t"):
            pass
        elif re.match(r"^=+ (?:FAILURES|ERRORS) =+", line):
            inside = True
        elif re.match(r"^=+ (?:short test summary|warnings summary|\d+ (?:failed|passed))", line):
            inside = False
        elif re.match(r"^failures:\s*$", line):
            inside = True
        elif re.match(r"^test result:", line):
            inside = False
        if inside:
            keep.add(i)
    return keep


def slim_text(text, key="", lossless=False, budget=0, exit_code=None):
    """Return (slimmed_text, info). info['changed'] is False when text is returned as is."""
    info = {"changed": False, "formats": [], "reason": "", "lines_in": text.count("\n") + 1}
    if key and is_data_command(key):
        info["reason"] = "data command"
        return text, info
    kind = looks_structured(text)
    if kind:
        info["reason"] = kind
        return text, info

    lines = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        lines.extend(_split_overwrites(ANSI.sub("", raw)))
    lines = [x.rstrip() for x in lines]

    names = detect("\n".join(lines), key)
    info["formats"] = names
    kept = lines if lossless else _drop_noise(lines, [r for n in names for r in FORMATS[n][2]])
    # A failed command whose problem we do not recognise is where guessing hurts. Only lines
    # whose shape proves a pass or progress go; anything over budget is trimmed by rarity.
    blind = bool(exit_code) and not any(is_important(x) for x in kept if not x.startswith(MARK))
    if blind:
        info["reason"] = "no recognised error line"
        if not lossless:
            kept = _drop_noise(lines, [r for n in names for r in FORMATS[n][2] if r.strict], loose_ok=False)

    out = _fold_exact(kept if lossless or blind else _fold_similar(kept))
    if budget and not lossless:
        out = _fit(out, budget)
    result = "\n".join(out)
    info["changed"] = result != text
    return result, info


def _drop_noise(lines, rules, loose_ok=True):
    n = len(lines)
    verdict = [None] * n
    safe = _protected(lines)
    strict = [r for r in rules if r.strict]
    loose = [r for r in rules if not r.strict] + [_PROGRESS_RULE] if loose_ok else []
    near = set()
    for i, line in enumerate(lines):
        if not line or i in safe or len(line) > 2000:
            if len(line) > 2000 and is_important(line):
                near.update(range(max(0, i - 2), i + 6))
            continue
        for rule in strict:
            if rule.rx.match(line):
                # "PASS x (3 tests, 1 failed)" is a pass line only in shape.
                if "::" in line or not NONZERO_BAD.search(line):
                    verdict[i] = rule
                break
        # Loose matches next to a problem are kept: they are its context.
        if verdict[i] is None and is_important(line):
            near.update(range(max(0, i - 2), i + 6))
    for i, line in enumerate(lines):
        if verdict[i] is None and 0 < len(line) <= 2000 and i not in safe and i not in near:
            for rule in loose:
                if rule.rx.match(line):
                    verdict[i] = rule
                    break
    # A header such as "=== RUN TestX" stays when the next line is real output.
    for i in range(n - 1, -1, -1):
        rule = verdict[i]
        if rule is not None and rule.header:
            j = i + 1
            while j < n and not lines[j]:
                j += 1
            if j < n and verdict[j] is None and not re.match(r"^(?:PASS|ok\s)", lines[j]):
                verdict[i] = None
    out, i = [], 0
    while i < n:
        if verdict[i] is None:
            out.append(lines[i])
            i += 1
            continue
        counts, start = {}, i
        while i < n and verdict[i] is not None:
            counts[verdict[i].label] = counts.get(verdict[i].label, 0) + 1
            i += 1
        if i - start < 2:
            out.extend(lines[start:i])
        else:
            out.append(MARK + "omitted lines: " + ", ".join("%d %s" % (c, k) for k, c in counts.items()) + "]")
    return out


_PROGRESS_RULE = Rule("progress", PROGRESS.pattern)


def _fold_exact(lines):
    out, i = [], 0
    while i < len(lines):
        j = i
        while j + 1 < len(lines) and lines[j + 1] == lines[i]:
            j += 1
        count = j - i + 1
        if count >= 3 and lines[i]:
            out.append(lines[i])
            out.append(MARK + "line above repeated %d times in a row]" % count)
        elif count >= 3:
            out.append("")
        else:
            out.extend(lines[i:j + 1])
        i = j + 1
    return out


def _fold_similar(lines, minimum=8):
    """Only log lines (timestamp or INFO/DEBUG/TRACE prefix) qualify. Rows of numbers in a
    table have the same shape as each other too, and those are data."""
    out, i, n = [], 0, len(lines)
    shape = [VOLATILE.sub("#", x) if LOGLIKE.match(x) and len(x) <= 2000 and not is_important(x) else None for x in lines]
    while i < n:
        j = i
        while shape[i] is not None and j + 1 < n and shape[j + 1] == shape[i]:
            j += 1
        if j - i + 1 >= minimum:
            out += [lines[i], MARK + "omitted lines: %d log lines that differ from these two only in numbers]" % (j - i - 1), lines[j]]
        else:
            out.extend(lines[i:j + 1])
        i = j + 1
    return out


def _clip(line, limit=4000):
    """Shorten one huge line (minified code, a dumped blob) around whatever looks wrong in it."""
    if len(line) <= limit:
        return line
    spans = [(0, 1500)]
    for at in problem_positions(line):
        spans.append((max(0, at - 150), at + 270))
    spans.append((len(line) - 300, len(line)))
    out, at = [], 0
    for a, b in spans:
        a = max(a, at)
        if b <= a:
            continue
        if a > at:
            out.append(" %s%d characters of this line omitted] " % (MARK, a - at))
        out.append(line[a:b])
        at = max(at, b)
    return "".join(out)


def _fit(lines, budget):
    """Trim the middle to a character budget. Important lines and markers always stay, so
    the result can exceed the budget when there is that much to report."""
    if sum(len(x) + 1 for x in lines) <= budget:
        return lines
    lines = [_clip(x) for x in lines]
    n = len(lines)
    keep = [is_important(x) or x.startswith(MARK) for x in lines]
    left = budget - sum(len(x) + 1 for x, k in zip(lines, keep) if k)
    # Context first, then the end (summaries live there), then the start.
    context = [j for i in range(n) if keep[i] and not lines[i].startswith(MARK) for j in (i + 1, i - 1, i + 2, i + 3)]
    # Then lines unlike the others: bulk output repeats its shapes, and a message this filter has
    # no word for usually stands out by appearing once.
    shapes = [VOLATILE.sub("#", x[:300]) for x in lines]
    count = Counter(shapes)
    rest = sorted(range(max(0, n - 40)), key=lambda i: (count[shapes[i]], min(i, n - i)))
    order = list(range(n - 1, max(-1, n - 41), -1)) + context + rest
    for j in order:
        if left <= 0:
            break
        if 0 <= j < n and not keep[j] and len(lines[j]) < left:
            keep[j] = True
            left -= len(lines[j]) + 1
    out, i = [], 0
    while i < n:
        if keep[i]:
            out.append(lines[i])
            i += 1
            continue
        start = i
        while i < n and not keep[i]:
            i += 1
        out.append(MARK + "omitted lines: %d unremarkable, to fit the output limit]" % (i - start))
    return out


def est_tokens(text_or_len):
    """Rough estimate, about 4 characters per token. Not a tokenizer."""
    n = text_or_len if isinstance(text_or_len, int) else len(text_or_len)
    return (n + 3) // 4
