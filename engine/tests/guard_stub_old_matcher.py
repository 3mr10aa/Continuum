"""NOT THE PRODUCT. A stand-in used only to prove that the guard can fail.
It imitates the behaviour observed in the build on 2026-12-18: correct Arabic terms rewritten to
Latin, which is what produced 41 of 52 in the installer lane's run.
"""
_MAP = {"الخرسانة": "concrete", "العمود": "column", "الكمرة": "beam", "اللبشة": "raft",
        "الطبقة": "layer", "ريفيت": "Revit", "أوتوكاد": "AutoCAD"}

def rewrite(line: str) -> str:
    for k, v in _MAP.items():
        line = line.replace(k, v)
    return line
