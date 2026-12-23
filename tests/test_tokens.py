"""Analyser tests on synthetic transcripts."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "token-thrift", "scripts")
sys.path.insert(0, SCRIPTS)
import tokens  # noqa: E402

os.environ["TOKEN_THRIFT_NO_TIPS"] = "1"  # tests must not use up the real first run

SECRET = "SECRET_CONTENT_xyz"


def reply(mid, blocks=(), t="10:00:00", model="claude-opus-5-6", inp=0, w5=0, w60=0, read=0, out=0, **extra):
    return dict({"type": "assistant", "timestamp": "2026-05-01T%s.000Z" % t, "message": {
        "id": mid, "model": model, "role": "assistant", "content": list(blocks),
        "usage": {"input_tokens": inp, "cache_creation_input_tokens": w5 + w60, "cache_read_input_tokens": read, "output_tokens": out,
                  "cache_creation": {"ephemeral_5m_input_tokens": w5, "ephemeral_1h_input_tokens": w60}}}}, **extra)


def use(uid, name, **inp):
    return {"type": "tool_use", "id": uid, "name": name, "input": inp}


def result(uid, text, t="10:00:01", error=False):
    return {"type": "user", "timestamp": "2026-05-01T%s.000Z" % t, "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": uid, "content": text, "is_error": error}]}}


class Analyser(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="thrift tok é ")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def write(self, rel, records, tail=""):
        path = os.path.join(self.root, "C--proj", *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("".join(json.dumps(r) + "\n" for r in records) + tail)

    def data(self, **kw):
        return tokens.analyse(tokens.collect(self.root, **kw))

    def test_one_message_in_many_records_counts_once(self):
        self.write("s1.jsonl", [reply("m1", w60=100, out=5), reply("m1", w60=100, out=50), reply("m2", read=100, inp=3, out=7)])
        d = self.data()
        self.assertEqual(d["api_requests"], 2)
        self.assertEqual(d["usage"], {"input": 3, "write5": 0, "write60": 100, "read": 100, "output": 57})
        # 3 + 100*2 + 100*0.05 + 57*5
        self.assertEqual(d["cost_units"]["total"], 493)

    def test_resumed_copy_is_not_counted_again(self):
        a = [reply("m1", [use("t1", "Bash", command="ls")], w5=10), result("t1", "x" * 40)]
        self.write("s1.jsonl", a)
        self.write("s2.jsonl", a + [reply("m2", read=10)])
        d = self.data()
        self.assertEqual((d["api_requests"], d["tools_est"]["Bash"]["calls"], d["usage"]["write5"]), (2, 1, 10))

    def test_tools_rereads_carry_and_compaction(self):
        def rd(i, uid):
            return [reply("m%d" % i, [use(uid, "Read", file_path="/p/%s.py" % SECRET)]), result(uid, "y" * 400)]
        recs = rd(1, "a") + rd(2, "b") + [reply("m3", [use("e", "Edit", file_path="/p/%s.py" % SECRET)]), result("e", "ok")] + rd(4, "c")
        recs += [{"type": "user", "isCompactSummary": True, "timestamp": "2026-05-01T10:01:00.000Z", "message": {"role": "user", "content": "s"}}]
        recs += rd(5, "d")
        self.write("s1.jsonl", recs)
        d = self.data()
        self.assertEqual((d["repeat_reads_est"]["count"], d["repeat_reads_est"]["tokens"]), (1, 100))  # not after the edit, not after compaction
        self.assertEqual(d["tools_est"]["Read"]["tokens"], 400)
        # Requests after each result, up to the compaction: 'a' is seen by m2..m4, 'b' by m3..m4.
        self.assertEqual(d["tools_est"]["Read"]["carried"], 100 * 2 + 100 * 1)
        self.assertEqual(d["compactions"], 1)

    def test_cache_rebuild_causes(self):
        self.write("s1.jsonl", [reply("m1", w60=50000), reply("m2", read=50000, w60=10, t="10:01:00"),
                                reply("m3", w60=50000, t="12:30:00"), reply("m4", w60=50000, t="12:31:00", model="claude-sonnet-5-6"),
                                reply("m5", w60=50000, t="12:32:00", model="claude-sonnet-5-6")])
        got = {k: v["count"] for k, v in self.data()["cache_rebuilds"].items()}
        self.assertEqual(got, {"idle over 1 hour": 1, "model switch": 1, "prefix changed or other": 1})

    def test_subagents_other_models_and_errors(self):
        self.write("s1.jsonl", [reply("m1", w60=10), reply("x", model="<synthetic>"), reply("g", model="auto", inp=99999, out=9)])
        self.write("s1/subagents/agent-1.jsonl", [reply("n1", [use("t", "Bash", command="C:/tools/%s --k" % SECRET)], w5=3000, isSidechain=True), result("t", "boom", error=True)],
                   tail='{"type":"assistant", broken\n')
        d = self.data()
        self.assertEqual((d["sessions"], d["subagent_threads"], d["subagent_first_request_tokens_median"]), (1, 1, 3000))
        self.assertEqual(d["other_models"]["requests"], 1)
        self.assertEqual(d["usage"]["input"], 0)
        self.assertEqual((d["unreadable_lines"], d["tool_errors"]), (1, 1))
        self.assertIn("other", d["programs_est"])

    def test_no_content_in_any_output(self):
        self.write("s1.jsonl", [reply("m1", [use("t", "Bash", command=SECRET + " --token " + SECRET), use("r", "Read", file_path="/h/%s/%s.py" % (SECRET, SECRET))], w5=9),
                                result("t", SECRET * 9), result("r", SECRET * 9), reply("m2", [{"type": "text", "text": SECRET}, use("r2", "Read", file_path="/h/%s/%s.py" % (SECRET, SECRET))]), result("r2", SECRET)])
        for args in (["report"], ["report", "--json"], ["sessions"], ["compare", "s1", "s1"], ["file", ".py"], ["--top", "3", "report"]):
            res = subprocess.run([sys.executable, os.path.join(SCRIPTS, "tokens.py")] + args + ["--root", self.root], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
            self.assertEqual(res.returncode, 0, res.stdout)
            self.assertNotIn(SECRET.encode(), res.stdout)
            self.assertNotIn(SECRET.lower().encode(), res.stdout.lower())

    def test_names_are_opt_in(self):
        self.write("s1.jsonl", [reply("m1", [use("a", "Read", file_path="/p/Deep/File.py")]), result("a", "y" * 40),
                                reply("m2", [use("b", "Read", file_path="/p/Deep/File.py")]), result("b", "y" * 40)])
        for extra, shown in ((["--names"], True), (["--names", "--json"], True), ([], False), (["--json"], False)):
            res = subprocess.run([sys.executable, os.path.join(SCRIPTS, "tokens.py"), "report", "--root", self.root] + extra, stdout=subprocess.PIPE, timeout=60)
            self.assertEqual(b"/p/Deep/File.py" in res.stdout, shown, extra)

    def test_program_names_and_price_weights(self):
        for text, want in (("cd /x && git status", "git"), ("FOO=1 python3.12 a.py", "python"), (r'"C:\a\npm.cmd" test', "npm"), ("./my-private-tool x", "other"), ("", "other")):
            self.assertEqual(tokens.program(text), want)
        for model, want in (("claude-fable-5-2", .025), ("claude-fable-5", .1), ("claude-opus-5-6", .05), ("us.anthropic.claude-sonnet-5-5-v1", .05),
                            ("claude-opus-4-8", .1), ("claude-sonnet-5", .1), ("claude-sonnet-5-20260101", .1), ("claude-haiku-5-5", .1)):
            self.assertEqual(tokens.read_weight(model), want, model)


if __name__ == "__main__":
    unittest.main()
