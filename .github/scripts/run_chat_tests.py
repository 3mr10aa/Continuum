"""Run a test file's test functions without pytest, and print one line per test.

The proof runs on the payload's own python, which carries the engine's dependencies and not
pytest. Importing the module by path and calling each `test_*` function is enough for the files
this is used on - they are plain functions with asserts - and it prints every name with its
result, so a file that reports "3 failed" cannot hide which three.

Exit codes: 0 every test passed, 1 at least one failed, 2 the module could not be imported at
all. 2 is not a pass: a runner that cannot load the tests has tested nothing.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import sys
import traceback


class _NeedsFixture(Exception):
    """A test that cannot run here because it needs a fixture this runner does not provide."""


def pytest_shim():
    """A pytest just big enough for the tests that use it, and no more.

    The payload's python carries the engine's dependencies and not pytest, and the tests in this
    repository import it: one to say pytest.skip and decline out loud, another to register an
    autouse fixture. Without a stand-in both die on the import, and a run cannot tell "there is
    no pytest here" from "the drawing was not read" - which on 20 December turned a test with a
    real DWG waiting for it into a skip, and on 24 December turned an autouse fixture into an
    AttributeError that failed the step while proving nothing.

    So the stand-in provides `fixture` as well as `skip`. `fixture` returns the function
    unchanged: this runner calls each `test_*` function itself and runs no fixtures, so a fixture
    registered here is never invoked, and the file that declares one must also be able to run
    without it - which is why the runner says CONTINUUM_PROOF_RUNNER in the environment before
    importing. A stand-in cannot make a test pass; it can only stop the import from lying.
    """
    try:
        import pytest  # noqa: F401
        return "the real pytest"
    except ImportError:
        pass
    import types
    module = types.ModuleType("pytest")

    class Skipped(Exception):
        pass

    def skip(reason=""):
        raise Skipped(reason)

    def fixture(*decorator_args, **decorator_kwargs):  # noqa: ARG001 - the API is the argument list
        """`@pytest.fixture`, and `@pytest.fixture(autouse=True)`: the function comes back as it is."""
        if len(decorator_args) == 1 and callable(decorator_args[0]) and not decorator_kwargs:
            return decorator_args[0]

        def register(function):
            return function

        return register

    module.skip = skip
    module.Skipped = Skipped
    module.fixture = fixture
    module.__instinct_stand_in__ = True
    sys.modules["pytest"] = module
    return "a stand-in that provides skip and fixture (the payload has no pytest)"


def load(path):
    name = os.path.splitext(os.path.basename(path))[0]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", required=True)
    parser.add_argument("--label", default="")
    parser.add_argument("--no-skips", action="store_true",
                        help="a skipped test fails the run: a skip is not a pass")
    args = parser.parse_args()
    label = args.label or os.path.basename(args.file)
    print(f"{label}: pytest is {pytest_shim()}")
    # Said before the file is imported, because a file that registers an autouse fixture has to
    # know whether a runner that never runs fixtures is the one running it.
    os.environ["CONTINUUM_PROOF_RUNNER"] = "1"
    try:
        module = load(args.file)
    except Exception:  # noqa: BLE001 - the traceback is the answer
        print(f"{label}: the test file could not be imported, so nothing in it ran")
        traceback.print_exc()
        return 2
    names = [n for n in dir(module) if n.startswith("test_") and callable(getattr(module, n))]
    # A few of these tests take pytest's fixtures. tmp_path is a temporary directory and this
    # runner can make one; anything else is named and skipped rather than handed a stand-in that
    # would change what the test proves.
    import inspect
    import pathlib
    import tempfile

    def call(name):
        function = getattr(module, name)
        parameters = list(inspect.signature(function).parameters)
        arguments = []
        for parameter in parameters:
            if parameter == "tmp_path":
                arguments.append(pathlib.Path(tempfile.mkdtemp()))
            else:
                raise _NeedsFixture(parameter)
        return function(*arguments)

    failed, skipped = [], []
    for name in names:
        try:
            call(name)
        except _NeedsFixture as fixture:
            skipped.append(name)
            print(f"{label}: SKIP {name}: needs the pytest fixture {fixture}, which this runner "
                  f"does not provide")
        except Exception as error:  # noqa: BLE001 - the message is the finding
            kind = type(error).__name__
            if kind == "Skipped":
                # pytest.skip without pytest: the test said why it could not run, and that is a
                # skip rather than a pass. It is printed with its reason and counted apart.
                skipped.append(name)
                print(f"{label}: SKIP {name}: {error}")
            elif kind == "ModuleNotFoundError" and "pytest" in str(error):
                skipped.append(name)
                print(f"{label}: SKIP {name}: this python has no pytest, so the test could not "
                      f"even decide whether to run")
            else:
                failed.append(name)
                print(f"{label}: FAIL {name}: {kind}: {error}")
        else:
            print(f"{label}: PASS {name}")
    # Some files in this repository use unittest classes rather than plain functions, and a runner
    # that silently ran none of them would report a full file as empty.
    import unittest
    suite = unittest.TestLoader().loadTestsFromModule(module)
    case_count = suite.countTestCases()
    if case_count:
        print(f"{label}: {case_count} unittest case(s), one line each:")
        result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(suite)
        for test, trace in result.failures + result.errors:
            failed.append(str(test))
            first = (trace.strip().splitlines() or [""])[-1]
            print(f"{label}: FAIL {test}: {first}")
    if not names and not case_count:
        print(f"{label}: the file holds no tests this runner can find, so nothing in it ran")
        return 2
    total = len(names) + case_count
    passed = total - len(failed) - len(skipped)
    print(f"{label}: {passed} of {total} passed"
          + (f", skipped: {skipped}" if skipped else "")
          + (f", failed: {failed}" if failed else ""))
    if failed:
        return 1
    if skipped and args.no_skips:
        print(f"{label}: a skip is not a pass, and this run was told so: {skipped}")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
