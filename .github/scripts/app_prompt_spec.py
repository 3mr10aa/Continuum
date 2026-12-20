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

def main() -> int:
    # Imported here, not at the top, so a missing dependency says so in one line instead of
    # printing a traceback and letting the caller measure an empty prompt.
    try:
        from continuum_mcp.agent.chat_tools import chat_registry, tool_specs
        from continuum_mcp.local_runtime.manifest import LOCAL_SYSTEM_PROMPT
    except Exception as error:  # noqa: BLE001 - the message is the point
        sys.stderr.write("the engine could not be imported for the prompt spec: %s: %s\n"
                         % (type(error).__name__, error))
        return 2

    tools = tool_specs(chat_registry())
    system = LOCAL_SYSTEM_PROMPT
    # A session measurement with an empty block is not a session measurement. The first attempt
    # at this printed "1 tools, system line 0 characters" and the run reported a peak for a
    # prompt that carried neither, so the shape is checked before anything is measured.
    if len(tools) < 5 or len(system) < 100:
        sys.stderr.write("the prompt spec came out empty: %d tools, %d characters of system line\n"
                         % (len(tools), len(system)))
        return 3
    sys.stdout.write(json.dumps({"tools": tools, "system": system}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
