#!/usr/bin/env bash
# The engine's own dependencies, for the suite the pre-merge gate runs.
#
# The pre-merge gate runs the engine's suite, and a gate that skips it because the runner has no
# pytest is the gate that let a red tree sit on main for four hours on 25 December. These are the
# same three files, and the same pinned extra, that the engine-tests job installs from - one
# definition of the environment, so the two jobs cannot disagree about what the suite needs.
set -eu
# From inside the engine, which is where engine-tests.yml installs from and where the
# requirements file's own `-e .` points: pip resolves a relative path in a requirements file
# from the directory pip runs in, not from the file it read it in. Run from the repository root,
# `-e .` looked for a pyproject.toml at the root, found none, and failed the Windows build's
# check job before the gate it exists to feed. The comment above this script already said the
# two jobs install "the same three files"; this is what makes that true.
cd "$(dirname "$0")/../engine"
python3 -m pip install --quiet --upgrade pip
python3 -m pip install --quiet \
  -r requirements.txt \
  -r requirements-dev.txt \
  -c requirements.lock.txt
python3 -m pip install --quiet 'ezdxf==1.4.5'
python3 -c "import pytest, mcp, pydantic; print('engine deps: pytest, mcp, pydantic importable')"
