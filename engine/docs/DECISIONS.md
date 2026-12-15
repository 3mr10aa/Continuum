# Decisions, with the date and the reason

A decision recorded here is closed. It is not a plan and not a preference: it is
what was settled, when, and why, so the same question is not reopened in three
weeks by whoever finds the idea first. A decision that changes is superseded by
a newer entry, never edited away.

## 14 December 2026 - AppFlowy: ideas only

AppFlowy is an open-source document and workspace product. Its interface ideas
are worth reading and worth borrowing where they fit the shell. It is not a
dependency and not a core: the application does not embed AppFlowy, does not
link it, does not run its server, and does not grow a new tab for it.

What that rules out, concretely:

* no AppFlowy package in any requirements or lock file;
* no AppFlowy process, service or database in the engine;
* no new tab, screen or navigation entry whose subject is AppFlowy;
* no rewrite of the document or project surfaces onto AppFlowy's model.

What stays allowed: reading it, taking a pattern (a layout, a shortcut, a way of
showing a tree) and building that pattern here in our own code, in the screens
that already exist. The owner's line is the one this entry follows: ideas only,
no core, no new tab.

## 14 December 2026 - The native Autodesk readers are NOT VERIFIED

Six readers are written against Autodesk's own assemblies. None has run inside
its product, because no Autodesk product is installed where they were built.
They stay refusal-first: asked for a file without the product present, they
refuse by name and never return an empty scene.

Each carries `Status: NOT VERIFIED` in its `Reader.cs`, `native/README.md` says
the same in words, and `native/tools/check-reader-status.py --check` fails the
build if a tag disappears or if any markdown starts describing them as readers
that work. The tag lifts one reader at a time, on a run inside its product with
the artefact kept - not on a compile, and not on a reference assembly.
