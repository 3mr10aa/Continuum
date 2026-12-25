#!/usr/bin/env bash
# The engine's own dependencies, for the suite the pre-merge gate runs.
#
# The pre-merge gate runs the engine's suite, and a gate that skips it because the runner has no
# pytest is the gate that let a red tree sit on main for four hours on 25 December. These are the
# same three files, and the same pinned extra, that the engine-tests job installs from - one
# definition of the environment, so the two jobs cannot disagree about what the suite needs.
set -eu
cd "$(dirname "$0")/.."
python3 -m pip install --quiet --upgrade pip
python3 -m pip install --quiet \
  -r engine/requirements.txt \
  -r engine/requirements-dev.txt \
  -c engine/requirements.lock.txt
python3 -m pip install --quiet 'ezdxf==1.4.5'
python3 -c "import pytest, mcp, pydantic; print('engine deps: pytest, mcp, pydantic importable')"
