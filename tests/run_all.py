"""Run every offline test: `.venv\\Scripts\\python.exe tests\\run_all.py` (the pre-commit hook runs it too).

No test makes a network call or spends money: each one runs in its own temporary home folder with fakes for
Google, Gemini, Apify and the websites (see tests/helpers.py).

The tests run in parts side by side, each in its own Python: one part per test file, and one per test of the fault
test, which is by far the longest. WHY: the whole suite one after another takes over a minute, and a check that slow
before every commit is a check people learn to skip. The total is compared with what a plain search for tests finds,
so a part that ran nothing cannot pass for a success. `--coverage FILE` (tools/audit.py) also records which of Leadvark's
lines ran: one FILE.<something> per part, for `coverage combine`. `--share 1/2` runs every second part only: GitHub
gives each share a machine of its own.
"""
import concurrent.futures
import os
import re
import subprocess
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
SPLIT = "test_faults"                                 # the file whose tests are parts of their own


def names(suite):
    """The full name of every test in a suite."""
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from names(item)
        else:
            yield item.id()


def part_of(test):
    """The part a test runs in. A test file that cannot be imported is listed as unittest.loader._FailedTest.<file>:
    its part is the file, so the report shows its real import error."""
    if test.startswith("unittest.loader._FailedTest."):
        return test.split(".")[-1]
    return test if test.startswith(SPLIT + ".") else test.split(".")[0]


def run_here(suite, quiet):
    """Run `suite` in this process; True when all of it passed and nothing tried to reach the internet."""
    result = unittest.TextTestRunner(verbosity=0 if quiet else 2).run(suite)
    import helpers                                  # pylint: disable=import-outside-toplevel
    if helpers.BLOCKED:
        # A test tried to reach the internet: a fake is missing, and the test may have passed for the wrong reason.
        print("FAILED: %d attempt(s) to reach the internet during the tests:" % len(helpers.BLOCKED))
        for line in sorted(set(helpers.BLOCKED))[:20]:
            print("  " + line)
        return False
    return result.wasSuccessful()


def option(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else ""


def run_part(part):
    """(part, passed, how many tests ran, its output, seconds) from one part in its own Python."""
    start = time.monotonic()
    data = option("--coverage")
    measured = ["-m", "coverage", "run", "--source=leadvark", "--parallel-mode", "--data-file=" + data] if data else []
    p = subprocess.run([sys.executable, *measured, os.path.abspath(__file__), "--quiet", "--part", part], check=False,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                       errors="replace", env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    ran = re.search(r"^Ran (\d+) tests?", p.stdout, re.M)
    return part, p.returncode == 0, int(ran.group(1)) if ran else 0, p.stdout, time.monotonic() - start


def main():
    quiet = "--quiet" in sys.argv
    if option("--part"):
        return 0 if run_here(unittest.defaultTestLoader.loadTestsFromName(option("--part")), quiet) else 1
    tests = list(names(unittest.defaultTestLoader.discover(HERE, pattern="test_*.py", top_level_dir=HERE)))
    parts = sorted({part_of(t) for t in tests}, key=lambda p: (not p.startswith(SPLIT), p))   # the long ones first
    if option("--share"):
        nth, of = (int(n) for n in option("--share").split("/"))
        parts = parts[nth - 1::of]
        tests = [t for t in tests if part_of(t) in parts]
    ran, failed = 0, []
    with concurrent.futures.ThreadPoolExecutor(min(8, os.cpu_count() or 2)) as pool:
        for part, ok, n, output, seconds in pool.map(run_part, parts):
            ran += n
            if not quiet or not ok:
                print("%s %s (%d tests, %.0f s)" % ("ok    " if ok else "FAILED", part, n, seconds), flush=True)
            if not ok:
                failed.append(part)
                print(output)
    print("Ran %d of %d tests in %d parts" % (ran, len(tests), len(parts)))
    if ran != len(tests):
        print("FAILED: some tests did not run")
        return 1
    print("FAILED: %s" % ", ".join(failed) if failed else "OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
