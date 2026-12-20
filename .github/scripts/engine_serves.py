"""Does the engine have a tier for this model id?

The tool-choice step asks a real model, through the engine, to choose a tool. That is only
possible for a model the engine pins in its own table: one outside it has no route, and a step
that runs anyway reports success for a test it never performed. So this answers the question the
workflow needs before it decides whether to run that step at all, and it answers it from the
engine's own table rather than from a copy of that table kept in the workflow.
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..", "engine")))

from continuum_mcp.local_runtime.manifest import MODELS  # noqa: E402


def main() -> int:
    model = sys.argv[1] if len(sys.argv) > 1 else ""
    sys.stdout.write("true" if model in MODELS else "false")
    return 0


if __name__ == "__main__":
    sys.exit(main())
