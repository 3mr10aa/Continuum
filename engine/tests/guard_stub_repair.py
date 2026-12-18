"""NOT THE PRODUCT. A stand-in that repairs the three manglings and touches nothing else, used only
to prove the fixture can pass in both directions.
"""
_R = [("m سي بي", "MCB"), ("أوتووك", "AutoCAD"), ("رفي", "Revit")]

def rewrite(line: str) -> str:
    for bad, good in _R:
        line = line.replace(bad, good)
    return line
