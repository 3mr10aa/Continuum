# A number is a number about the environment it was measured in

Three rules, each of them learned by getting it wrong in this tree on 24 December 2026.

## 1. `requirements-lock-win.txt` is the definition of the environment

A number measured in an environment that does not match the lock is a number about the
environment, not about the code. On 24 December the suite reported `OK` while 105 of its
229 tests had never opened: `pydantic`, `pydantic-settings`, `pytest` and `mcp` were not
installed here. With the pinned versions installed the same suite discovers 572 tests, runs
all of them, and passes - and the test that had appeared to hang (`test_a_host_on_the_wrong
_port_is_refused`) passes in milliseconds, because the thing it was waiting for was a
dependency that was not there.

The same rule produced the .rvt diagnosis: a read that was "killed" and a read that "fit"
were the same code, and the difference was `MemTotal: 2,040,788 kB`. A peak without the
machine it peaked on is not a measurement.

## 2. A suite must account for every test, or its green word means nothing

`python -m unittest discover` prints `OK` for a run that did not open a third of itself, and
prints nothing at all for a run that hangs. So the engine's runner (`tools/run-tests.py`)
ends every run with one line that accounts for each test:

    TESTS 317 discovered, 0 could not open, 317 ran, 1 skipped, 0 errors, 0 failures, 82.6 s wall

`could not open`, `did not finish (over N s)` and `not run (budget)` are three different
things and are counted separately. A test that hangs is named, given a bounded amount of
time, and the run continues after it: the stack is printed where it sat, because "it
stopped somewhere" is the same as no answer.

## 3. Time limits are per test, and the clock is not the gate

A whole-run clock tells you that something stopped; it does not tell you where. The limit
in `tools/run-tests.py` is armed before each test and cancelled after it, so one slow test
is not mistaken for a hung one, and one hung test costs its own limit and nothing more.

## 4. A number lives in a file, a test holds it, and a message quotes the file

The first draft of this rule said "no number in a message without the command that produced
it". That still leaves the defect in place: the command is in the message too, and a message
gets copied, shortened and forwarded while the command falls off and the number stays.

On 24 December I wrote "140 windows" in a report. The measured figure is 75; the table beside
it said 17 + 17 + 17 + 24 + 0. The number was not mis-added - it was never computed, which is
the one thing a command in the same message would not have caught either, because I would
have written the command after the number.

So: **the number comes from a file, a test proves the file, and every message quotes the
file.** `docs/rvt-coverage.json` carries the totals (doors 272, windows 75, with_a_host 297,
without_a_host 50, voids 324, fills 297), computed by the tool that writes it, and
`tests/test_coverage_artifacts.py` fails when the totals stop being the sum of the per-file
records or when the arithmetic inside them stops closing. The command is evidence that the
file was produced; it is not the source of the figure.

Three numbers were written from memory in that one session - a bundle hash before it was
computed, a "36" from a substring count, and the 140. All three were corrected. The pattern
is not carelessness in arithmetic: it is a number entering the world without a file under it.
