![testsel](docs/banner.gif)

# testsel

Selects the pytest tests that a change can affect, from a coverage map. If it is not sure, it says `FULL` and you run everything.

The number in the picture: 300 faults were planted in five public packages. 252 broke at least one test. testsel selected every failing test.

[pytest-testmon](https://github.com/tarpas/pytest-testmon) is the known tool for this. Take it while you edit: it reruns what your last edit touched, by function. Take testsel to compare two commits, in a merge queue or a build job, or when tests start your program as another process: testmon does not see what runs there, testsel always runs those tests.

Python 3.9+. Apache-2.0.

## Example

Ubuntu and Debian refuse `pip install` outside a virtual environment. There, first run `sudo apt install git python3-venv && python3 -m venv .venv && . .venv/bin/activate`.

```
pip install pytest git+https://github.com/decentralizeallengineering/testsel
git clone https://github.com/mahmoud/boltons && cd boltons
git switch -c change 26.2.0
```

```
$ testsel build                        # once, and again when the map gets old
map: 519 tests, 30 source files, commit 4332b35a2
$ sed -i 's/ret = ret.lower()/ret = ret.casefold()/' boltons/strutils.py && git commit -qam change
$ testsel select --base 26.2.0
29 selected
tests/test_ecoutils.py::test_basic
tests/test_fileutils.py::test_iter_find_files
tests/test_strutils.py::TestMultiReplace::test_shortcut_function
...
```

Run it in the folder where you run pytest. In a repository with several packages, each folder has its own map, and a change outside the folder means `FULL`.

In a script, or in the gate of a merge queue:

```sh
testsel select --base main > ids.txt
if grep -qx FULL ids.txt; then python -m pytest; else tr '\n' '\0' < ids.txt | xargs -0 python -m pytest; fi
```

## What it selects

| The change | Tests selected |
|---|---|
| inside a function body | every test that executed the file |
| a constant, import, signature, docstring or anything else outside a function body | those, plus every test file that imports the file, directly or through other modules |
| a file with a function that runs at import, such as a decorator that registers | the same |
| any source file | also every test that starts another process |
| a new or changed test file | the whole file |
| `conftest.py`, fixtures, test helpers, build settings, a file the map does not know | `FULL` |

The second and third row matter. What runs at import, coverage ties to no test. A selector that reads only coverage selects nothing for a changed constant and reports a green run.

## Does it miss anything?

Measured by breaking code on purpose: a function that raises, or a constant set to `None`, with the full suite as the judge. The command for each row is `python bench/faults.py FOLDER --faults 60`.

| Package, commit | Faults | Broke a test | Failing tests missed | Tests run, average |
|---|---|---|---|---|
| [boltons](https://github.com/mahmoud/boltons) 4332b35 | 60 | 39 | 0 | 52 of 519 |
| [pacekeeper](https://github.com/decentralizeallengineering/pacekeeper) 04c642d | 60 | 51 | 0 | 17 of 30 |
| [docxops](https://github.com/decentralizeallengineering/officeops/tree/main/docxops) 6020266 | 60 | 52 | 0 | 26 of 41 |
| [officecheck](https://github.com/decentralizeallengineering/agent-evals/tree/main/officecheck) 992bcd5 | 60 | 58 | 0 | 142 of 189 |
| [xlsxops](https://github.com/decentralizeallengineering/officeops/tree/main/xlsxops) 6020266 | 60 | 52 | 0 | 128 of 145 |

The saving depends on how separate your modules are. boltons is many independent modules: a tenth of the tests. In xlsxops every operation registers itself at import: nearly all of them.

What can still slip through: a file read as data and hidden with `--ignore`, a changed constant in a module loaded by a computed name, and a function whose cached result (`lru_cache`) an earlier test left behind. Run the full suite on a schedule as well.

## Options

- `build --tests DIR...`, `--ref REF`, `--workers N`, `--pytest-arg=ARG` (repeatable).
- `select --head REF`, `--base REF`, `--always REGEX` (test ids that always run), `--ignore REGEX` (files that cannot break a test, for example `'\.md$'`), `--shared REGEX` (files that mean `FULL`).
- `--map FILE` before the command. The default lies in `testsel/` inside the `.git` folder, so nothing is added to your repository.

`select` compares `base...head`, the change alone. It assumes `main` was tested when it moved. Python and pytest only.

## See also

[landbot](https://github.com/decentralizeallengineering/landbot) (local merge queue), [taskmine](https://github.com/decentralizeallengineering/agent-evals/tree/main/taskmine) (benchmark tasks from git history).

License: Apache-2.0.
