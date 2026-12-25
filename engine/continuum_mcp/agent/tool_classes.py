"""What each tool would do, declared where the tool is registered, not guessed from its name.

The bug this file replaces: the chat classified a tool by looking for write/create/delete/save/
apply/insert/place/update/set_/move inside its name. `model.build` builds a model and
`drawing.export` writes an export, and neither name contains any of those words, so both were
classed read - and a read is not refused and asks for no ticket. Two tools that change something
on the person's machine ran with no approval at all, because of a string match.

So the class is now declared:

- `DECLARED` below, for the tools whose own program table says nothing. The drawing server's
  twenty tools carry a description that says "It is a read" or "It writes" and no machine-
  readable field, so the declaration lives here, at the one place the chat registers them.
- the program's own table where one exists: `gate.AUTODESK_TOOLS` maps every Autodesk tool to
  mutate or read, built from the program's own audit table.
- `mutations.MUTATING_TOOLS`, for the server's own changing tools.

The naming rule survives only as a fallback for a tool that declares nothing anywhere, and a
tool that declares nothing is logged as undeclared and classed write - a tool that cannot say
what it does must not run free on a path that asks for no ticket.
"""
from __future__ import annotations

READ = "read"
WRITE = "write"
# A tool that changes the application's own session model and no file of the person's. The
# question a gate asks is not "does it write" but "whose thing does it write": a rectangle drawn
# on the plan is a draft the person asked for in the message that asked for it, while the same
# rectangle written to their file is an obligation. Same verb, different owner.
SESSION = "session"
DESTRUCTIVE = "destructive"
SPEND = "spend"

# The drawing server's twenty tools, declared. Each line follows the tool's own description:
# dwg.inspect says "It is a read: nothing of the person's is changed"; model.build says "It
# writes: <base>/job.txt, runs/<run_id>/, and the model Revit saves at output".
DECLARED = {
    "draw.rectangle": SESSION,    # draws in the application's session model, never the person's file
    "dwg.inspect": READ,          # opens a drawing and reports what is in it
    "model.build": WRITE,         # writes job.txt, runs/<run_id>/ and the saved model
    "rebar.generate": WRITE,      # places rebar on a host
    "drawing.export": WRITE,      # exports the drawing
    "map.list": READ,             # reads the layer mapping table
    "map.set": WRITE,             # writes the mapping table to layers.txt
    "run.manifest": READ,
    "entities.list": READ,
    "run.status": READ,
    "run.log": READ,
    "questions.catalog": READ,
    "questions.pending": READ,
    "questions.answer": WRITE,    # answers a question and resumes the run
    "knowledge.list": READ,
    "knowledge.propose": WRITE,   # proposes a knowledge entry
    "knowledge.test": READ,
    "knowledge.promote": WRITE,   # promotes a proposal into the knowledge base
    "knowledge.coverage": READ,
    "run.resume": WRITE,          # resumes a paused run
    "plan.renew": WRITE,          # issues the drawing plan's ticket
    # The server's own tools that are not in MUTATING_TOOLS but are not reads either.
    "products": READ,             # lists the Autodesk product ids a token can reach
    "workspace_write": WRITE,
    # The server's own reads. They are named here so that nothing on the catalogue is classed
    # by the fallback: an undeclared tool is a tool nobody has looked at.
    "aps_auth_status": READ,
    "clarify_check": READ,
    "discover": READ,
    "knowledge_hub_search": READ,
    "knowledge_search": READ,
    "knowledge_search_by_image": READ,
    "knowledge_search_images": READ,
    "permission_status": READ,
    "ping": READ,
    "provider_key_status": READ,
    "web_fetch": READ,
    "web_search": READ,
    "workspace_list": READ,
    "workspace_read": READ,
    "run_get": READ,
    "run_log_read": READ,
    "run_recall": READ,
    # The application's own surface. The six reads open the app's own files and return what is in
    # them; the one write changes a setting, and it is here so the chat path asks for a ticket
    # before it runs rather than finding out from a verb in its name.
    "reports.list": READ,
    "reports.read": READ,
    "log.tail": READ,
    "log.search": READ,
    "settings.get": READ,
    "diag.selfcheck": READ,
    "settings.set": WRITE,
    # The geometry kernel's one tool, and it is a READ for a reason that has to be re-checked if
    # the tool ever grows: it takes a plan ring and returns the kernel's report; it opens no file
    # of the person's, writes no file of the person's, and calls no network. The one file it
    # writes is `part.obj` inside a `tempfile.TemporaryDirectory` (solid.py, extrude()), which is
    # removed before the call returns, and the mesh comes back in the reply. It does run the
    # kernel as a subprocess with a 30 s timeout, so it costs CPU - that is not a change to
    # anything, and CPU is not what this class is about.
    # IF A `save_to` OR ANY PATH PARAMETER IS EVER ADDED, THIS LINE BECOMES WRITE. A tool that
    # writes where the person points is a write, and it goes behind the ticket like the rest.
    "solid_extrude": READ,
}

# Tools that ask the person for a ticket on EVERY call, including on the path where writes are
# allowed, because what they change outlives the process. One list, read by write_gate: a second
# tool with the same shape is one line here, not a second gate in a second file.
ALWAYS_TICKET = ("settings.set",)


# The verbs the fallback looks for. Weak by construction, which is the whole point of the
# declaration above: this only catches a tool nobody has looked at yet.
WRITE_WORDS = ("write", "create", "delete", "save", "apply", "insert", "place", "update",
               "set_", "move", "build", "export", "generate", "promote", "resume", "renew",
               "ingest", "grant", "refresh")

UNDECLARED: set[str] = set()


def declared(name: str) -> tuple[str, str]:
    """(class, where it came from) for one tool name.

    `where` is "declared", "program", "mutating-table", "name-rule" or "undeclared". Only the
    last two mean nobody has said what this tool does.
    """
    try:
        from ..drawing import DRAWING_TOOLS
        kind = DRAWING_TOOLS.get(name)
        if kind:
            return (WRITE if kind == "mutate" else READ), "program"
    except Exception:
        pass
    if name in DECLARED:
        return DECLARED[name], "declared"
    try:
        from ..programs.autodesk import gate
        kind = gate.AUTODESK_TOOLS.get(name)
        if kind:
            return (WRITE if kind == "mutate" else READ), "program"
    except Exception:
        pass
    try:
        # The unified program declares its own writes, the way the Autodesk one does: two tools
        # generate files on disk and call another program's server, the rest read the document.
        from ..programs.unified.server import PROGRAM_TOOLS, WRITE_TOOLS
        if name in PROGRAM_TOOLS:
            return (WRITE if name in WRITE_TOOLS else READ), "program"
    except Exception:
        pass
    try:
        from .mutations import MUTATING_TOOLS
        if name in MUTATING_TOOLS:
            return MUTATING_TOOLS[name], "mutating-table"
    except Exception:
        pass
    if any(word in name for word in WRITE_WORDS):
        return WRITE, "name-rule"
    UNDECLARED.add(name)
    return WRITE, "undeclared"


def table() -> list[dict]:
    """The whole declaration, for the report a person reads rather than a description of it."""
    return [{"tool": name, "class": DECLARED[name], "declared_in": "agent/tool_classes.py"}
            for name in sorted(DECLARED)]
