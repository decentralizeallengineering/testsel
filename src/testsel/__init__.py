"""testsel: run only the tests a change can break. Any doubt means run everything.

  testsel build  [--tests tests] [--ref main] [--workers 4]    run the suite once with coverage and write the map
  testsel select [--head HEAD] [--base main]                   print the test ids to run, or the one line FULL

Selected for the change base...head:
  - new and changed test files;
  - for a changed function body: every test that executed the file;
  - for a change outside function bodies (constants, imports, signatures, docstrings), or in a file with a function that
    runs at import: also every test file that imports the file, directly or through other modules, because coverage ties
    what happens at import to no test, or only to the first one;
  - for any change outside the test folders: every test that starts another process, because coverage does not see what runs
    there;
  - every test that matches --always.
FULL when: no map, unknown map commit, no change, a changed file the map does not know, shared test files (conftest,
fixtures, helpers), or build settings. The map lies outside the repository's history: .git/testsel/map.json.
Run it in the folder where you run pytest. In a repository with several packages each folder has its own map.
"""
import argparse
import ast
import collections
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

SHARED = r"(^|/)conftest\.py$|fixture|(^|/)(pyproject\.toml|setup\.(py|cfg)|pytest\.ini|tox\.ini|requirements[^/]*\.txt)$"
IS_TEST = re.compile(r"(^|/)(test_[^/]*|[^/]*_test)\.py$")


def git(repo, *a):
    p = subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True)
    return p.stdout if p.returncode == 0 else None


def under(path, folders):
    return any(path == d or path.startswith(d.rstrip("/") + "/") for d in folders)


def imports_of(tree, files):
    """{file: [project files it imports]}, read from the source. A name that fits several files counts for all of them."""
    ends = collections.defaultdict(set)     # "pkg/mod" and every shorter tail -> files
    for f in files:
        parts = re.sub(r"(/__init__)?\.py$", "", f).split("/")
        for i in range(len(parts)):
            ends["/".join(parts[i:])].add(f)
    out = {}
    for f in files:
        got = set()
        try:
            with open(os.path.join(tree, f), encoding="utf-8") as fh:
                nodes = list(ast.walk(ast.parse(fh.read())))
        except (SyntaxError, ValueError):
            nodes = []
        for n in nodes:
            if isinstance(n, ast.Import):
                names = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                here = f.split("/")[:-n.level] if n.level else []
                mod = ".".join(here + ([n.module] if n.module else []))
                names = [mod] + [f"{mod}.{a.name}" if mod else a.name for a in n.names]
            else:
                continue
            for name in names:
                p = name.split(".")
                for i in range(1, len(p) + 1):          # importing a.b also runs a/__init__.py
                    got |= ends.get("/".join(p[:i]), set())
        out[f] = sorted(got - {f})
    return out


def bodies(text):
    """The lines inside function bodies, without docstrings: a docstring is there from the import on."""
    inside = set()
    for n in ast.walk(ast.parse(text)):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            start = n.body[0].end_lineno + 1 if ast.get_docstring(n, clean=False) is not None else n.body[0].lineno
            inside.update(range(max(start, n.lineno + 1), n.end_lineno + 1))
    return inside


def build(repo, tests, ref, workers, mp, args):
    sha = (git(repo, "rev-parse", "--verify", ref + "^{commit}") or "").strip()
    if not sha:
        sys.exit(f"testsel: no such ref {ref}")
    work = tempfile.mkdtemp(prefix="testsel-")
    try:
        tree = work + "/tree"
        os.mkdir(tree)
        top, folder = git(repo, "rev-parse", "--show-toplevel").strip(), git(repo, "rev-parse", "--show-prefix").strip()
        tar = subprocess.run(["git", "-C", top, "archive", sha], capture_output=True, check=True).stdout
        subprocess.run(["tar", "-x", "-C", tree], input=tar, check=True)
        tree = os.path.normpath(f"{tree}/{folder}")
        py = [os.path.relpath(os.path.join(d, f), tree) for d, _, fs in os.walk(tree) for f in fs if f.endswith(".py")]
        mine = [f for f in py if under(f, tests) and IS_TEST.search(f)]
        if not mine:
            sys.exit(f"testsel: no test files in {' '.join(tests)} at {ref}. Run testsel in the folder where you run pytest, or pass --tests.")
        shards = [[] for _ in range(workers)]
        for f in sorted(mine, key=lambda f: -os.path.getsize(f"{tree}/{f}")):
            min(shards, key=lambda s: sum(os.path.getsize(f"{tree}/{x}") for x in s)).append(f)
        shards = [s for s in shards if s]
        with open(work + "/rc", "w") as f:
            f.write("[run]\nsource = .\n")
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

        def run(k):
            env = dict(os.environ, COVERAGE_FILE=f"{work}/cov{k}", TESTSEL_OUT=f"{work}/out{k}", PYTHONDONTWRITEBYTECODE="1",
                       PYTHONPATH=os.pathsep.join(x for x in (tree + "/src", tree, here, os.environ.get("PYTHONPATH")) if x))
            cmd = [sys.executable, "-m", "coverage", "run", f"--rcfile={work}/rc", "-m", "pytest", "-q", "-p", "testsel.covctx",
                   "-p", "no:cacheprovider", *args, *shards[k]]
            return subprocess.run(cmd, cwd=tree, env=env, capture_output=True, text=True)

        with concurrent.futures.ThreadPoolExecutor(workers) as ex:
            runs = list(ex.map(run, range(len(shards))))
        import coverage
        seconds, spawns, files, at_import = {}, set(), collections.defaultdict(set), set()
        for k, r in enumerate(runs):
            if r.returncode not in (0, 1) or not os.path.exists(f"{work}/out{k}"):    # 1 = some tests failed: still mapped
                sys.exit(f"testsel: pytest did not finish (exit {r.returncode}), no map written\n{(r.stdout + r.stderr)[-2000:]}")
            with open(f"{work}/out{k}") as f:
                out = json.load(f)
            seconds.update(out["seconds"])
            spawns.update(out["spawns"])
            data = coverage.CoverageData(f"{work}/cov{k}")
            data.read()
            ran, importing = {}, {""}      # importing: "" is outside any test; a test that is the first to import a module joins it
            for f in data.measured_files():
                rel = os.path.relpath(f, os.path.realpath(tree))
                if not rel.startswith(".."):
                    lines = data.contexts_by_lineno(f)
                    files[rel].update(c for cs in lines.values() for c in cs if c)
                    try:
                        with open(f, encoding="utf-8") as fh:
                            inside = bodies(fh.read())
                    except (OSError, SyntaxError, ValueError):      # written and removed by a test, or not UTF-8
                        continue
                    ran[rel] = {c for n, cs in lines.items() if n in inside for c in cs}
                    if not under(rel, tests):
                        importing.update(c for n, cs in lines.items() if n not in inside for c in cs)
            at_import.update(f for f, contexts in ran.items() if contexts & importing)
        source = {f: sorted(v) for f, v in files.items() if not under(f, tests)}
        if not any(source.values()):
            sys.exit("testsel: no test executed a source file of the copy, no map written. Either the tests only start the program as "
                     "another process, which coverage cannot follow, or they import a package installed from another folder "
                     "instead of the repository's own `src` or top folder.")
        os.makedirs(os.path.dirname(mp), exist_ok=True)
        with open(mp + ".tmp", "w") as f:
            json.dump({"commit": sha, "test_folders": tests, "tests": seconds, "spawns": sorted(spawns), "files": source,
                       "at_import": sorted(at_import), "imports": imports_of(tree, py)}, f)
        os.replace(mp + ".tmp", mp)
        print(f"map: {len(seconds)} tests, {len(source)} source files, commit {sha[:9]}")
    finally:
        shutil.rmtree(work)


def only_bodies(repo, base, head, f):
    """True when every changed line of f, before and after, lies inside a function body."""
    fork = (git(repo, "merge-base", base, head) or "").strip()
    diff = git(repo, "diff", "-U0", fork, head, "--", f)
    old, new = git(repo, "show", f"{fork}:./{f}"), git(repo, "show", f"{head}:./{f}")
    if not fork or diff is None or old is None or new is None:
        return False
    for text, group in ((old, 1), (new, 3)):
        try:
            inside = bodies(text)
        except (SyntaxError, ValueError):
            return False
        for m in re.finditer(r"^@@ -(\d+)(,\d+)? \+(\d+)(,\d+)? @@", diff, re.M):
            start, count = int(m[group]), int((m[group + 1] or ",1")[1:])
            if not inside.issuperset(range(start, start + count)):
                return False
    return True


def select(repo, base, head, mp, always="", shared=SHARED, ignore=""):
    """-> (test ids, "ok"), or ([], "FULL: reason")."""
    try:
        with open(mp) as f:
            m = json.load(f)
        at_import = m["at_import"]
    except (OSError, ValueError, KeyError):
        return [], "FULL: no map, or one of an older version, run testsel build"
    if git(repo, "cat-file", "-e", m["commit"] + "^{commit}") is None:
        return [], "FULL: the map's commit is not in this repository"
    for ref in (base, head):
        if git(repo, "rev-parse", "--verify", "--quiet", ref + "^{commit}") is None:
            return [], f"FULL: unknown ref {ref}"
    diff = git(repo, "diff", "--no-renames", "--name-status", f"{base}...{head}")
    if not diff:
        return [], f"FULL: no change against {base}"
    folder = git(repo, "rev-parse", "--show-prefix").strip() or "."
    changed = [(state, os.path.relpath(f, folder)) for state, f in (line.split("\t", 1) for line in diff.splitlines())]
    ids = {t for t in m["tests"] if always and re.search(always, t)}
    importers = collections.defaultdict(set)
    for f, got in m["imports"].items():
        for g in got:
            importers[g].add(f)
    for state, f in changed:
        if re.search(shared, f):
            return [], f"FULL: shared file {f}"
        if ignore and re.search(ignore, f):
            continue
        if under(f, m["test_folders"]):
            if not IS_TEST.search(f):
                return [], f"FULL: shared test file {f}"
            if state != "D":
                ids.add(f)
            continue
        if f not in m["files"]:
            return [], f"FULL: not in the map {f}"
        ids.update(m["files"][f], m["spawns"])
        if f in at_import or not only_bodies(repo, base, head, f):
            seen, todo = {f}, [f]
            while todo:
                for g in importers[todo.pop()] - seen:
                    seen.add(g)
                    todo.append(g)
            ids.update(t for t in m["tests"] if t.split("::")[0] in seen)
    whole = {i for i in ids if "::" not in i}
    gone = {f for state, f in changed if state == "D"}
    ids = {i for i in ids if i in whole or i.split("::")[0] not in whole | gone}
    return (sorted(ids), "ok") if ids else ([], "FULL: no test reaches this change")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="testsel", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=".", help="the folder where you run pytest")
    ap.add_argument("--map", help="map file (default: in testsel/ in the repository's git folder)")
    sp = ap.add_subparsers(dest="cmd", required=True)
    b = sp.add_parser("build", help="run the suite once and write the map")
    b.add_argument("--tests", nargs="+", default=["tests"], help="test folders")
    b.add_argument("--ref", default="HEAD")
    b.add_argument("--workers", type=int, default=4)
    b.add_argument("--pytest-arg", action="append", default=[], help="extra pytest argument, repeatable (--pytest-arg=-mfast)")
    s = sp.add_parser("select", help="print the tests to run")
    s.add_argument("--base", default="main")
    s.add_argument("--head", default="HEAD")
    s.add_argument("--always", default="", help="regular expression: test ids that always run")
    s.add_argument("--shared", default=SHARED, help="regular expression: files that mean FULL")
    s.add_argument("--ignore", default="", help=r"regular expression: files that cannot break a test, for example '\.md$'")
    a = ap.parse_args(argv)
    folder = git(a.repo, "rev-parse", "--show-prefix")
    if folder is None:
        sys.exit("testsel: not a git repository: " + a.repo)
    mp = a.map or os.path.join(a.repo, git(a.repo, "rev-parse", "--git-common-dir").strip(), "testsel", folder.strip(), "map.json")
    if a.cmd == "build":
        build(a.repo, a.tests, a.ref, a.workers, mp, a.pytest_arg)
        return 0
    ids, why = select(a.repo, a.base, a.head, mp, a.always, a.shared, a.ignore)
    print("\n".join(ids) if why == "ok" else "FULL")
    print(f"{len(ids)} selected" if why == "ok" else why, file=sys.stderr)
    return 0
