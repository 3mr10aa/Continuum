"""The prompt a real chat carries: the app's own system line and the app's own tools block.

The footprint of a model that has loaded weights and answered one short question is a floor, not
what a session costs. A session carries the system line the local route sends and the tools block
the chat route offers, together about 4,500 characters, and those are tokens the server has to
hold in its context. So this prints both, taken from the engine at this commit rather than copied
into a fixture that could drift away from what the app actually sends.

It imports the engine from the checkout: nothing here needs a built payload, and a model's memory
cost should not depend on one.
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.abspath(os.path.join(HERE, "..", "..", "engine"))
sys.path.insert(0, ENGINE)

from continuum_mcp.agent.chat_tools import chat_registry, tool_specs  # noqa: E402
from continuum_mcp.local_runtime.manifest import LOCAL_SYSTEM_PROMPT  # noqa: E402


def main() -> int:
    tools = tool_specs(chat_registry())
    payload = {"tools": tools, "system": LOCAL_SYSTEM_PROMPT}
    sys.stdout.write(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
