![testsel](docs/banner.webp)

# testsel

**Run only the tests a change can break.** testsel runs your suite once with coverage and remembers which test executed what. Any doubt means it says `FULL`: run everything.

[![tests](https://img.shields.io/github/actions/workflow/status/decentralizeallengineering/testsel/tests.yml?label=tests&labelColor=000000)](https://github.com/decentralizeallengineering/testsel/actions) [![release](https://img.shields.io/github/v/release/decentralizeallengineering/testsel?color=f0dfae&labelColor=000000)](https://github.com/decentralizeallengineering/testsel/releases) [![python](https://img.shields.io/badge/python-3.9%2B-f0dfae?labelColor=000000)](https://github.com/decentralizeallengineering/testsel#readme) [![license](https://img.shields.io/badge/license-Apache--2.0-f0dfae?labelColor=000000)](LICENSE)

![137 faults planted in real repositories: 118 broke a test and all were caught, 0 failing tests missed](docs/result.png)

## 30-second tour

```
$ testsel build --tests tests          # once, and again when the map gets old
map: 145 tests, 7 source files, commit 16c412031
$ testsel select --base main           # for the current branch
tests/test_formulas.py::test_evaluator[=1+2-3.0]
...
```

In a script, or in the gate of a merge queue:

```sh
testsel select --base main > ids.txt
if grep -qx FULL ids.txt; then python -m pytest; else tr '\n' '\0' < ids.txt | xargs -0 python -m pytest; fi
```

## What it selects

| The change | Tests selected |
|---|---|
| inside a function body | every test that executed the file |
| a constant, import, signature or anything else outside a function body | those, plus every test file that imports the file, directly or through other modules |
| any source file | also every test that starts another process |
| a new or changed test file | the whole file |
| `conftest.py`, fixtures, test helpers, build settings, a file the map does not know | `FULL` |

The second row matters. Lines outside functions run at import, so coverage ties them to no test. A selector that reads only coverage selects nothing for a changed constant and reports a green run.

## Does it miss anything?

Measured by breaking code on purpose: 137 seeded faults (a function that raises, a constant set to `None`) in five repositories, with the full suite as the judge. 118 of them broke at least one test. Every failing test was in the selection each time.

| Repository | Faults | Broke a test | Failing tests missed | Tests run, average |
|---|---|---|---|---|
| oldest-asks | 25 | 18 | 0 | 5 of 10 |
| pacekeeper | 50 | 44 | 0 | 17 of 30 |
| docxops | 24 | 22 | 0 | 19 of 41 |
| xlsxops | 20 | 16 | 0 | 92 of 145 |
| officecheck | 18 | 18 | 0 | 98 of 189 |

These are small, tightly coupled packages, so the saving is about half. It depends on how separate your modules are.

An earlier version missed failures here: tests that start the program as another process. Coverage does not see what runs there, so testsel now records which tests start a process and always runs them.

What can still slip through: a file read as data and hidden with `--ignore`, and a changed constant in a module loaded by a computed name. Run the full suite on a schedule as well.

## Options

- `build --tests DIR...`, `--ref REF`, `--workers N`, `--pytest-arg=ARG` (repeatable).
- `select --head REF`, `--base REF`, `--always REGEX` (test ids that always run), `--ignore REGEX` (files that cannot break a test, for example `'\.md$'`), `--shared REGEX` (files that mean `FULL`).
- `--map FILE` before the command. The default is `testsel/map.json` inside the `.git` folder, so nothing is added to your repository.

`select` compares `base...head`, the change alone. It assumes `main` was tested when it moved. Python and pytest only.

## See also

[landbot](https://github.com/decentralizeallengineering/landbot) (local merge queue), [taskmine](https://github.com/decentralizeallengineering/agent-evals/tree/main/taskmine) (benchmark tasks from git history).

License: Apache-2.0.
