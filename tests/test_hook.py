"""Hook and installer tests. They only touch temp directories."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, "skills", "token-thrift", "scripts")
PASSING = "\n".join(["tests/test_a.py::test_%d PASSED [ 50%%]" % i for i in range(200)] + ["=== 200 passed in 1.0s ==="])


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="thrift hook é ")
        self.scripts = os.path.join(self.tmp, "scripts dir")
        shutil.copytree(SOURCE, self.scripts, ignore=shutil.ignore_patterns("__pycache__", "hook-config.json"))
        self.where = self.scripts
        self.env = dict(os.environ, TOKEN_THRIFT_RAW_DIR=os.path.join(self.tmp, "raw"), CLAUDE_CONFIG_DIR=os.path.join(self.tmp, "cfg"))
        self.env.pop("TOKEN_THRIFT", None)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ctl(self, *args):
        return subprocess.run([sys.executable, os.path.join(self.scripts, "hookctl.py")] + list(args), stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, env=self.env, timeout=60)

    def hook(self, command, stdout=PASSING, env=None, raw=None, event="PostToolUse", tool="Bash", **response):
        body = {"hook_event_name": event, "tool_name": tool, "tool_input": {"command": command},
                "tool_response": dict({"stdout": stdout, "stderr": "", "interrupted": False, "isImage": False}, **response)}
        res = subprocess.run([sys.executable, os.path.join(self.where, "slim_hook.py")], input=raw or json.dumps(body).encode(),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=dict(self.env, **(env or {})), timeout=30)
        self.assertEqual((res.returncode, res.stderr), (0, b""))
        return json.loads(res.stdout) if res.stdout else None


class Hook(Base):
    def test_slims_allowlisted_and_keeps_shape(self):
        out = self.hook("cd 'my dir' && CI=1 pytest -v 2>&1", noOutputExpected=False)
        self.assertEqual(set(out), {"hookSpecificOutput"})
        spec = out["hookSpecificOutput"]
        self.assertEqual(set(spec), {"hookEventName", "updatedToolOutput"})  # no permission field, ever
        new = spec["updatedToolOutput"]
        self.assertEqual(set(new), {"stdout", "stderr", "interrupted", "isImage", "noOutputExpected"})
        self.assertIn("200 passed", new["stdout"])
        path = new["stdout"].rsplit("complete output: ", 1)[1][:-1]
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), PASSING)
        self.assertIsNotNone(self.hook("npx jest", tool="PowerShell", stdout="\n".join("  ✓ case %d (1 ms)" % i for i in range(200)) + "\nTests: 200 passed"))

    def test_leaves_everything_else_alone(self):
        for command in ("cat log.txt", "git show HEAD:a", "git diff", "pytest -v | tail -5", "pytest > out.txt", "pytest; cat x",
                        "pytest $(ls)", "python x.py", "TOKEN_THRIFT=0 pytest -v", "pytestx -v", "make 'unclosed", ""):
            self.assertIsNone(self.hook(command), command)
        self.assertIsNone(self.hook("pytest", stdout="short"))
        self.assertIsNone(self.hook("pytest", isImage=True))
        self.assertIsNone(self.hook("pytest", interrupted=True))
        self.assertIsNone(self.hook("pytest", persistedOutputPath="/x"))
        self.assertIsNone(self.hook("pytest", backgroundTaskId="b1"))
        self.assertIsNone(self.hook("pytest", env={"TOKEN_THRIFT": "0"}))
        self.assertIsNone(self.hook("pytest", event="PreToolUse"))
        self.assertIsNone(self.hook("", raw=b"not json"))
        self.assertIsNone(self.hook("", raw=b'{"tool_response": 5}'))

    def test_failure_in_a_zero_exit_run_is_kept(self):
        text = PASSING + "\nFAILED tests/test_z.py::test_q - assert 1 == 2"
        new = self.hook("make test", stdout=text)["hookSpecificOutput"]["updatedToolOutput"]["stdout"]
        self.assertIn("FAILED tests/test_z.py::test_q - assert 1 == 2", new)

    def test_pause_and_extra_commands(self):
        self.ctl("install")
        self.where = os.path.join(self.tmp, "cfg", "token-thrift")
        self.assertIsNone(self.hook("just test"))
        self.ctl("allow", "just test")
        self.assertIsNotNone(self.hook("just test"))
        self.ctl("disable")
        self.assertIsNone(self.hook("pytest"))
        self.ctl("enable")
        self.assertIsNotNone(self.hook("pytest"))


class Installer(Base):
    def test_round_trip_preserves_other_settings(self):
        path = os.path.join(self.tmp, "cfg", "settings.json")
        os.makedirs(os.path.dirname(path))
        before = {"model": "opus", "permissions": {"deny": ["Bash(rm *)"]}, "note": "é漢",
                  "hooks": {"PostToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "mine.sh"}]}], "Stop": []}}
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(before, fh)
        for _ in range(2):  # installing twice must not duplicate
            res = self.ctl("install")
            self.assertEqual(res.returncode, 0, res.stdout)
        self.assertIn(b"other hooks also match", res.stdout)
        with open(path, encoding="utf-8") as fh:
            mid = json.load(fh)
        self.assertEqual(len(mid["hooks"]["PostToolUse"]), 2)
        self.assertEqual(mid["permissions"], before["permissions"])
        entry = mid["hooks"]["PostToolUse"][1]["hooks"][0]
        res = subprocess.run([entry["command"]] + entry["args"], input=b"{}", stdout=subprocess.PIPE, env=self.env, timeout=30)
        self.assertEqual((res.returncode, res.stdout), (0, b""))
        self.assertIn(b"self-test: ok", self.ctl("status").stdout)
        shutil.rmtree(os.path.join(self.tmp, "cfg", "token-thrift", "__pycache__"), ignore_errors=True)
        with open(os.path.join(self.tmp, "cfg", "token-thrift", "slimlib.py"), "a") as fh:
            fh.write("# old")
        self.assertIn(b"run install again", self.ctl("status").stdout)
        self.ctl("uninstall")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "cfg", "token-thrift")))
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), before)
        self.assertTrue([f for f in os.listdir(os.path.dirname(path)) if f.endswith(".bak")])

    def test_project_dry_run_and_broken_settings(self):
        res = self.ctl("install", "--project", self.tmp, "--dry-run")
        self.assertIn(b"would write", res.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, ".claude")))
        self.assertEqual(self.ctl("install", "--project", self.tmp).returncode, 0)
        path = os.path.join(self.tmp, ".claude", "settings.local.json")
        self.ctl("uninstall", "--project", self.tmp)
        with open(path) as fh:
            self.assertEqual(json.load(fh), {})
        with open(path, "w") as fh:
            fh.write("{ // comment\n}")
        res = self.ctl("install", "--project", self.tmp)
        self.assertNotEqual(res.returncode, 0)
        with open(path) as fh:
            self.assertEqual(fh.read(), "{ // comment\n}")


if __name__ == "__main__":
    unittest.main()
