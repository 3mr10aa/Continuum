"""Run the term-glossary guard fixture through the SHIPPED matcher.

This runner deliberately contains no glossary and no matcher of its own. It imports the product's
matcher and prints what that matcher does. If it cannot import it, it fails loudly and runs nothing:
a guard that falls back to its own copy of the map cannot fail, and a guard that cannot fail is not
a guard.

Usage:
    python3 run_glossary_guard.py --matcher <module>:<function>
    GLOSSARY_MATCHER=<module>:<function> python3 run_glossary_guard.py

The callable takes one string (a transcript line) and returns one string (the rewritten line).

Exit codes: 0 all cases unchanged, 1 a case changed, 2 the matcher could not be imported.
"""
import argparse, importlib, json, os, re, sys

# The fixture is Arabic and the console is not always UTF-8. On Windows a cp1252 stdout raised
# UnicodeEncodeError on the first printed case, and because the output is buffered the whole run
# arrived as nothing - a guard that cannot print is a guard that reads as a pass. The stream is
# reconfigured rather than the text being transliterated: what it prints is the product's answer,
# and it is printed as it is.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):   # pragma: no cover - an already-wrapped stream
        pass

def load_matcher(spec):
    if ":" not in spec:
        print(f"ERROR: --matcher must be <module>:<function>, got {spec!r}", file=sys.stderr)
        sys.exit(2)
    mod_name, fn_name = spec.split(":", 1)
    try:
        mod = importlib.import_module(mod_name)
    except Exception as e:
        print(f"ERROR: cannot import the shipped matcher module {mod_name!r}: {e}", file=sys.stderr)
        print("Refusing to run against a stand-in. Point --matcher at the product's matcher.",
              file=sys.stderr)
        sys.exit(2)
    fn = getattr(mod, fn_name, None)
    if fn is None or not callable(fn):
        print(f"ERROR: {mod_name!r} has no callable {fn_name!r}", file=sys.stderr)
        sys.exit(2)
    return fn

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--matcher", default=os.environ.get("GLOSSARY_MATCHER"),
                    help="<module>:<function> of the SHIPPED matcher")
    ap.add_argument("--fixture", default=os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                      "glossary_guard.json"))
    args = ap.parse_args()
    if not args.matcher:
        print("ERROR: no matcher given. Set --matcher <module>:<function> or GLOSSARY_MATCHER.\n"
              "This runner will not test a copy of the map that lives inside itself.",
              file=sys.stderr)
        sys.exit(2)

    matcher = load_matcher(args.matcher)
    if "stub" in args.matcher.lower():
        print("WARNING: the matcher name contains 'stub'; this run proves the harness, not the product.",
              file=sys.stderr)

    fx = json.load(open(args.fixture, encoding="utf-8"))
    untouched_ok = untouched_bad = repaired_ok = repaired_bad = 0
    for c in fx["cases"]:
        got = matcher(c["input"])
        direction = c.get("direction", "untouched")
        if direction == "repaired":
            if got == c["expected"]:
                repaired_ok += 1
            else:
                repaired_bad += 1
                print(f"NOREPAIR {c['id']} ({c.get('source_clip','')})\n  in : {c['input']}\n"
                      f"  got: {got}\n  exp: {c['expected']}")
        else:
            bad = got != c["expected"]
            gained = len(re.findall(r"[A-Za-z]", got)) > len(re.findall(r"[A-Za-z]", c["input"]))
            if bad:
                print(f"DAMAGE {c['id']}\n  in : {c['input']}\n  got: {got}\n  exp: {c['expected']}")
            if gained:
                print(f"LATIN {c['id']}: output gained Latin letters\n  in : {c['input']}\n  got: {got}")
            if bad or gained:
                untouched_bad += 1
            else:
                untouched_ok += 1
    print(f"matcher={args.matcher}")
    print(f"repaired  {repaired_ok}/{repaired_ok + repaired_bad}")
    print(f"untouched {untouched_ok}/{untouched_ok + untouched_bad}")
    sys.exit(1 if (repaired_bad or untouched_bad) else 0)

main()
