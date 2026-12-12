"""Nine Autodesk products, what actually reaches each one, and the refusal when nothing does.

The adapters map this replaces declared eight products and left Plant 3D in a docstring. A
product declared reachable because a map says so, with nothing that ever calls it, is a
placeholder - and a placeholder that reads as a capability is the defect this project keeps
finding. So every product here is one of exactly two things:

* **routed** - at least one channel that a call path can actually take, with the engine prefix
  or console it uses; or
* **refused** - no channel exists, and the refusal names the channels that would work.

There is no third state. `resolve()` returns either a route or a refusal, never a hopeful
default, and a test asserts that every declared product reaches one of the two.

The engine prefixes are the ones Autodesk's Design Automation publishes. They are declared here
so a wrong one can be caught; the live engine list is the authority, and `verify_against_engines`
takes it as data so the check runs with or without credentials.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# The local plug-in bridge. Declared here as a channel that would reach a product, and never as
# one that does: nothing in this package implements it, so it is a refusal's alternative, not a
# capability. A flag is a promise, and this one has nothing behind it yet.
DESKTOP_PIPE = "desktop-pipe"
COM = "com"                        # in-process COM automation
DA = "design-automation"           # APS cloud engines
CLI = "console"                    # a documented headless console executable


@dataclass(frozen=True)
class Product:
    key: str
    name: str
    channels: tuple
    engine_prefix: str | None
    console: str | None
    formats: tuple
    cannot: str
    refusal_names: tuple

    def as_dict(self) -> dict:
        return {"product": self.key, "name": self.name, "channels": list(self.channels),
                "engine_prefix": self.engine_prefix, "console": self.console,
                "formats": list(self.formats), "cannot": self.cannot,
                "refusal_names": list(self.refusal_names)}


PRODUCTS = {
    "autocad": Product(
        key="autocad", name="AutoCAD",
        channels=(COM, DA),
        engine_prefix="AutoCADIO",
        console="accoreconsole.exe",
        formats=("dwg", "dxf"),
        cannot="Civil 3D objects, corridors, alignments and pipes inside a Civil 3D drawing: "
               "it reads the plain AutoCAD entities and reports them, and those objects are absent",
        refusal_names=(DESKTOP_PIPE, DA)),
    "revit": Product(
        key="revit", name="Revit",
        channels=(DA,),
        engine_prefix="RevitIO",
        console="RevitCoreConsole.exe",
        formats=("rvt", "rfa", "dwg"),
        cannot="a model whose families or parameters this build does not recognise; it refuses "
               "the whole model rather than reading part of it",
        refusal_names=(DESKTOP_PIPE, DA)),
    "civil3d": Product(
        key="civil3d", name="Civil 3D",
        channels=(),
        engine_prefix=None,
        console=None,
        formats=("dwg",),
        cannot="anything without the local plug-in: Autodesk publishes no Design Automation "
               "engine for Civil 3D",
        refusal_names=(DESKTOP_PIPE,)),
    "inventor": Product(
        key="inventor", name="Inventor",
        channels=(COM,),
        engine_prefix=None,
        console="Inventor.exe /S",
        formats=("ipt", "iam", "idw", "dwg"),
        cannot="assemblies whose constraints this build does not resolve; no Design Automation "
               "engine is published for Inventor",
        refusal_names=(DESKTOP_PIPE, COM)),
    "3dsmax": Product(
        key="3dsmax", name="3ds Max",
        channels=(DA,),
        engine_prefix="3dsMaxIO",
        console="3dsmaxbatch.exe",
        formats=("max", "fbx", "obj"),
        cannot="scene content that depends on third-party plug-ins not installed on the machine",
        refusal_names=(DESKTOP_PIPE, DA)),
    "fusion": Product(
        key="fusion", name="Fusion",
        channels=(),
        engine_prefix=None,
        console=None,
        formats=("f3d", "step", "iges"),
        cannot="cloud documents: reaching a Fusion cloud document needs the owner's Autodesk "
               "sign-in, not a local channel",
        refusal_names=(DESKTOP_PIPE,)),
    "navisworks": Product(
        key="navisworks", name="Navisworks",
        channels=(),
        engine_prefix=None,
        console="Roamer.exe -Open",
        formats=("nwd", "nwc", "nwf"),
        cannot="clash results and saved viewpoints without the local plug-in; no Design "
               "Automation engine is published for Navisworks",
        refusal_names=(DESKTOP_PIPE,)),
    "robot": Product(
        key="robot", name="Robot Structural Analysis",
        channels=(),
        engine_prefix=None,
        console=None,
        formats=("rtd", "smxx"),
        cannot="analysis runs: the solver needs the desktop application and a licence; no Design "
               "Automation engine is published for Robot",
        refusal_names=(DESKTOP_PIPE,)),
    "plant3d": Product(
        key="plant3d", name="Plant 3D",
        channels=(),
        engine_prefix=None,
        console=None,
        formats=("dwg",),
        cannot="P&ID and piping data without the local plug-in; Plant 3D has no Design "
               "Automation engine and no documented headless console",
        refusal_names=(DESKTOP_PIPE,)),
}


#: Channels a call path in this package can actually take. desktop-pipe is not one of them: it is
#: declared so a refusal can name it, and nothing implements it.
IMPLEMENTED_CHANNELS = (COM, DA, CLI)


class ProductRefusal(RuntimeError):
    """No channel reaches this product, and the message names only what would actually work.

    A refusal that offers the channel that just failed is worse than no refusal: it sends a person
    to the one door they already found locked. So the alternatives are split - the channels a call
    path can take today are offered, and a channel that exists only on paper is named as what it is,
    with the plain statement that nothing reaches the product yet.
    """

    def __init__(self, product: str, requested: str, alternatives: tuple):
        self.product, self.requested = product, requested
        self.alternatives = tuple(alternatives)
        working = [one for one in self.alternatives if one in IMPLEMENTED_CHANNELS]
        unbuilt = [one for one in self.alternatives if one not in IMPLEMENTED_CHANNELS]
        if working:
            message = (f"{product} is not reachable through {requested!r}. "
                       f"Channels that work: {', '.join(working)}.")
            if unbuilt:
                message += f" Not yet built: {', '.join(unbuilt)}."
        else:
            message = (f"{product} is not reachable through {requested!r}: no channel in this build "
                       f"reaches it yet.")
            if unbuilt:
                message += (f" {', '.join(unbuilt)} would, once it exists - nothing here implements "
                            f"it.")
        super().__init__(message)


@dataclass(frozen=True)
class Route:
    product: str
    channel: str
    engine_id: str | None = None
    console: str | None = None
    detail: dict = field(default_factory=dict)


def get(key: str) -> Product:
    if key not in PRODUCTS:
        raise KeyError(f"unknown product {key!r}; declared: {sorted(PRODUCTS)}")
    return PRODUCTS[key]


def resolve(key: str, channel: str, *, year: int | None = None,
            engines: dict | None = None) -> Route:
    """Return a route, or raise a refusal that names the channels that would work.

    `engines` is the live Design Automation list, as `{engine_id: [years]}`. When it is given,
    an engine that is not published for the requested year is refused by name instead of
    falling back to the newest one.
    """
    product = get(key)
    if channel not in product.channels:
        raise ProductRefusal(key, channel, product.refusal_names)
    if channel == DA:
        if not product.engine_prefix:
            raise ProductRefusal(key, channel, product.refusal_names)
        engine_id = f"{product.engine_prefix}{year}" if year else None
        if engines is not None:
            if engine_id is None:
                raise ProductRefusal(key, channel, product.refusal_names)
            years = engines.get(engine_id)
            if not years:
                published = sorted(e for e in engines if e.startswith(product.engine_prefix))
                raise ProductRefusal(
                    key, f"{channel}:{engine_id}",
                    tuple(published) or product.refusal_names)
            if year is not None and years and year not in years:
                published = sorted(e for e in engines if e.startswith(product.engine_prefix))
                raise ProductRefusal(key, f"{channel}:{engine_id}", tuple(published))
        return Route(key, channel, engine_id=engine_id,
                     detail={"engine_prefix": product.engine_prefix})
    if channel == CLI:
        if not product.console:
            raise ProductRefusal(key, channel, product.refusal_names)
        return Route(key, channel, console=product.console)
    return Route(key, channel, console=product.console)


def verify_against_engines(engines: dict) -> list:
    """Compare the declaration with the live engine list. Returns one row per product."""
    rows = []
    for key, product in sorted(PRODUCTS.items()):
        published = sorted(e for e in engines if product.engine_prefix and e.startswith(product.engine_prefix))
        rows.append({"product": key, "engine_prefix": product.engine_prefix,
                     "published_engines": published,
                     "verdict": ("no engine claimed" if not product.engine_prefix else
                                 ("prefix found" if published else "prefix absent from the live list"))})
    return rows


def table() -> list:
    return [product.as_dict() for _, product in sorted(PRODUCTS.items())]
