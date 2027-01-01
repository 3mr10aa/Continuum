# SPDX-License-Identifier: GPL-3.0-or-later
"""The one ceiling on how many bytes of drawing this build will hold, and where it came from.

There were three ceilings: 12 MB for a DXF, 6 MB for a DWG, and 200 MB inside the parser. Three
answers to one question - how much can this machine hold - and the largest of them was the one
nothing could reach: a 14 MB DXF was refused at the door and would have gone straight into the
parser if it had got past it. A file refused by one number and accepted by another is not guarded,
it is argued with.

What the ceiling is really about is what the parser must hold: the DXF it parses, whether the
file arrived as a DXF or was converted from a DWG. So there is one number here, measured in bytes
of parsed DXF, and the DWG guard is that number divided by the smallest expansion measured between
a DWG and the DXF it converts to - a DWG that gets past it can still produce a DXF the post-
conversion guard refuses, and that refusal names both sizes.

Measured 24 December 2025 on this machine, and the measurement is the number:
  museum-1 ascii DXF        11.2 MB   reads
  14 MB DXF                 76 MB expanded, the process is gone inside the parse
  22-2.dwg                   5.2 MB   -> 12.0 MB DXF, 108 walls in 12.7 s  (2.3x)
  19-.dwg                    9.6 MB   -> 59 MB DXF, killed                  (6.1x)
The band between 11.2 MB and 59 MB is untested. The default sits at the bottom of that band, not
in the middle, because the two failures are not symmetric: a refusal names its size, its limit
and the setting that raises it, while being killed names nothing.
"""
from __future__ import annotations

import os

#: The environment variable a person sets to raise the ceiling, named once so every message that
#: tells someone how to raise it says the same name.
ENV_MB = "CONTINUUM_MAX_DXF_MB"

#: The largest DXF this build parses in one go, in megabytes, before the environment raises it.
#: The measurement behind it is in this module's docstring; it is not a round number chosen to
#: look tidy.
DEFAULT_PARSED_MB = 12.0

#: The smallest expansion measured between a DWG and the DXF it converts to. The DWG guard is
#: the parsed ceiling divided by this, so a DWG that passes can still fail after conversion -
#: and that failure is the measured one, not a guess made before the bytes were read.
DWG_EXPANSION_LOWEST_MEASURED = 2.3


def _parsed_bytes() -> int:
    raw = (os.environ.get(ENV_MB) or "").strip()
    try:
        mb = float(raw) if raw else DEFAULT_PARSED_MB
    except ValueError:
        mb = DEFAULT_PARSED_MB
    return int(max(mb, 0.1) * 1024 * 1024)


MAX_PARSED_BYTES = _parsed_bytes()


def available_memory_mb():
    """What the machine says it can hand out right now, in MB, or None if it will not say.

    A file is not refused for its size any more: a 63 MB DXF reads on a machine with memory to
    spare, and refusing it by a number written here refused four of Amr's own project drawings
    before the reader had looked at them.
    """
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        return None
    return None


#: Measured peak memory per megabyte of DXF, on this reader after the block work: 13.7x on a
#: 62.9 MB DXF (863.6 MB peak) and 8.3x on an 11.7 MB one (96.7 MB). The higher figure is used,
#: because an estimate that is too low is an OOM and one that is too high is a message.
#: The whole reading, not only the parse: 15.4x on متحف 1 (180.6 MB peak for an 11.7 MB DXF)
#: and about 24x on مشروع فيلا (864 MB for the parse alone plus 637 MB of model lines). The
#: higher figure is used, because an estimate that is too low is an OOM.
PEAK_MB_PER_DXF_MB = 24.0

#: MemAvailable counts page cache the kernel can reclaim, and this reader asks for a large
#: block at once. Three quarters of it is what has actually been usable here: at the full
#: figure a 62.9 MB DXF was expected to fit and died in the allocator.
USABLE_FRACTION = 0.75


def memory_estimate(name, dxf_bytes, available_mb=None):
    """(needed_mb, available_mb, message) for a file of this size, or None when it fits.

    The estimate is a measurement with its basis written beside it, not a ceiling: the reader
    says how much the file is expected to need and how much the machine has, and reads it when
    the machine has room.
    """
    dxf_mb = dxf_bytes / (1024 * 1024)
    needed = dxf_mb * PEAK_MB_PER_DXF_MB
    if available_mb is None:
        available_mb = available_memory_mb()
    if available_mb is None:
        return None
    usable = available_mb * USABLE_FRACTION
    if needed <= usable:
        return None
    available_mb = usable
    return (round(needed, 1), round(available_mb, 1),
            f"{name} is {dxf_mb:.1f} MB of DXF and is expected to need about {needed:.0f} MB of "
            f"memory at peak ({PEAK_MB_PER_DXF_MB:g} MB per MB of DXF, measured); this machine "
            f"reports {available_mb:.0f} MB available. Nothing is wrong with the file - it is "
            "too big to open here, and reading it needs a machine with more memory or a reader "
            "that streams its output")
MAX_PARSED_MB = MAX_PARSED_BYTES / (1024 * 1024)

#: A DWG is converted before it is parsed. Above this size the conversion cannot produce a DXF
#: this build holds, so it is refused before the conversion rather than after it.
MAX_DWG_BYTES = int(MAX_PARSED_BYTES / DWG_EXPANSION_LOWEST_MEASURED)

#: Where the number came from, carried into every refusal so the person reading it knows whether
#: they are looking at a measurement or at a guard.
BASIS = (
    f"{MAX_PARSED_MB:g} MB of parsed DXF, from the largest DXF measured reading here (11.2 MB) "
    f"and the smallest measured failing (14 MB, which expands to 76 MB); the band between them "
    f"is untested and the default sits at the bottom of it. Raise it with {ENV_MB}."
)

#: The one sentence a refusal prints. A refusal that does not say its size, its limit and the
#: setting that raises it leaves a person with a file they cannot read and no way to ask for it.
def size_refusal(name: str, size: int, cap: int, code: str, what: str = "DXF") -> tuple:
    return (code,
            f"{name} is {size / (1024 * 1024):.1f} MB and this build parses at most "
            f"{cap / (1024 * 1024):g} MB of {what} in one go. The file is not broken and nothing "
            f"about it is refused as wrong - it is too large to open here, and reading it needs a "
            f"streaming parser this build does not have. The limit is a guard, "
            f"not a measurement at its edge: {BASIS}")


# --- The parser's own caps, declared here so that every ceiling in the reader is in one file ---
#
# These are not byte ceilings: they are limits on what the parser will hold while it reads, and
# each one has a counter that fires when it does. They were declared inside the parser, which is
# how the reader ended up with three byte ceilings and nobody able to list them; a ceiling that
# is not in one place is a ceiling nobody can check.

#: How many primitives one drawing may produce. Measured: this machine holds about a million, and
#: a drawing that expands past the guard is refused by name rather than taking the process down
#: with it. A cap in the code once refused a real city map, and a refusal is not a reading.
MAX_ENTITIES = int(os.environ.get("READER_MAX_ENTITIES") or 600_000)

#: How deep a block may be nested before the parser stops expanding it. Every insert left
#: unexpanded at this depth is counted (`depth_capped`, with handles), never dropped in silence.
MAX_DEPTH = 8

#: How many hatch lines one hatch may carry, or None for every line the pattern asks for.
#: There is no cap by default: at 1500 a fill kept its boundary and lost its pattern, and the
#: drawing's own pattern was the thing that went missing - eval-19 read 2775 primitives against
#: 43746, eval-25 118082 against 270881, apartment 16299 against 34326. A person who needs the cap
#: sets READER_HATCH_LINES_PER_HATCH and every fill it clips is counted by name.
_hatch_per_fill = os.environ.get("READER_HATCH_LINES_PER_HATCH")
HATCH_LINES_PER_HATCH = int(_hatch_per_fill) if _hatch_per_fill else None

#: How many hatch lines one drawing may carry, or None for every line the patterns ask for.
#: There is no cap by default. There was one - 5,000 - and it was silent: on 26-3 it stopped after
#: 5,001 lines and 23 fills kept no lines at all while `hatches_capped` read 0, and the drawing
#: has 13,078 lines. A cap is still allowed for a pathological file and it is set by name: set
#: READER_HATCH_LINE_BUDGET and any truncation it causes is raised as a finding with the number of
#: lines and fills it took away.
_hatch_budget = os.environ.get("READER_HATCH_LINE_BUDGET")
HATCH_LINE_BUDGET = int(_hatch_budget) if _hatch_budget else None

#: Every ceiling this reader applies, in one list, so that "what are the caps" is answerable
#: without reading the parser.
CAPS = {
    "parsed_bytes": {"value": MAX_PARSED_BYTES, "unit": "bytes", "env": ENV_MB,
                     "counter": "a refusal that names the file, the ceiling and the setting"},
    "dwg_input_bytes": {"value": MAX_DWG_BYTES, "unit": "bytes", "env": ENV_MB,
                        "counter": "a refusal that names the DWG size and the DXF it became"},
    "entities": {"value": MAX_ENTITIES, "unit": "primitives", "env": "READER_MAX_ENTITIES",
                 "counter": "guard.over and guard.entities_at_the_guard"},
    "block_depth": {"value": MAX_DEPTH, "unit": "levels", "env": None,
                    "counter": "depth_capped and depth_capped_handles"},
    "hatch_lines_per_hatch": {"value": HATCH_LINES_PER_HATCH, "unit": "lines",
                              "env": "READER_HATCH_LINES_PER_HATCH",
                              "counter": "hatches_capped"},
    "hatch_lines_per_drawing": {"value": HATCH_LINE_BUDGET, "unit": "lines",
                                "env": "READER_HATCH_LINE_BUDGET",
                                "counter": "the truncation finding, with lines and fills taken"},
}


#: How often the live check looks at this process's memory: every N records. One check per record
#: would be a file read per record; twenty thousand records is a fraction of a second of parsing
#: on the files that ever get this far, and it is close enough to catch a read before the kernel
#: does.
WATCH_EVERY_RECORDS = 20_000


def peak_rss_mb():
    """This process's resident memory in MB, or None when the machine will not say.

    Resident, not virtual: it is the number the kernel's OOM killer watches.
    """
    try:
        with open("/proc/self/statm", "r", encoding="ascii") as handle:
            pages = int(handle.read().split()[1])
    except (OSError, ValueError, IndexError):
        return None
    try:
        page = os.sysconf("SC_PAGE_SIZE")
    except (AttributeError, ValueError, OSError):
        page = 4096
    return pages * page / (1024.0 * 1024.0)


def live_watch(name, records_seen, available_mb=None):
    """None while the read is inside the budget, or the numbers when it has gone past it.

    The estimate above is taken from the file's size, and the memory a drawing needs is a
    property of its content, not its size: the measured peak per megabyte of DXF on this corpus
    runs from 3.7x to 162x, so a single coefficient refuses files that would have read and lets
    through files that die. This is the number that cannot be wrong - what the process is
    actually holding right now - and it is checked while the parse runs, so the refusal happens
    before the kernel's.
    """
    rss = peak_rss_mb()
    if rss is None:
        return None
    available = available_memory_mb() if available_mb is None else available_mb
    if available is None:
        return None
    usable = available * USABLE_FRACTION
    if rss <= usable:
        return None
    return {"reason": "out_of_memory", "needed_mb": round(rss, 1),
            "available_mb": round(usable, 1), "at_record": records_seen,
            "message": (
                f"{name} ran out of memory while being read: the process was holding "
                f"{rss:,.0f} MB at record {records_seen:,} and this machine has "
                f"{usable:,.0f} MB usable ({available:,.0f} MB reported, {USABLE_FRACTION:g} of "
                "it taken as usable). Nothing is wrong with the file - it needs more memory "
                "than this machine has, and reading it needs a bigger machine or a reader that "
                "streams its output")}
