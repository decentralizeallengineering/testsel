"""faults.py FOLDER [--faults 25] [--seed 1]: does testsel miss a failing test? Prints one row of the README's table.

Breaks a copy of the repository on purpose, one fault at a time (a function that raises, or a constant set to None), runs the
full suite, and counts the failing tests that testsel did not select. FOLDER is where you run pytest. Needs its dependencies.
"""
import argparse
import ast
import json
import os
import random
import subprocess
import sys
import tempfile

_failed = set()


def pytest_runtest_logreport(report):       # this file is also the pytest plugin that notes what failed
    if report.failed:
        _failed.add(report.nodeid)


def pytest_collectreport(report):
    if report.failed:
        _failed.add(report.nodeid)


def pytest_sessionfinish():
    with open(os.environ["FAULTS_OUT"], "w") as f:
        json.dump(sorted(_failed), f)


def places(folder, files):
    """[(file, first line, last line, new text)], one for each function body and each constant of a module."""
    out = []
    for name in files:
        with open(os.path.join(folder, name), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.body[0].lineno > n.lineno:
                out.append((name, n.body[0].lineno, n.body[-1].end_lineno, " " * n.body[0].col_offset + "raise RuntimeError('planted')\n"))
        for n in tree.body:
            if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and not n.targets[0].id.startswith("__"):
                out.append((name, n.lineno, n.end_lineno, n.targets[0].id + " = None\n"))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder")
    ap.add_argument("--faults", type=int, default=25)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()

    def git(d, *args):
        return subprocess.run(["git", "-C", d, "-c", "user.name=faults", "-c", "user.email=faults@example.com", *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    with tempfile.TemporaryDirectory(prefix="faults-") as tmp:
        git(".", "clone", "-q", git(a.folder, "rev-parse", "--show-toplevel"), tmp + "/copy")
        folder = os.path.normpath(os.path.join(tmp, "copy", git(a.folder, "rev-parse", "--show-prefix")))
        git(folder, "checkout", "-q", "--detach", git(a.folder, "rev-parse", "HEAD"))
        git(folder, "tag", "faults-base")
        env = dict(os.environ, FAULTS_OUT=tmp + "/failed.json", PYTHONDONTWRITEBYTECODE="1",
                   PYTHONPATH=os.pathsep.join([folder + "/src", folder, os.path.dirname(os.path.abspath(__file__))]))

        def suite():
            subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "faults", "-p", "no:cacheprovider", "tests"],
                           cwd=folder, env=env, capture_output=True)
            with open(tmp + "/failed.json") as f:
                failed = set(json.load(f))
            os.remove(tmp + "/failed.json")
            return failed

        def testsel(*args):
            return subprocess.run([sys.executable, "-m", "testsel", "--map", tmp + "/map.json", *args], cwd=folder,
                                  check=True, stdout=subprocess.PIPE, text=True).stdout.split("\n")[:-1]

        print(*testsel("build"), file=sys.stderr)
        before = suite()
        with open(tmp + "/map.json") as f:
            m = json.load(f)
        tests = set(m["tests"])
        all_places = places(folder, sorted(f for f in m["files"] if f.endswith(".py")))
        chosen = random.Random(a.seed).sample(all_places, min(a.faults, len(all_places)))
        broke = missed = ran = 0
        for name, first, last, text in chosen:
            path = os.path.join(folder, name)
            with open(path, encoding="utf-8") as f:
                lines = f.readlines()
            with open(path, "w", encoding="utf-8") as f:
                f.writelines(lines[:first - 1] + [text] + lines[last:])
            git(folder, "commit", "-qam", "fault")
            ids = testsel("select", "--base", "faults-base")
            picked = tests if ids == ["FULL"] else {t for t in tests if t in ids or t.split("::")[0] in ids}
            # a test file that cannot be imported fails as a whole: all its tests must be in the selection
            failed = {t for f in suite() - before for t in tests if t == f or t.split("::")[0] == f}
            broke += bool(failed)
            missed += len(failed - picked)
            ran += len(picked)
            print(f"{name}:{first} {text.strip()}: {len(failed)} failed, {len(picked)} selected, missed {sorted(failed - picked)}", file=sys.stderr)
            git(folder, "reset", "-q", "--hard", "faults-base")
        n = len(chosen)
        print(f"| {os.path.basename(os.path.abspath(a.folder))} {git(a.folder, 'rev-parse', '--short=7', 'HEAD')} | {n} | {broke} | {missed} | {ran / n:.0f} of {len(tests)} |")


if __name__ == "__main__":
    main()
