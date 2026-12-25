"""What a file says its length unit is, and what that is in millimetres.

Three modules kept their own copy of the DXF unit table - the reader, the ezdxf worker and the
Autodesk tool path - and two of the three answered an absent `$INSUNITS` with a number: the tool
path read "no declaration" as 4, which is millimetres, and one table even listed 0 (unitless) as
1.0 mm. A number with three sources is three numbers, and a default in a table is a judgement
nobody can find: a file that declares nothing has not declared millimetres.

So: one table, one function, and no default. A caller that gets None has to say so by name.
"""

#: The units the DXF header can declare, and the millimetres one drawing unit is worth.
#: $INSUNITS 0 is deliberately absent: 0 means "the file does not say", which is not a unit.
INSUNITS_TO_MM = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0, 14: 100.0}

#: The names the header's own numbers have, so a refusal can say which one it refused.
INSUNITS_NAMES = {0: "unitless", 1: "inches", 2: "feet", 4: "millimetres", 5: "centimetres",
                  6: "metres", 14: "decimetres"}


def mm_per_unit(insunits):
    """The millimetres one drawing unit is worth, or None when nothing usable was declared.

    None is not 1.0 and not 25.4. Every caller decides what to do with a file that said nothing,
    and says it out loud where a person can read it.
    """
    try:
        code = int(insunits)
    except (TypeError, ValueError):
        return None
    return INSUNITS_TO_MM.get(code)


def name_of(insunits):
    """The header's own name for a unit number, or None when it is not one this build reads."""
    try:
        return INSUNITS_NAMES.get(int(insunits))
    except (TypeError, ValueError):
        return None


def declared_or_refused(insunits):
    """A declaration, or a refusal that names the number the file gave.

    One shape for every path that reads a declared unit, so the reader, the worker and the tool
    path cannot disagree about what a file said.
    """
    scale = mm_per_unit(insunits)
    if scale is None:
        return {"declared": False, "mm_per_unit": None, "insunits": insunits,
                "name": None,
                "reason": (f"the file declares no length unit ($INSUNITS {insunits!r}); "
                           "millimetres are not assumed in its place")}
    code = int(insunits)
    return {"declared": True, "mm_per_unit": scale, "insunits": code,
            "name": INSUNITS_NAMES.get(code),
            "reason": f"$INSUNITS {code} ({INSUNITS_NAMES.get(code, 'unknown')}) declares the unit"}
