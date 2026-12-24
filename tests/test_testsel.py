"""Every test builds a real map of a small repository, changes it, and reads the selection."""
import json
import os
import subprocess

import pytest

import testsel

FILES = {
    "pytest.ini": "[pytest]\npythonpath = .\n",
    "README.md": "hello\n",
    "app/__init__.py": "",
    "app/limits.py": "TOP = 3\n",
    "app/area.py": "from app.limits import TOP\n\n\ndef area(a, b):\n    return min(a * b, TOP)\n",
    "app/greet.py": "def greet(n):\n    return 'hi ' + n\n",
    "app/lonely.py": "def lonely():\n    return 1\n",
    "tests/test_area.py": "from app.area import area\n\n\ndef test_area():\n    assert area(1, 2) == 2\n",
    "tests/test_greet.py": "from app import greet\n\n\ndef test_greet():\n    assert greet.greet('a') == 'hi a'\n",
}
AREA, GREET = "tests/test_area.py::test_area", "tests/test_greet.py::test_greet"


def git(d, *a):
    subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@example.com", *a], check=True, capture_output=True)


def write(d, f, text):
    os.makedirs(os.path.dirname(d / f), exist_ok=True)
    (d / f).write_text(text)


@pytest.fixture
def repo(tmp_path):
    for f, text in FILES.items():
        write(tmp_path, f, text)
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    testsel.build(str(tmp_path), ["tests"], "main", 2, str(tmp_path / ".git/testsel/map.json"), [])
    git(tmp_path, "checkout", "-qb", "change")
    return tmp_path


def pick(d, changes, **kw):
    for f, text in changes.items():
        git(d, "rm", "-q", f) if text is None else write(d, f, text)
    git(d, "add", ".")
    git(d, "commit", "-qm", "change")
    return testsel.select(str(d), "main", "change", str(d / ".git/testsel/map.json"), **kw)


def test_unknown_ref_is_named(repo, tmp_path):
    mp = tmp_path / "map.json"
    head = testsel.git(str(repo), "rev-parse", "HEAD").strip()
    mp.write_text(json.dumps({"commit": head, "at_import": {}, "tests": {}}))
    assert testsel.select(str(repo), "nosuchbranch", "HEAD", str(mp)) == ([], "FULL: unknown ref nosuchbranch")
    assert testsel.select(str(repo), "HEAD", "gone", str(mp)) == ([], "FULL: unknown ref gone")
    assert testsel.select(str(repo), "HEAD", "HEAD", str(mp)) == ([], "FULL: no change against HEAD")


def test_function_body_selects_the_tests_that_ran_it(repo):
    assert pick(repo, {"app/greet.py": FILES["app/greet.py"].replace("hi ", "ho ")}) == ([GREET], "ok")


def test_constant_reaches_tests_through_other_modules(repo):
    assert pick(repo, {"app/limits.py": "TOP = 1\n"}) == ([AREA], "ok")


def test_new_and_deleted_test_files(repo):
    new = {"tests/test_new.py": "def test_n():\n    pass\n", "tests/test_greet.py": None, "app/greet.py": "def greet(n):\n    return n\n"}
    assert pick(repo, new) == (["tests/test_new.py"], "ok")


@pytest.mark.parametrize("change", [
    {"tests/conftest.py": ""}, {"tests/helper.py": ""}, {"pytest.ini": "[pytest]\n"}, {"app/new.py": "x = 1\n"},
    {"README.md": "changed\n"}, {"app/lonely.py": "def lonely():\n    return 2\n"},
])
def test_doubt_means_full(repo, change):
    ids, why = pick(repo, change)
    assert ids == [] and why.startswith("FULL")


def test_ignore_and_always(repo):
    assert pick(repo, {"README.md": "changed\n"}, ignore=r"\.md$", always="greet") == ([GREET], "ok")


def test_full_without_a_map(repo, tmp_path):
    assert testsel.select(str(repo), "main", "change", str(tmp_path / "none"))[1].startswith("FULL")


def test_a_suite_that_cannot_start_writes_no_map(repo):
    mp = repo / "other.json"
    with pytest.raises(SystemExit):
        testsel.build(str(repo), ["tests"], "main", 1, str(mp), ["--no-such-option"])
    assert not mp.exists()


def test_src_layout_without_any_path_setting(tmp_path):
    write(tmp_path, "src/pkg/__init__.py", "def one():\n    return 1\n")
    write(tmp_path, "tests/test_one.py", "import pkg\n\n\ndef test_one():\n    assert pkg.one() == 1\n")
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    testsel.build(str(tmp_path), ["tests"], "main", 1, str(tmp_path / ".git/testsel/map.json"), [])
    git(tmp_path, "checkout", "-qb", "change")
    assert pick(tmp_path, {"src/pkg/__init__.py": "def one():\n    return 2\n"}) == (["tests/test_one.py::test_one"], "ok")


def test_a_test_that_starts_a_process_runs_for_every_source_change(tmp_path):
    write(tmp_path, "app.py", "def go():\n    print('out')\n\n\nif __name__ == '__main__':\n    go()\n")
    write(tmp_path, "tests/test_cli.py", "import subprocess\nimport sys\n\n\ndef test_cli():\n"
          "    assert subprocess.run([sys.executable, 'app.py'], capture_output=True).stdout\n\n\ndef test_other():\n    pass\n")
    write(tmp_path, "tests/test_in.py", "import app\n\n\ndef test_in():\n    app.go()\n")
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    testsel.build(str(tmp_path), ["tests"], "main", 1, str(tmp_path / ".git/testsel/map.json"), [])
    git(tmp_path, "checkout", "-qb", "change")
    ids, why = pick(tmp_path, {"app.py": "def go():\n    pass\n\n\nif __name__ == '__main__':\n    go()\n"})
    assert (ids, why) == (["tests/test_cli.py::test_cli", "tests/test_in.py::test_in"], "ok")


def test_a_package_in_a_subfolder(tmp_path):
    write(tmp_path, "one/src/pkg/__init__.py", "def one():\n    return 1\n")
    write(tmp_path, "one/tests/test_one.py", "import pkg\n\n\ndef test_one():\n    assert pkg.one() == 1\n")
    write(tmp_path, "two/mod.py", "X = 1\n")
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    folder = tmp_path / "one"
    testsel.build(str(folder), ["tests"], "main", 1, str(tmp_path / ".git/testsel/map.json"), [])
    git(tmp_path, "checkout", "-qb", "change")

    def picked():
        return testsel.select(str(folder), "main", "change", str(tmp_path / ".git/testsel/map.json"))

    write(tmp_path, "one/src/pkg/__init__.py", "def one():\n    return 2\n")
    git(tmp_path, "commit", "-qam", "inside the folder")
    assert picked() == (["tests/test_one.py::test_one"], "ok")
    write(tmp_path, "two/mod.py", "X = 2\n")
    git(tmp_path, "commit", "-qam", "outside the folder")
    assert picked() == ([], "FULL: not in the map ../two/mod.py")


def test_each_folder_has_its_own_map(tmp_path, monkeypatch, capsys):
    for name in ("one", "two"):
        write(tmp_path, f"{name}/{name}.py", "def f():\n    return 1\n")
        write(tmp_path, f"{name}/tests/test_{name}.py", f"import {name}\n\n\ndef test_f():\n    assert {name}.f() == 1\n")
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    for name in ("one", "two"):
        monkeypatch.chdir(tmp_path / name)
        testsel.main(["build", "--workers", "1"])
    git(tmp_path, "checkout", "-qb", "change")
    write(tmp_path, "one/one.py", "def f():\n    return 2\n")
    git(tmp_path, "commit", "-qam", "change")
    capsys.readouterr()
    monkeypatch.chdir(tmp_path / "one")
    testsel.main(["select"])
    assert capsys.readouterr().out == "tests/test_one.py::test_f\n"
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit, match="no test files in tests"):
        testsel.main(["build"])


@pytest.mark.parametrize("late", [False, True])
def test_a_function_that_runs_at_import_reaches_every_importer(tmp_path, late):
    write(tmp_path, "reg.py", "ALL = {}\n\n\ndef add(f):\n    ALL[f.__name__] = f\n    return f\n")
    write(tmp_path, "ops.py", "from reg import ALL, add\n\n\n@add\ndef one():\n    return 1\n")
    load = "def test_a():\n    import ops\n    assert ops.one() == 1\n\n\ndef test_b():\n    import ops\n    assert 'one' in ops.ALL\n"
    write(tmp_path, "tests/test_ops.py", load if late else load.replace("    import ops\n", "").replace("def test_a", "import ops\n\n\ndef test_a"))
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    testsel.build(str(tmp_path), ["tests"], "main", 1, str(tmp_path / ".git/testsel/map.json"), [])
    git(tmp_path, "checkout", "-qb", "change")
    change = {"reg.py": "ALL = {}\n\n\ndef add(f):\n    return f\n"}
    assert pick(tmp_path, change) == (["tests/test_ops.py::test_a", "tests/test_ops.py::test_b"], "ok")


def test_a_docstring_is_not_part_of_the_body(repo):
    texts = {"app/greet.py": "def greet(n):\n    'Say hi.'\n    return 'hi ' + n\n"}
    texts["tests/test_doc.py"] = "from app import greet\n\n\ndef test_doc():\n    assert greet.greet.__doc__ == 'Say hi.'\n"
    pick(repo, texts)
    mp = str(repo / ".git/testsel/map.json")
    testsel.build(str(repo), ["tests"], "change", 1, mp, [])
    write(repo, "app/greet.py", texts["app/greet.py"].replace("Say hi", "Say ho"))
    git(repo, "commit", "-qam", "docstring")
    assert testsel.select(str(repo), "change~1", "change", mp) == (["tests/test_doc.py::test_doc", GREET], "ok")
