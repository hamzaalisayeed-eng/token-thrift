"""Run every test with up to 3 worker processes: python tests/run.py"""
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent


def flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item


def run(name):
    start = time.time()
    res = subprocess.run([sys.executable, "-m", "unittest", name], cwd=str(HERE), stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, timeout=300)
    return name, res.returncode, time.time() - start, res.stdout.decode("utf-8", "replace")


def main():
    tests = list(flatten(unittest.defaultTestLoader.discover(str(HERE))))
    # One job per test for the slow classes, one per class for the rest. Every test is in exactly one job.
    jobs = {t.id() if ".Fuzz." in t.id() or ".Wrapper." in t.id() else t.id().rsplit(".", 1)[0] for t in tests}
    slow = ("large_output", "no_failure", "only_known", "random_text", "lingering")
    order = sorted(jobs, key=lambda j: not any(s in j for s in slow))
    failed = 0
    start = time.time()
    with ThreadPoolExecutor(3) as pool:
        for name, code, _, text in pool.map(run, order):
            if code:
                failed += 1
                print(text)
    print("%d tests in %d jobs, %d jobs failed, %.1fs" % (len(tests), len(jobs), failed, time.time() - start))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
