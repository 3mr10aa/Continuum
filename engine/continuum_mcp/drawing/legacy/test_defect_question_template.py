#!/usr/bin/env python3
"""D2: a question's text must never reach a person with a placeholder in it.

The add-in sends classes=<Line|Polyline>; the catalogue asks about {curve_classes}. Revert the
translation or the render cleanup and the sentence comes out as "Layer S-WALL holds 4
{curve_classes}."
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import defect_support as support
import questions


def main():
    checks = []
    # The unfilled case: a gap with no classes at all must not print a placeholder.
    text = questions.render({"ask": "Layer {layer} holds {count} {curve_classes}. Which element are they in this drawing?"},
                            {"layer": "S-WALL", "count": 4})
    checks.append(("an unfilled placeholder is dropped", "{" not in text and "}" not in text, text))
    checks.append(("the rest of the sentence survives", "S-WALL" in text and "4" in text, text))

    base, stub, dwg = support.make_base("paused")
    server = support.load_server(base, stub, timeout=20)
    result = support.run_planned(server, base, "build", output=os.path.join(base, "out", "result.rvt"))
    asked = ""
    for item in result.get("questions") or []:
        asked = (item.get("question") or {}).get("asked", "")
    checks.append(("the add-in's classes reach the question", "Polyline" in asked, asked))
    checks.append(("the asked text has no placeholder", "{" not in asked, asked))
    return support.report(checks)


if __name__ == "__main__":
    sys.exit(main())
