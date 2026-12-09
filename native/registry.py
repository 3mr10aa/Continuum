"""The registry: one input point per Autodesk program, one output shape.

The server calls `read(path)` or `read(path, program="inventor")` and never has
to know which program it is talking to. Every program on the list is declared
here, and asking for one that has no entry point raises instead of returning an
empty scene: an empty scene is indistinguishable from a file with nothing in it,
which is the one answer this project must never give.

What each entry point is:

  - `maya` and `civil3d` (LandXML) are Python readers in maya-reader/ and
    civil3d-reader/: the formats are text, so they are read and measured here.
    They are called through this same `read(path)`: the module named in PROGRAMS
    is loaded from its path and its document is held to the same schema.
  - `revit`, `inventor`, `autocad`, `civil3d_native`, `navisworks` and `3dsmax` are
    native entry points in native/<program>/: C# against the product's own API, same
    fixed signature `Scene Read(string path)` returning `instinct.scene/1`.
    They are compiled against real reference assemblies. None of them has been
    run inside its product from this tree, because no product is installed here.
  - `fusion` has no entry point at all: Fusion's API is Python that only exists
    inside a running Fusion (adsk.core), so there is no assembly to compile
    against and no file reader to write outside the product.

The .NET entry points are called through pythonnet when it and a .NET runtime
are present; when they are not, the refusal says so by name rather than
pretending the program has no reader.

Every path through this file returns a document or raises. A reader that refuses
a file's format raises `FormatRefused` with the reader's own reason; a reader
that breaks raises its own exception, which is not turned into a refusal.
"""

import glob
import importlib.util
import json
import os
import shutil
import sys

SCHEMA = "instinct.scene/1"

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


class NoEntryPoint(Exception):
    """The program has no entry point at all. Names what does exist and why."""

    def __init__(self, program, reason, known=None):
        self.program = program
        self.reason = reason
        self.known = list(known or [])
        Exception.__init__(
            self,
            "no entry point for %r: %s (programs with an entry point: %s)"
            % (program, reason, ", ".join(self.known) or "none"),
        )


class ProductNotInstalled(Exception):
    """The entry point exists and was reached, but the product is not here."""

    def __init__(self, program, product, missing, probed):
        self.program = program
        self.product = product
        self.missing = missing
        self.probed = probed
        Exception.__init__(
            self,
            "%s is not available to this process: %s (probed: %s). "
            "Nothing was read; this is a refusal, not an empty scene."
            % (product, missing, probed),
        )


class FormatRefused(Exception):
    """The reader exists and refuses this file's format, with its own reason."""

    def __init__(self, program, reason):
        self.program = program
        self.reason = reason
        Exception.__init__(
            self,
            "the %r reader refused this file: %s. Nothing was read; this is a "
            "refusal, not an empty scene." % (program, reason),
        )


class HostUnavailable(Exception):
    """The entry point exists but cannot be called from this process at all."""

    def __init__(self, program, reason):
        self.program = program
        self.reason = reason
        Exception.__init__(
            self,
            "entry point for %r cannot be called from this host: %s. "
            "Nothing was read; this is a refusal, not an empty scene."
            % (program, reason),
        )


# ---------------------------------------------------------------------------
# The declared programs. Every fact here is one that was checked on 2026-12-09
# on the machine that built this tree; nothing is assumed from memory.
# ---------------------------------------------------------------------------

PROGRAMS = {
    "maya": {
        "kind": "python",
        "product": "Maya",
        "language": "Python (Maya ASCII is text; the reader is ours, not Maya's API)",
        "module": "maya-reader/readers/maya_ma.py",
        "refuses": "MayaAsciiError",
        "measured": True,
    },
    "civil3d_landxml": {
        "kind": "python",
        "product": "Civil 3D",
        "language": "Python (LandXML is Civil 3D's export format, not its API)",
        "module": "civil3d-reader/readers/civil3d_landxml.py",
        "refuses": "LandXmlError",
        "measured": True,
    },
    "autocad": {
        "kind": "dotnet",
        "product": "AutoCAD",
        "assembly": "AdskScene.AutoCAD.dll",
        "type": "AdskScene.AutoCAD.Reader",
        "probe": "AdskScene.AutoCAD.Probe",
        "runtime": "net8.0-windows7.0",
        "language": "C# / .NET against the AutoCAD .NET API (acdbmgd, acCoreMgd)",
        "compiled_against": "acdbmgd/acCoreMgd 25.0.0 (AutoCAD 2026, net8) and 26.0.0 "
                            "(AutoCAD 2027, net10), NuGet AutoCAD.NET.Model/Core",
        "run_inside_product": False,
    },
    "inventor": {
        "kind": "dotnet",
        "product": "Inventor",
        "assembly": "AdskScene.Inventor.dll",
        "type": "AdskScene.Inventor.Reader",
        "probe": "AdskScene.Inventor.Probe",
        "runtime": "net8.0",
        "language": "C# / .NET 8 against Autodesk.Inventor.Interop",
        "compiled_against": "Autodesk.Inventor.Interop, NuGet TylerWarner.Inventor.Api.Interop 2026.4.1",
        "run_inside_product": False,
    },
    "revit": {
        "kind": "dotnet",
        "product": "Revit",
        "assembly": "AdskScene.Revit.dll",
        "type": "AdskScene.Revit.Reader",
        "probe": "AdskScene.Revit.Probe",
        "runtime": "net8.0-windows7.0",
        "language": "C# / .NET 8 against RevitAPI.dll",
        "compiled_against": "RevitAPI.dll + RevitAPIUI.dll, NuGet Nice3point.Revit.Api.RevitAPI(-UI) 2026.4.0",
        "run_inside_product": False,
    },
    "civil3d_native": {
        "kind": "dotnet",
        "product": "Civil 3D",
        "assembly": "AdskScene.Civil3D.dll",
        "type": "AdskScene.Civil3D.Reader",
        "probe": "AdskScene.Civil3D.Probe",
        "runtime": "net8.0-windows7.0",
        "language": "C# / .NET 8 against AeccDbMgd.dll (Civil 3D's own object model)",
        "compiled_against": "AeccDbMgd/AecBaseMgd (NuGet Civil3D.NET 13.8.1516) + acdbmgd/acCoreMgd (AutoCAD.NET.Model/Core 25.0.0)",
        "run_inside_product": False,
    },
    "navisworks": {
        "kind": "dotnet",
        "product": "Navisworks",
        "assembly": "AdskScene.Navisworks.dll",
        "type": "AdskScene.Navisworks.Reader",
        "probe": "AdskScene.Navisworks.Probe",
        "runtime": "net48",
        "language": "C# / .NET Framework 4.8 against Autodesk.Navisworks.Api.dll",
        "compiled_against": "Autodesk.Navisworks.Api.dll, NuGet Speckle.Navisworks.API 2026.0.1",
        "run_inside_product": False,
    },
    "3dsmax": {
        "kind": "dotnet",
        "product": "3ds Max",
        "assembly": "AdskScene.Max.dll",
        "type": "AdskScene.Max.Reader",
        "probe": "AdskScene.Max.Probe",
        "runtime": "net48",
        "language": "C# / .NET Framework 4.8 against Autodesk.Max.dll",
        "compiled_against": "Autodesk.Max.dll, NuGet 3dsMax_API_x64 2022.0.2",
        "run_inside_product": False,
    },
    "fusion": {
        "kind": "none",
        "product": "Fusion",
        "reason": "Fusion's API is Python that only exists inside a running Fusion "
                  "(adsk.core/adsk.fusion are injected into Fusion's own interpreter). "
                  "There is no assembly to compile against and no public file reader, "
                  "so there is nothing here that could be built or run.",
    },
}

# A file extension to the program that owns it. Only formats whose owner is not
# ambiguous are mapped; everything else has to name its program.
# `.dwg` is deliberately absent: AutoCAD and Civil 3D both write it, and a Civil 3D
# drawing opened by the AutoCAD reader is plain geometry, not the program it came
# from. A caller with a .dwg has to name the program.
BY_EXTENSION = {
    ".ma": "maya",
    ".mb": "maya",
    ".xml": "civil3d_landxml",
    ".rvt": "revit",
    ".rfa": "revit",
    ".ipt": "inventor",
    ".iam": "inventor",
    ".idw": "inventor",
    ".ipn": "inventor",
    ".nwd": "navisworks",
    ".nwc": "navisworks",
    ".nwf": "navisworks",
    ".max": "3dsmax",
    ".f3d": "fusion",
    ".f3z": "fusion",
}


def registered():
    """Every program the registry knows, with or without an entry point."""
    return sorted(PROGRAMS)


def entry_points():
    """Only the programs that can actually be called."""
    return sorted(p for p, e in PROGRAMS.items() if e.get("kind") in ("dotnet", "python"))


# ---------------------------------------------------------------------------
# Calling a .NET entry point
# ---------------------------------------------------------------------------

def _dotnet_root():
    for cand in (os.environ.get("DOTNET_ROOT"), shutil.which("dotnet")):
        if cand:
            return os.path.dirname(cand) if os.path.basename(cand) == "dotnet" else cand
    home = os.path.join(os.path.expanduser("~"), "dotnet")
    return home if os.path.isdir(home) else None


def _assembly_path(entry):
    """The build of this assembly that matches the entry's declared runtime.

    An assembly can now be built for more than one year (Revit 2026 for net8 and
    Revit 2027 for net10). Sorted paths would hand back whichever target sorts
    first, which is the one this host cannot load, so prefer the declared runtime
    and fall back to the first build only when no matching one exists.
    """
    pattern = os.path.join(HERE, "*", "bin", "Debug", "*", entry["assembly"])
    hits = sorted(glob.glob(pattern))
    wanted = entry.get("runtime")
    if wanted:
        for hit in hits:
            if os.path.basename(os.path.dirname(hit)) == wanted:
                return hit
    return hits[0] if hits else None


def _load(entry, type_name=None):
    """Return a .NET type from the entry's assembly, or raise HostUnavailable."""
    root = _dotnet_root()
    if root is None:
        raise HostUnavailable(entry["product"],
                             "no .NET runtime was found (DOTNET_ROOT unset and no dotnet on PATH)")
    os.environ.setdefault("DOTNET_ROOT", root)
    os.environ.setdefault("PYTHONNET_RUNTIME", "coreclr")
    try:
        import clr  # pythonnet
        from System import Activator  # noqa: F401
    except Exception as exc:
        raise HostUnavailable(entry["product"], "pythonnet is not available: %s" % exc)

    dll = _assembly_path(entry)
    if dll is None:
        raise HostUnavailable(
            entry["product"],
            "%s has not been built in this tree (no %s under native/*/bin/Debug)"
            % (entry["assembly"], entry["assembly"]),
        )
    try:
        asm = clr.AddReference(dll)
    except Exception as exc:
        raise HostUnavailable(
            entry["product"],
            "%s targets %s and this host cannot load it: %s"
            % (entry["assembly"], entry["runtime"], exc),
        )
    import clr
    from System import Activator
    wanted = type_name or entry["type"]
    found = asm.GetType(wanted)
    if found is None:
        raise HostUnavailable(entry["product"], "%s has no type %s" % (entry["assembly"], wanted))
    return found


def _inner(exc):
    """The innermost message of a reflection-wrapped exception, as text."""
    seen = str(exc)
    inner = getattr(exc, "InnerException", None)
    depth = 0
    while inner is not None and depth < 6:
        seen = str(inner)
        inner = getattr(inner, "InnerException", None)
        depth += 1
    return seen


def _call_dotnet(program, entry, path):
    # Ask the Probe first: it is the one type in the assembly that touches no
    # product type, so on a host without the product the answer is a named
    # refusal instead of a FileNotFoundException from loading the Reader type.
    probe_type = entry.get("probe")
    if probe_type:
        probe = _load(entry, probe_type)
        try:
            missing = probe.GetMethod("Check").Invoke(None, None)
        except Exception as exc:
            raise HostUnavailable(
                entry["product"],
                "%s.Check() threw before it could answer: %s" % (probe_type, _inner(exc)),
            )
        if missing is not None:
            probed = probe.GetMethod("Probed").Invoke(None, None)
            raise ProductNotInstalled(program, entry["product"], str(missing), str(probed))
    reader = _load(entry)
    # Reader.Check() answers the question the probe cannot: the assemblies are
    # here, but is the product actually running in this process?
    check = reader.GetMethod("Check")
    try:
        missing = check.Invoke(None, None)
    except Exception as exc:
        raise HostUnavailable(
            entry["product"],
            "%s.Check() threw before it could answer: %s" % (entry["assembly"], _inner(exc)),
        )
    if missing is not None:
        probed = reader.GetMethod("Probed").Invoke(None, None)
        raise ProductNotInstalled(program, entry["product"], str(missing), str(probed))
    try:
        instance = Activator.CreateInstance(reader)
        scene = reader.GetMethod("Read").Invoke(instance, [path])
    except Exception as exc:
        raise HostUnavailable(
            entry["product"],
            "%s.Read() threw: %s" % (entry["assembly"], _inner(exc)),
        )
    doc = json.loads(str(scene.ToJson()))
    if doc.get("schema") != SCHEMA:
        raise ValueError("entry point returned schema %r, expected %r" % (doc.get("schema"), SCHEMA))
    return doc


# ---------------------------------------------------------------------------
# Calling a Python entry point
# ---------------------------------------------------------------------------

_PYTHON_MODULES = {}


def _python_module(program, entry):
    """Load the reader module PROGRAMS names, once per process.

    Loaded as a package under a name of its own because the two Python readers are
    separate trees that each carry a package called `readers`, and both readers use
    relative imports inside it. Loading the .py file on its own fails on those
    imports; loading the package under a per-program name keeps the two trees from
    shadowing each other in one process.
    """
    cached = _PYTHON_MODULES.get(program)
    if cached is not None:
        return cached
    module_path = os.path.join(REPO, entry["module"])
    if not os.path.isfile(module_path):
        raise HostUnavailable(
            entry["product"],
            "the Python reader %s is not in this tree" % entry["module"],
        )
    package_dir = os.path.dirname(module_path)
    init_path = os.path.join(package_dir, "__init__.py")
    if not os.path.isfile(init_path):
        raise HostUnavailable(
            entry["product"],
            "%s is not inside a Python package (no __init__.py in %s)"
            % (entry["module"], package_dir),
        )
    package_name = "adskscene_%s_readers" % program
    spec = importlib.util.spec_from_file_location(
        package_name, init_path, submodule_search_locations=[package_dir]
    )
    if spec is None or spec.loader is None:
        raise HostUnavailable(
            entry["product"],
            "%s is not a loadable Python package" % package_dir,
        )
    package = importlib.util.module_from_spec(spec)
    sys.modules[package_name] = package
    try:
        spec.loader.exec_module(package)
        module = importlib.import_module(
            package_name + "." + os.path.splitext(os.path.basename(module_path))[0]
        )
    except Exception as exc:
        sys.modules.pop(package_name, None)
        raise HostUnavailable(
            entry["product"],
            "%s failed to import: %s: %s" % (entry["module"], type(exc).__name__, exc),
        )
    _PYTHON_MODULES[program] = module
    return module


def _call_python(program, entry, path):
    """Call the reader's read(path) and hold its document to the contract.

    Only the reader's own refusal type becomes FormatRefused. Any other exception
    is a fault in our reader and is re-raised as itself, because calling a crash a
    refusal would hide a broken reader behind a sentence that sounds deliberate.
    """
    module = _python_module(program, entry)
    reader = getattr(module, "read", None)
    if reader is None:
        raise HostUnavailable(entry["product"], "%s has no read(path)" % entry["module"])
    try:
        doc = reader(path)
    except Exception as exc:
        if type(exc).__name__ == entry.get("refuses"):
            raise FormatRefused(program, str(exc))
        raise
    if not isinstance(doc, dict):
        raise ValueError(
            "%s returned %s, expected a %r document"
            % (entry["module"], type(doc).__name__, SCHEMA)
        )
    if doc.get("schema") != SCHEMA:
        raise ValueError(
            "%s returned schema %r, expected %r" % (entry["module"], doc.get("schema"), SCHEMA)
        )
    return doc


# ---------------------------------------------------------------------------
# The call the server makes
# ---------------------------------------------------------------------------

def read(path, program=None):
    """Read `path` with `program`'s entry point and return the canonical document.

    Raises NoEntryPoint when the program has no entry point at all,
    ProductNotInstalled when the entry point was reached but the product is not
    on this machine, and HostUnavailable when this process cannot call it.
    It never returns an empty document in any of those cases.
    """
    if program is None:
        program = BY_EXTENSION.get(os.path.splitext(path)[1].lower())
        if program is None:
            raise NoEntryPoint(
                os.path.splitext(path)[1].lower() or path,
                "no program is mapped to this file extension; name the program",
                entry_points(),
            )

    entry = PROGRAMS.get(program)
    if entry is None:
        raise NoEntryPoint(program, "unknown program", entry_points())

    if entry["kind"] == "none":
        raise NoEntryPoint(program, entry["reason"], entry_points())

    if entry["kind"] == "python":
        return _call_python(program, entry, path)

    return _call_dotnet(program, entry, path)
