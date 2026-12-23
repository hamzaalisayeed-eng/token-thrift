"""Slimmer tests. Run: python -m unittest discover -s tests"""
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "token-thrift", "scripts")
sys.path.insert(0, SCRIPTS)
import slimlib  # noqa: E402

SLIM = os.path.join(SCRIPTS, "slim.py")
PY = sys.executable
WIN = os.name == "nt"

# Problem lines written from the formats of real tools, not from the filter's own pattern.
FAILURES = """FAILED tests/test_a.py::test_total - assert 3 == 4
ERROR tests/test_db.py - sqlalchemy.exc.OperationalError: (psycopg2.OperationalError)
tests/test_a.py::test_total FAILED                                      [ 41%]
tests/test_a.py::test_total ERROR                                       [ 41%]
[gw3] [ 55%] FAILED tests/test_b.py::test_x
tests/test_a.py ..F..                                                   [ 60%]
E       assert 'PASSED' == 'ok'
E   ModuleNotFoundError: No module named 'yaml'
>       raise ValueError("bad row 17")
ValueError: bad row 17
KeyError: 'user_id'
RuntimeWarning: coroutine 'main' was never awaited
Traceback (most recent call last):
  File "/app/main.py", line 10, in <module>
=== 1 failed, 812 passed in 9.31s ===
=== 3 passed, 1 error in 0.41s ===
FAIL: test_sum (tests.test_math.TestMath.test_sum)
FAILED (failures=1, errors=2)
  ✕ adds two numbers (4 ms)
  ● Calculator › adds two numbers
    Expected: 4
    Received: 3
FAIL src/calc.test.ts
 × src/calc.test.ts > adds 3ms
Tests:       1 failed, 211 passed, 212 total
  1 failing
not ok 14 - handles empty input
      at Object.<anonymous> (src/calc.test.ts:9:17)
--- FAIL: TestDouble (0.00s)
    --- FAIL: TestDouble/negative (0.00s)
FAIL	example.com/repro	0.312s
panic: runtime error: index out of range [5] with length 3
./main.go:12:2: undefined: foo
./main.go:3:8: package foo/bar is not in std; import cycle not allowed
WARNING: DATA RACE
test tests::parses ... FAILED
error[E0308]: mismatched types
warning: unused variable: `x`
thread 'main' panicked at src/main.rs:4:5:
test result: FAILED. 11 passed; 1 failed; 0 ignored
src/app.ts(12,5): error TS2322: Type 'string' is not assignable to type 'number'.
src/app.ts:12:5 - error TS2322: Type 'string' is not assignable
  12:5  error  'x' is not defined  no-undef
✖ 3 problems (2 errors, 1 warning)
npm ERR! code ERESOLVE
npm error code E404
npm warn deprecated har-validator@5.1.5: this library is no longer supported
ERROR: Could not find a version that satisfies the requirement nope==9.9
ERROR: No matching distribution found for nope==9.9
WARNING: Retrying (Retry(total=4)) after connection broken by 'ReadTimeoutError'
main.c:10:5: error: expected ';' before 'return'
main.c:4:9: warning: unused variable 'i' [-Wunused-variable]
/usr/bin/ld: main.o: undefined reference to `sqrt'
collect2: error: ld returned 1 exit status
make: *** [Makefile:12: all] Error 2
ninja: build stopped: subcommand failed.
Segmentation fault (core dumped)
Killed
fatal: repository 'https://example.com/x.git/' not found
error: failed to push some refs to 'origin'
 ! [rejected]        main -> main (non-fast-forward)
CONFLICT (content): Merge conflict in app.py
Permission denied (publickey).
curl: (6) Could not resolve host: example.invalid
bash: foo: command not found
OSError: [Errno 28] No space left on device
[ERROR] Failed to execute goal on project demo: Could not resolve dependencies
BUILD FAILED in 3s
> Task :compileJava FAILED
Program.cs(5,13): error CS0103: The name 'foo' does not exist in the current context
2026-01-02 03:04:05 ERROR worker 12 lost connection
2026-01-02 03:04:05,123 CRITICAL disk 91% full
java.lang.NullPointerException
Caused by: java.io.IOException: Broken pipe
AddressSanitizer: heap-use-after-free on address 0x602000000010
Timeout - Async callback was not invoked within the 5000 ms timeout
Process exited with code 137
12 vulnerabilities (3 moderate, 9 high)
Fehler: Datei fehlt
エラー: ファイルが見つかりません""".split("\n")

# Written after the vocabulary was fixed. Most of these contain no word the filter knows, which is
# the point: they test the fallback that keeps lines unlike their neighbours. Do not add their words
# to the filter; write new lines instead.
HELD_OUT = """Your local changes would be overwritten by merge
nothing to commit, working tree clean
Aborted!
Test suite empty
1 pending migration
Checksum differs for a.tar.gz
Port 8080 is taken
Module parse stopped at line 4
Skipped 14 tests
Assertion `n > 0' tripped
oops: kernel stack frame
E: Package 'foo' has no installation candidate
Peer closed the connection
NaN encountered in loss at step 41
Gradient norm inf
Solver did not converge
No module named foo
returned None instead of dict
Circular import: a -> b -> a
Lint score 6.1/10 (previous run: 9.8/10)
Flaky: retried 3 times
SIGSEGV
low memory
yarn run v1 ELIFECYCLE
Ignored build scripts: esbuild
WARN 2 moderate audit findings
Bailed out
slow test: 91s
Could only satisfy 3 of 4 constraints
duplicate symbol _main""".split("\n")

UNKNOWN = ["zorp level 7 quux", "balance 10291.22 | 14 | 0.31", "x = [1, 2, 3]", "  note for the reader",
           "Total time 4.2s", "Sharpe 1.41 MaxDD -12.2%", "src/a.py      120     12    90%   4-9", "| a | b |", "naïve café — ok"]


def noise(rng, kind):
    i = rng.randrange(10000)
    word = rng.choice(["alpha", "error", "fail", "timeout", "beta", "warning"])
    return {
        "pytest -v": lambda: "tests/test_%s.py::test_%s_%d PASSED%s[ %d%%]" % (word, word, i, " " * 20, i % 100),
        "pytest": lambda: "tests/test_%s.py %s [ %d%%]" % (word, "." * rng.randint(1, 60), i % 100),
        "jest": lambda: "  ✓ %s case %d (%d ms)" % (word, i, i % 9 + 1),
        "go test -v": lambda: rng.choice(["=== RUN   Test%s%d", "--- PASS: Test%s%d (0.01s)"]) % (word, i),
        "cargo test": lambda: rng.choice(["test %s::t%d ... ok", "   Compiling %s v1.%d.0"]) % (word, i),
        "git clone u": lambda: "Receiving objects: %d%% (%d/10000)" % (i % 100, i),
        "pip install x": lambda: "Collecting pkg-%d" % i,
        "docker build .": lambda: "#12 sha256:%064x 1.0MB / %d.0MB 0.3s" % (i, i),
    }[kind]()


KINDS = ["pytest -v", "pytest", "jest", "go test -v", "cargo test", "git clone u", "pip install x", "docker build ."]


def call(*args, **kw):
    kw.setdefault("timeout", 240)
    return subprocess.run([PY, SLIM] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)


class Fuzz(unittest.TestCase):
    seeds = int(os.environ.get("FUZZ_RUNS", "1500"))

    def test_no_failure_line_is_dropped(self):
        for seed in range(self.seeds):
            rng = random.Random(seed)
            kind = rng.choice(KINDS)
            lines = [noise(rng, kind if rng.random() < .8 else rng.choice(KINDS)) for _ in range(rng.randint(0, 250))]
            planted = rng.sample(FAILURES, rng.randint(1, 8))
            for p in planted:
                deco = rng.choice(["%s", "%s", "\x1b[31m%s\x1b[0m", "Working 40%%\r%s", "%s\r"])
                lines.insert(rng.randint(0, len(lines)), deco % p)
            eol = rng.choice(["\n", "\r\n"])
            key = rng.choice([kind, "", "make", "python run.py"])
            budget = rng.choice([0, 500, 9000])
            out, _ = slimlib.slim_text(eol.join(lines), key, budget=budget, exit_code=rng.choice([None, 0, 1]))
            got = [x.rstrip() for x in slimlib.ANSI.sub("", out).replace("\r", "\n").split("\n")]
            for p in planted:
                self.assertIn(p.rstrip(), got, "seed %d key %r budget %d lost %r" % (seed, key, budget, p))

    def test_only_known_noise_is_removed_and_order_holds(self):
        for seed in range(self.seeds):
            rng = random.Random(100000 + seed)
            kind = rng.choice(KINDS)
            signal, lines = [], []
            for i in range(rng.randint(1, 200)):
                if rng.random() < .3:
                    text = "%s #%d" % (rng.choice(UNKNOWN), i)
                    signal.append(text)
                else:
                    text = noise(rng, kind)
                lines.append(text)
            out, _ = slimlib.slim_text("\n".join(lines), kind, exit_code=0)
            kept = [x for x in out.split("\n") if x in set(signal)]
            self.assertEqual(kept, signal, "seed %d" % seed)

    def test_every_problem_line_is_recognised(self):
        for line in FAILURES:
            self.assertTrue(slimlib.is_important(line), line)

    def test_budget_keeps_odd_lines_it_has_no_word_for(self):
        for seed in range(100):
            rng = random.Random(seed)
            odd = rng.sample(HELD_OUT, 4)
            lines = ["step %d wrote part %d of the bundle" % (i, i * 7) for i in range(3000)]
            for x in odd:
                lines.insert(rng.randint(0, 2900), x)
            out, _ = slimlib.slim_text("\n".join(lines), "make", budget=9000, exit_code=rng.choice([0, 1]))
            for x in odd:
                self.assertIn(x, out.split("\n"), "seed %d" % seed)

    def test_random_text_never_raises(self):
        rng = random.Random(5)
        alphabet = "ab1 \t\r\n\x1b[]{}%|=#█✓é漢\x00\ud800"
        for _ in range(1500):
            text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 400)))
            slimlib.slim_text(text, rng.choice(KINDS), budget=rng.choice([0, 50]), exit_code=rng.choice([0, 1]))


class Rules(unittest.TestCase):
    def test_structured_output_is_untouched(self):
        diff = "diff --git a/x b/x\n@@ -1,2 +1,2 @@\n" + "-same\n" * 9 + "+same\n" * 9
        samples = [json.dumps([0] * 500, indent=0), '{"a":1}\n' * 300, diff, "<?xml version='1.0'?>\n" + "<a/>\n" * 99,
                   "npm warn old lockfile\n{\n" + '"a": [\n' + "0,\n" * 50 + "0]\n}"]
        for text in samples:
            out, info = slimlib.slim_text(text, "npm test", budget=100)
            self.assertEqual(out, text)
            self.assertFalse(info["changed"])

    def test_data_commands_are_untouched(self):
        text = "same\n" * 500
        for cmd in (["git", "show", "HEAD:a"], ["git", "-C", "x", "diff"], ["cat", "f"], ["rg", "-l", "x"], ["ls"], [r"C:\x\grep.exe", "a"]):
            self.assertEqual(slimlib.slim_text(text, slimlib.program_key(cmd), budget=100)[0], text)

    def test_data_recognised_by_content(self):
        paths = "\n".join("src/pkg%d/test_error_%d.py" % (i % 7, i) for i in range(3000))
        winpaths = "\n".join("C:\\repo\\src\\mod%d.py" % i for i in range(3000))
        grep = "\n".join("src/a%d.py:%d:    value = PASSED or 3" % (i % 9, i) for i in range(3000))
        grep_plain = "\n".join("src/a%d.py:    value = 3" % (i % 9) for i in range(3000))
        js = json.dumps([{"name": "t.py::a PASSED", "n": i} for i in range(3000)], indent=1)
        nd = "\n".join(json.dumps({"n": i}) for i in range(3000))
        diff = "--- a/log\n+++ b/log\n@@ -1,3000 +1,3000 @@\n" + "\n".join("+t.py::a%d PASSED" % i for i in range(3000))
        for text, kind in ((paths, "path list"), (winpaths, "path list"), (grep, "search results"), (grep_plain, "search results"),
                           (js, "json"), (nd, "ndjson"), (diff, "diff")):
            for code in (0, 1):
                out, info = slimlib.slim_text(text, "python tool.py", budget=9000, exit_code=code)
                self.assertEqual((out == text, info["reason"]), (True, kind))

    def test_reports_are_not_mistaken_for_data(self):
        passes = ["t.py::a%d PASSED" % i for i in range(3000)]
        for extra in ('{"a": 1}', "@@ -1,2 +1,2 @@", "[\n1\n]", "src/a.py"):
            out, _ = slimlib.slim_text("\n".join(["collecting", extra] + passes + [extra]), "python run_tests.py", budget=9000, exit_code=1)
            self.assertLess(len(out), 300)
            self.assertIn(extra, out)
        out, info = slimlib.slim_text("\n".join(['{"a": 1}'] * 9 + ["plain step %d of work" % i for i in range(3000)]), "x", budget=9000)
        self.assertLess(len(out), 9500)

    def test_wrapped_runners_are_detected_by_content(self):
        runs = {"pytest": ["=== test session starts ==="] + ["tests/a.py::t%d PASSED [ 1%%]" % i for i in range(900)],
                "unittest": ["test_a%d (m.T.test_a%d) ... ok" % (i, i) for i in range(900)],
                "jest": ["  ✓ adds %d (1 ms)" % i for i in range(9000)] + ["Test Suites: 1 passed, 1 total"],
                "go": ["--- PASS: TestA%d (0.00s)" % i for i in range(900)],
                "cargo": ["running 900 tests"] + ["test m::t%d ... ok" % i for i in range(900)]}
        for name, lines in runs.items():
            for key in ("make test", "tox", "npm test", "python run_tests.py", ""):
                for code in (0, 7):
                    out, _ = slimlib.slim_text("\n".join(lines + ["odd closing words"]), key, budget=9000, exit_code=code)
                    self.assertLess(len(out), 200, (name, key, code))
                    self.assertIn("odd closing words", out)

    def test_number_tables_are_not_folded(self):
        text = "\n".join("%d %d %d" % (i, i * 3, i * 7) for i in range(300))
        self.assertEqual(slimlib.slim_text(text, "python backtest.py")[0], text)

    def test_captured_output_of_a_failure_is_kept(self):
        block = ["=== FAILURES ===", "____ test_x ____", "inner/test_y.py::test_1 PASSED", "inner/test_y.py::test_2 PASSED", "=== short test summary info ==="]
        out, _ = slimlib.slim_text("\n".join(["t.py::a PASSED"] * 50 + block), "pytest -v", exit_code=1)
        for line in block:
            self.assertIn(line, out)

    def test_go_output_of_a_failing_test_keeps_its_header(self):
        out, _ = slimlib.slim_text("=== RUN   TestA\n--- PASS: TestA (0.00s)\n=== RUN   TestB\n    b_test.go:5: got 3\n--- FAIL: TestB (0.00s)\nFAIL", "go test -v", exit_code=1)
        self.assertIn("=== RUN   TestB\n    b_test.go:5: got 3\n--- FAIL: TestB", out)

    def test_unrecognised_failure_loses_only_proven_passes(self):
        text = "\n".join(["t.py::a%d PASSED" % i for i in range(50)] + ["zorp quux"])
        out, info = slimlib.slim_text(text, "pytest -v", exit_code=3, budget=100)
        self.assertEqual(out, "[slim: omitted lines: 50 passing tests]\nzorp quux")
        self.assertIn("no recognised", info["reason"])
        loose = "\n".join("Collecting thing%d" % i for i in range(50)) + "\nzorp quux"
        self.assertEqual(slimlib.slim_text(loose, "pip install x", exit_code=3)[0], loose)

    def test_assertion_before_long_backtrace_survives_budget(self):
        lines = ["FAIL!  : DemoTest::importantCase() Compared values are not the same", "   Actual   (value): 1", "   Expected (want) : 2"]
        lines += ["#%d  0x00007f%04d in frame%d () from /usr/lib/libdemo.so" % (i, i, i) for i in range(3000)]
        out, _ = slimlib.slim_text("\n".join(lines), "ctest", exit_code=1, budget=2000)
        self.assertLess(len(out), 3000)
        for line in lines[:3]:
            self.assertIn(line, out)

    def test_huge_line_is_clipped_around_the_problem(self):
        out, _ = slimlib.slim_text("x" * 300000 + " SyntaxError: here " + "y" * 300000, "", exit_code=1, budget=9000)
        self.assertIn("SyntaxError: here", out)
        self.assertLess(len(out), 9000)

    def test_similar_log_lines_fold_but_levels_do_not_hide(self):
        lines = ["2026-01-01 10:00:%02d INFO request %d ok" % (i % 60, i) for i in range(100)]
        lines[50] = "2026-01-01 10:00:50 ERROR request 50 lost"
        out, _ = slimlib.slim_text("\n".join(lines), "python app.py")
        self.assertIn(lines[50], out)
        self.assertLess(out.count("\n"), 12)


class Wrapper(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="thrift slim é ")
        os.environ["TOKEN_THRIFT_RAW_DIR"] = os.path.join(cls.tmp, "raw")
        os.environ["TOKEN_THRIFT_NO_TIPS"] = "1"

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("TOKEN_THRIFT_RAW_DIR")
        os.environ.pop("TOKEN_THRIFT_NO_TIPS")
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def raw_path(self, out):
        return out.decode("utf-8").rsplit("complete output: ", 1)[1].split("]")[0]

    def test_exit_codes(self):
        codes = [0, 1, 2, 7, 127, 255] + ([0xC0000005] if WIN else [])
        for code in codes:
            body = "import os; os._exit(%d)" % (code - 2 ** 32 if code > 2 ** 31 else code)
            self.assertEqual(call("--", PY, "-c", body).returncode, code)
        self.assertEqual(call("--", "surely-not-a-program").returncode, 127)

    @unittest.skipIf(WIN, "POSIX signals")
    def test_signal_exit_code(self):
        self.assertEqual(call("--", PY, "-c", "import os; os.kill(os.getpid(), 9)").returncode, 137)

    def test_silent_wrapped_runner_with_unrecognised_error(self):
        """Regression: exit 7 with no known error word used to print all 6,000 lines without a note."""
        body = ("import sys; w=sys.stdout.buffer.write\n"
                "for i in range(3000): w(b'test_mod.py::test_%d PASSED [%d%%]\\n' % (i, i // 60))\n"
                "w(b'the widget count came out as 41 but the ledger says 42\\n')\n"
                "for i in range(3000): w(b'test_mod2.py::test_%d PASSED\\n' % i)\n"
                "sys.stdout.flush(); sys.stderr.buffer.write('connexion refus\\u00e9e: caf\\u00e9\\n'.encode()); sys.stderr.flush(); sys.exit(7)")
        res = call("--", PY, "-c", body)
        out = res.stdout.decode("utf-8")
        self.assertEqual(res.returncode, 7)
        self.assertIn("the widget count came out as 41 but the ledger says 42", out)
        self.assertIn("connexion refusée: café", out)
        self.assertIn("no recognised error line", out)
        self.assertLess(len(out), 600)
        self.assertGreater(os.path.getsize(self.raw_path(res.stdout)), 150000)

    def test_large_passthrough_is_announced_on_stderr_only(self):
        for body, why in (("import json; print(json.dumps(list(range(9000)), indent=1))", b"json"),
                          ("for i in range(3000): print('src/x%d.py' % i)", b"path list"),
                          ("for i in range(100): print('ab' * 40, 'cd' * i)", b"no known noise")):
            plain = subprocess.run([PY, "-c", body], stdout=subprocess.PIPE).stdout
            res = call("--", PY, "-c", body)
            self.assertEqual(res.stdout, plain)
            self.assertIn(b"passed through unchanged (" + why, res.stderr)
        self.assertEqual(call("--", PY, "-c", "print([1])").stderr, b"")

    def test_json_larger_than_one_chunk(self):
        res = call("--", PY, "-c", "import sys; w=sys.stdout.write; w('[\\n'); w('0,\\n' * 6000000); w('0]\\n')")
        self.assertIn(b"(json)", res.stderr)
        self.assertNotIn(b"[slim:", res.stdout)

    def test_small_output_is_byte_identical(self):
        res = call("--", PY, "-c", "import sys; sys.stdout.buffer.write('é漢 ok\\r\\n\\x1b[1mbold'.encode())")
        self.assertEqual(res.stdout, "é漢 ok\r\n\x1b[1mbold".encode())

    def test_raw_file_is_complete_and_unicode_survives(self):
        body = ("import sys; w=sys.stdout.buffer.write\n"
                "for i in range(400): w(('tests/tést_%d.py::test_漢 PASSED [ 50%%]\\n' % i).encode())\n"
                "w('E   assert \"naïve\" == \"漢字\"\\n'.encode()); w(b'caf\\xe9 ERROR legacy byte\\n'); sys.exit(1)")
        res = call("--", PY, "-c", body)
        self.assertEqual(res.returncode, 1)
        out = res.stdout.decode("utf-8")
        self.assertIn('E   assert "naïve" == "漢字"', out)
        self.assertIn("café ERROR legacy byte", out)
        self.assertIn("exit code 1", out)
        with open(self.raw_path(res.stdout), "rb") as fh:
            raw = fh.read()
        self.assertEqual(raw.count(b"PASSED"), 400)
        self.assertIn(b"caf\xe9 ERROR", raw)
        self.assertLess(len(res.stdout), len(raw) / 5)

    def test_large_output(self):
        body = ("import sys\nfor i in range(700000):\n"
                " print('tests/test_a.py::test_%07d PASSED                       [ 50%%]' % i)\n"
                " if i % 233333 == 5: print('FAILED needle', i)\nsys.exit(1)")
        res = call("--", PY, "-c", body)
        out = res.stdout.decode()
        self.assertEqual(res.returncode, 1)
        self.assertEqual(out.count("FAILED needle"), 4 if 700000 % 233333 > 5 else 3)
        self.assertLess(len(out), 12000)
        self.assertGreater(os.path.getsize(self.raw_path(res.stdout)), 40 * 1024 * 1024)

    def test_timeout_keeps_partial_output(self):
        res = call("--timeout", "6", "--", PY, "-u", "-c", "print('ERROR before hang'); import time; time.sleep(60)")
        self.assertEqual(res.returncode, 124)
        self.assertIn(b"ERROR before hang", res.stdout)
        self.assertIn(b"partial", res.stderr)

    def test_lingering_grandchild_does_not_hang(self):
        body = "import subprocess,sys; subprocess.Popen([sys.executable,'-c','import time; time.sleep(90)']); print('done')"
        start = time.time()
        res = call("--", PY, "-c", body)
        self.assertLess(time.time() - start, 60)
        self.assertIn(b"done", res.stdout)

    @unittest.skipIf(WIN, "POSIX signals")
    def test_terminated_wrapper_stops_the_command_and_reports(self):
        mark = os.path.join(self.tmp, "cleaned")
        body = ("import signal,sys,time\n"
                "def bye(*a): open(%r,'w').close(); sys.exit(3)\n"
                "signal.signal(signal.SIGTERM, bye); print('ERROR so far', flush=True); time.sleep(120)" % mark)
        proc = subprocess.Popen([PY, SLIM, "--", PY, "-c", body], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        raw = os.path.join(self.tmp, "raw")
        deadline = time.time() + 60
        while time.time() < deadline and not any(b"ERROR so far" in self.read(os.path.join(raw, f)) for f in (os.listdir(raw) if os.path.isdir(raw) else [])):
            time.sleep(.1)
        proc.terminate()
        out, _ = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 143)
        self.assertIn(b"ERROR so far", out)
        self.assertTrue(os.path.exists(mark), "the command had no chance to clean up")

    @staticmethod
    def read(path):
        try:
            with open(path, "rb") as fh:
                return fh.read()
        except OSError:
            return b""

    def test_default_raw_folder_is_private_and_anonymous(self):
        env = {k: v for k, v in os.environ.items() if k != "TOKEN_THRIFT_RAW_DIR"}
        env.update(TMPDIR=self.tmp, TEMP=self.tmp, TMP=self.tmp)
        code = "import sys; sys.path.insert(0, %r); import slim; print(ascii(slim.raw_dir()))" % SCRIPTS
        shown = lambda: subprocess.run([PY, "-c", code], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        name = os.path.basename(eval(shown().stdout.decode()))
        self.assertEqual(name, "token-thrift" if WIN else "token-thrift-%d" % os.getuid())
        if not WIN:
            full = os.path.join(self.tmp, name)
            os.chmod(full, 0o755)
            shown()
            self.assertEqual(os.stat(full).st_mode & 0o777, 0o700)
            os.rmdir(full)
            os.mkdir(full + "-elsewhere")
            os.symlink(full + "-elsewhere", full)
            self.assertIn(b"not a folder of yours", shown().stderr)
            os.unlink(full)

    def test_tips_show_once_and_never_near_data(self):
        state = os.path.join(self.tmp, "state")
        env = {k: v for k, v in os.environ.items() if k not in ("CI", "TOKEN_THRIFT_NO_TIPS")}
        env["TOKEN_THRIFT_STATE_DIR"] = state
        noisy = "for i in range(200): print('a.py::t%d PASSED' % i)\nraise SystemExit(4)"
        first = call("--", PY, "-c", "print('[1, 2]')", env=env)
        self.assertEqual((first.stdout.strip(), first.stderr), (b"[1, 2]", b""))
        res = [call("--", PY, "-c", noisy, env=env) for _ in range(2)]
        self.assertEqual([r.stderr.count(b"token-thrift tips") for r in res], [1, 0])
        self.assertEqual([r.returncode for r in res], [4, 4])
        self.assertNotIn(b"tips", res[0].stdout)
        self.assertLess(len(res[0].stderr), 420)
        blocker = os.path.join(self.tmp, "blocker")
        open(blocker, "w").close()
        res = call("--", PY, "-c", noisy, env=dict(env, TOKEN_THRIFT_STATE_DIR=os.path.join(blocker, "x")))
        self.assertEqual((res.returncode, res.stderr), (4, b""))
        res = subprocess.run([PY, os.path.join(SCRIPTS, "tokens.py"), "tips"], env=env, stdout=subprocess.PIPE)
        self.assertIn(b"~carried", res.stdout)

    def test_option_order_does_not_matter(self):
        for args in (["-", "--cmd", "pytest"], ["--cmd", "pytest", "-"]):
            self.assertEqual(call(*args, input=b"hello\n").stdout, b"hello\n")

    def test_filter_mode_runs_nothing_and_keeps_failures(self):
        text = "\n".join(["a.py::t%d PASSED" % i for i in range(200)] + ["FAILED a.py::boom - KeyError: 1"])
        res = call("-", "--cmd", "pytest -v", input=text.encode())
        self.assertIn(b"FAILED a.py::boom - KeyError: 1", res.stdout)
        self.assertLess(len(res.stdout), len(text) / 3)

    def test_shell_line_and_opt_out(self):
        self.assertEqual(call("-c", "exit 5").returncode, 5)
        env = dict(os.environ, TOKEN_THRIFT="0")
        res = call("--", PY, "-c", "print('a.py::t PASSED\\n'*200)", env=env)
        self.assertEqual(res.stdout.count(b"PASSED"), 200)

    def test_unwritable_raw_dir_still_runs_the_command(self):
        blocker = os.path.join(self.tmp, "file")
        open(blocker, "w").close()
        res = call("--", PY, "-c", "print('hello'); raise SystemExit(3)", env=dict(os.environ, TOKEN_THRIFT_RAW_DIR=blocker))
        self.assertEqual((res.returncode, res.stdout.strip()), (3, b"hello"))
        self.assertIn(b"unfiltered", res.stderr)

    @unittest.skipUnless(WIN, "batch files")
    def test_batch_shim(self):
        shim = os.path.join(self.tmp, "tool.cmd")
        with open(shim, "w") as fh:
            fh.write("@echo off\necho got %1\nexit /b 9\n")
        res = call("--", shim, "abc")
        self.assertEqual((res.returncode, res.stdout.strip()), (9, b"got abc"))
        res = call("--", shim, "a&calc")
        self.assertEqual(res.returncode, 127)
        self.assertIn(b"cmd.exe would interpret", res.stderr)


if __name__ == "__main__":
    unittest.main()
