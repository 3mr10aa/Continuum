"""The local HTTP surface the shell talks to: 127.0.0.1 only, bearer token, JSON + SSE + NDJSON.

Binding: the platform binds a free port first, then writes {port, pid, version, token, endpoint,
created_at} to session.json with owner-only permissions. A second instance refuses to overwrite a
live one. Auth: every request needs the bearer token from that file, and the Host header must be
127.0.0.1:<port> so a web page cannot reach this server through DNS rebinding.
"""
from __future__ import annotations
import hashlib, json, logging, os, re, secrets, shutil, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from .security.keystate import ladder_state
from .security.permission import PermissionDenied, read_automation_words
from .agent.mutations import require_approval
from .exceptions import ApprovalRequired
from .security.keystore import KeyStoreError
from .security.redaction import redact, redact_obj
from .instructions import FORMATTING_CONTRACT, chat_instructions
from . import memory as chat_memory
from . import terms as vocabulary
from .core_geometry import GeometryRefused, read_drawing
from .solid import SolidRefused, extrude
from . import definitions

# The largest request body the engine will read. A chat turn carrying base64
# attachments fits well under this; anything larger is refused before a byte of it
# is read, because reading a length the client chose is how one request takes the
# engine's memory with it.
def eprintln(message: str) -> None:
    import sys
    print(message, file=sys.stderr, flush=True)


MAX_BODY_BYTES = 16 * 1024 * 1024

# The last instructions this process recorded, per collector directory. The text is written
# once per distinct version and the hash on every turn: a person reading the log can answer
# "what was the model told" without the log growing by the whole block every turn.
_INSTRUCTION_HASHES: dict[str, str] = {}


def _remember_run(app, record: dict, messages: list, session_id: str = "") -> None:
    """A round of the arena, or a panel, in the same memory the chat writes to.

    The arena's own record goes to runs/<id>.json and the history index needs an embedder
    this build does not ship, so a round was remembered nowhere a later model could read.
    One record here puts it beside the chat turns: the question, how many models answered,
    which one the judge named and why.
    """
    try:
        arena = record.get("arena") or {}
        judge = arena.get("judge") or {}
        winner = judge.get("winner") or ""
        reasons = judge.get("reasons") or ""
        results = record.get("results") or []
        answer = f"arena: {len(results)} model(s) answered; the judge named {winner or 'no winner'}"
        if reasons:
            answer += f" - {reasons}"
        chat_memory.write(app.collector, chat_memory.turn_record(
            question=chat_memory.question_of(messages), answer=answer,
            model=winner or "arena", session_id=session_id, status="arena", source="arena"),
            session_id=session_id)
    except Exception as exc:  # noqa: BLE001 - a run is not lost because its memory is
        app.run_log.append({"event": "run_not_remembered",
                            "error": redact(f"{type(exc).__name__}: {exc}")})


def _note_instructions(app, blocks: list, session_id: str, memory_chars: int = 0) -> None:
    """Record what the model was actually handed, so the instructions are a fact in the log."""
    text = "\n\n".join(b for b in blocks if b)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    key = str(getattr(getattr(app, "collector", None), "dir", ""))
    payload = {"hash": digest, "chars": len(text), "blocks": len([b for b in blocks if b]),
               "memory_chars": memory_chars,
               "openers": [b.splitlines()[0][:140] for b in blocks if b and b.splitlines()]}
    if _INSTRUCTION_HASHES.get(key) != digest:
        payload["text"] = text
        _INSTRUCTION_HASHES[key] = digest
    try:
        app.collector.record("instructions", payload, session_id=session_id)
    except Exception as exc:  # noqa: BLE001 - the record is not worth the turn
        app.run_log.append({"event": "instructions_not_recorded",
                            "error": redact(f"{type(exc).__name__}: {exc}")})



class ClientGone(Exception):
    """The person's window went away while an answer was being written to it.

    Not a provider failure, and the difference is money. A closed socket used to reach
    the generic handler in the chat loop, which walked the fallback chain: the same
    question went to the next provider - a paid one, with the person's key - for an
    answer nobody was left to read, and the model that was working got recorded as
    broken. The write to the client raises this instead, and the turn ends quietly.
    """


class RequestTooLarge(ValueError):
    """The body is bigger than MAX_BODY_BYTES, so it is not read at all."""

# Providers that answered a request carrying a system message with a refusal. Kept
# for the life of the process so the extra attempt is paid once per provider.
_SYSTEM_REFUSERS: set[str] = set()
from .knowledge.hub import local_hub, HubError, HubReader, hub_context
from .knowledge.hub import _where as where_in
from .config import settings
from .security.keystate import KeyStateRegistry
from .security.model_call import (ModelCallError, answered_call, estimate_prompt_tokens,
                                  tool_budget, unanswered_status)
from .collector import Collector
from .orchestration.panel import ModelSpec
from .orchestration.arena import (Arena, MAX_ARENA_MODELS, MIN_ARENA_MODELS,
                                  NotEnoughAnswers, PanelSizeError)
from . import voice
from . import voice_stream
from . import keyless
from .local_runtime import LOCAL_PROVIDER_ID, LOCAL_PROVIDER_NAME, LOCAL_SYSTEM_PROMPT
from .local_runtime.server import write_choice

from . import __version__ as VERSION  # one source: what pyproject.toml builds the package as
CODES = {PermissionDenied: (403, "permission_denied"), KeyError: (404, "not_found"),
         KeyStoreError: (503, "keystore_unavailable")}


def repeated_span_cut(text: str, unit_min: int = 24, repeats: int = 3) -> int | None:
    """Where a collapsing model starts repeating itself, or None.

    A small local model that runs past its training gets into a loop: the same sentence, then
    the same fragment, then a word repeated until the answer is noise. What a person sees is a
    wall of text that says nothing, which reads as broken rather than as a model that has run
    out. The fix is to stop at the point the loop starts and let what was written stand.

    A span counts as a loop when the text ends with the same block repeated `repeats` times and
    that block is at least `unit_min` characters - long enough that ordinary Arabic or English
    does not repeat by accident ("لا لا لا" alone is a sentence, three times is a loop).
    """
    n = len(text)
    longest = min(600, n // repeats)
    for unit in range(unit_min, longest + 1):
        tail = text[-unit:]
        if text.endswith(tail * repeats):
            return n - unit * repeats
    return None


def _redact(text: str, secret: str = "", limit: int = 240) -> str:
    """One line of a provider's own words, cut to `limit`, with the module's redaction applied.

    This used to carry its own copy of the patterns, and the copy fell behind: `gsk_` went
    through it untouched while `security/redaction.py` had known it for weeks. There is one
    set of patterns, in that module, and this is only the limit and the single line.
    """
    if secret and len(secret) >= 8:
        text = str(text or "").replace(secret, "[REDACTED]")
    return " ".join(redact(text).split())[:limit]


def default_providers_path() -> Path:
    """The packaged catalogue ships with the app; a user copy at data/providers.json wins if present."""
    return Path(__file__).resolve().parent / "data" / "providers.json"


_TEMPLATE_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _resolved_base(row: dict) -> str | None:
    """The base URL a catalogue row names, or None when it cannot name one yet.

    Four providers have no literal base: the host carries the person's own account (Neon's
    gateway, Databricks' workspace, Snowflake's account, Infomaniak's product id). Those rows
    name `api_base_template` and nothing else, so the field a caller reads is always a URL or
    empty - never a template that looks like a URL and fails at request time as a host that
    cannot resolve. An unset variable leaves the base empty, which the catalogue already reads
    as "no endpoint", so the provider reports itself as needing configuration instead of
    pretending it is configured.
    """
    base = row.get("api_base")
    if isinstance(base, str) and base.strip():
        return base.strip()
    template = row.get("api_base_template")
    if not isinstance(template, str) or not template.strip():
        return None
    missing = []

    def fill(match):
        value = os.environ.get(match.group(1), "")
        if not value:
            missing.append(match.group(1))
        return value

    filled = _TEMPLATE_VAR.sub(fill, template.strip())
    if missing:
        return None
    return filled


def _read_catalogue(path: Path) -> list:
    """One catalogue file, in the shapes the product ships. An unreadable file is not a list."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    buckets = (("key_route_verified", "verified"), ("verified_key_link", "verified"),
               ("key_route_gated_login", "gated_login"),
               ("key_route_one_step_short", "one_step_short"),
               ("homepage_only_listed", "homepage_only"), ("homepage_only", "homepage_only"),
               ("no_link", "no_link"))
    rows = []
    for key, state in buckets:
        for row in data.get(key, []):
            facts = row.get("capability_facts") or {}
            key_url = row.get("key_url") or row.get("key_link")
            if isinstance(key_url, dict):  # rev 10 carries the page evidence, not just the URL
                key_url = key_url.get("url")
            rows.append({"id": row.get("id"), "name": row.get("display_name") or row.get("id"),
                         "homepage": row.get("homepage") or row.get("provider_site_url"),
                         "key_url": key_url,
                         "api_base": _resolved_base(row),
                         "api_base_template": row.get("api_base_template"), "state": state,
                         "openai_compatible": facts.get("openai_compatible") or row.get("openai_compatible") or "unknown",
                         "docs": row.get("docs") or row.get("doc_url"),
                         "category": row.get("category")})
    return rows


def load_providers(path: Path | None = None) -> list:
    """The catalogue: the shipped list, with the person's own copy laid over it.

    The app keeps a copy at <data>/providers.json and the engine ships its own. Neither may
    shadow the other: a provider the person added stays, a provider the build ships is always
    there, and where both name the same id the person's row wins because it is theirs. Nothing
    is deleted and nothing is written, so a stale copy can no longer hide a shipped provider.
    """
    packaged = default_providers_path()
    rows = _read_catalogue(packaged)
    given = Path(path) if path else None
    if given is None or not given.exists():
        return rows
    try:
        if given.resolve() == packaged.resolve():
            return rows
    except OSError:
        return rows
    theirs = _read_catalogue(given)
    if not theirs:
        return rows
    by_id = {r.get("id"): i for i, r in enumerate(rows)}
    mine: list = []
    for row in theirs:
        i = by_id.get(row.get("id"))
        if i is not None:
            rows[i] = row
        mine.append(row)
    # The person's own providers come first, in the order their file lists them: a provider
    # they added by hand sat at the end of a 420-row catalogue, which is not an order, it is
    # a hiding place. The shipped catalogue follows in its own order, minus the rows already
    # shown above.
    mine_ids = {r.get("id") for r in mine}
    return mine + [r for r in rows if r.get("id") not in mine_ids]


def routed_model(app, body: dict) -> dict:
    """The model for this message when the caller named none.

    The rule lives in routing.py: the message is sized, the model a provider lists
    is placed in a tier, and the engine says which it took and why in words a
    person can read. Only providers whose key has answered are spent, and only
    with ids the provider itself listed and has not refused.
    """
    from . import routing
    text = body.get("message") or ""
    if isinstance(body.get("messages"), list):
        for m in reversed(body["messages"]):
            if isinstance(m, dict) and m.get("role") == "user":
                text = m.get("content") or text
                break
    has_file = bool(body.get("attachments") or body.get("files") or body.get("attachment"))
    health = _read_health(app)
    candidates: list[tuple[str, str, str]] = []   # (provider, model, base_url)
    for row in app.provider_rows():
        if not row.get("configured"):
            continue
        if (row.get("key_state") or {}).get("state") != "verified":
            continue
        for m in (app.catalog.get(row["id"]) or {}).get("live_models") or []:
            h = health.get(row["id"]) or {}
            if (h.get(m) or {}).get("status") in (400, 404):
                continue
            candidates.append((row["id"], m, row.get("api_base") or ""))
    if not candidates:
        # A key that was refused and a provider that stopped answering are the person's
        # own problem, and the code has to say which one it is: a single "no keyless
        # provider for Arabic" for every failure tells him nothing he can act on.
        states = {}
        for row in app.provider_rows():
            if row.get("configured"):
                states[row["id"]] = (row.get("key_state") or {}).get("state")
        for provider, state in states.items():
            if state in ("auth_failed", "forbidden"):
                return {"provider": "", "model": "", "base_url": "", "auto": True,
                        "why": f"the key for {provider} was refused",
                        "tier": "none", "why_code": "auth_failed",
                        "why_args": {"provider": provider}}
        for provider, state in states.items():
            if state == "unreachable":
                return {"provider": "", "model": "", "base_url": "", "auto": True,
                        "why": f"{provider} is not answering",
                        "tier": "none", "why_code": "provider_unreachable",
                        "why_args": {"provider": provider}}
        # Nothing configured yet: the keyless chain is what makes a fresh install
        # answer at all. The entry says so, and the screen says which one answered.
        tried = keyless.chain_for(text)
        if tried:
            entry = tried[0]
            return {"provider": entry["id"], "model": entry["model"],
                    "base_url": entry["base_url"],
                    # A provider's own path, when it is not the OpenAI-compatible one. The
                    # chain carries it beside the URL so a provider that answers elsewhere is
                    # not called at a door that does not exist.
                    "path": entry.get("path") or "/chat/completions",
                    "auto": True, "keyless": True,
                    "why": "no key is configured, so the keyless chain answers",
                    "tier": "keyless", "why_code": "keyless",
                    "why_args": {"provider": entry["id"]}}
        # Nothing in the chain may be tried for this message. The screen says why in
        # the engine's own terms rather than showing a spinner that ends in silence.
        return {"provider": "", "model": "", "base_url": "", "auto": True,
                "why": "the keyless provider refuses Arabic even in the smallest request",
                "tier": "none", "why_code": "keyless_no_arabic", "why_args": {}}
    picked = routing.choose([m for _, m, _ in candidates], text, has_file)
    for provider, m, base in candidates:
        if m == picked["model"]:
            return {"provider": provider, "model": m, "base_url": base, "auto": True,
                    "why": picked["why"], "tier": picked["tier"],
                    "why_code": picked.get("why_code", ""), "why_args": picked.get("why_args") or {}}
    provider, m, base = candidates[0]
    return {"provider": provider, "model": m, "base_url": base, "auto": True,
            "why": picked["why"], "tier": picked["tier"],
            "why_code": picked.get("why_code", ""), "why_args": picked.get("why_args") or {}}



def listed_models_within(app, provider: str, budget: float = 2.0) -> list:
    """The provider's list, but never longer than `budget` seconds of waiting.

    `provider_models` is cached for five minutes, so the usual call is a dictionary lookup. A
    cold cache is the case that hurt: the fetch sits in front of a request a person is waiting
    on, with the provider's own timeout, and an unreachable provider spends all of it. Here the
    fetch gets `budget` seconds and no more; past that the caller is told to name a model, which
    is a sentence a person can act on, instead of a request that hangs.
    """
    import threading
    box = {}

    def work():
        try:
            box["out"] = app.provider_models(provider)
        except Exception:   # noqa: BLE001 - a fetch that fails is an empty list, said below
            box["out"] = {}

    thread = threading.Thread(target=work, name=f"models-{provider}", daemon=True)
    thread.start()
    thread.join(budget)
    rows = (box.get("out") or {}).get("models") or []
    return [row.get("id") for row in rows if isinstance(row, dict) and row.get("id")]


_QUESTION_WORDS = ("ايه", "إيه", "فين", "كام", "ليه", "لماذا", "ازاي", "إزاي", "هل", "؟", "?")


def asks_a_question(message: str) -> bool:
    """Whether the person is asking something, not only telling the window where to go.

    "افتح الرسمة دي وقولي فيها إيه" is one sentence with two halves: open the drawing, and tell
    me what is in it. Reading it as a command alone answers half of it and says nothing about
    the other half, which is the worse half - the person asked about the drawing they just
    attached and got a screen that moved. The signals are the ones Amr named (23 Dec): a
    question word, or a question mark. An explicit command beside them still runs.
    """
    text = str(message or "").lower()
    return any(word in text for word in _QUESTION_WORDS)


def fold_system_messages(messages: list) -> list:
    """One system message at the front, however many the request carries.

    Some chat templates refuse a system message that is not first - qwen3.5 answers "System
    message must be at the beginning" and the request never reaches the model - so every system
    block is gathered into one, in the order it was added, with the same text and one blank line
    between the blocks. Nothing is cut and nothing is reworded: this is about being accepted by
    the template, not about sending less.
    """
    systems, rest = [], []
    for message in messages:
        if (message or {}).get("role") == "system":
            systems.append(str(message.get("content") or ""))
        else:
            rest.append(message)
    if not systems:
        return list(messages)
    return [{"role": "system", "content": "\n\n".join(systems)}] + rest


def _ui_bound(registry, emit):
    """The registry with `app.command` bound to this turn's stream.

    A command that moves the window answers with the frame to send, and the frame has to go
    out while the turn is running - not after it, when the person has already read the answer
    on the wrong page. Only this one tool gets the emitter: the rest of the registry is
    registered as it was, so nothing else can write to the stream.
    """
    from .agent.actions import command as _app_command
    from .agent.registry import ToolRegistry, ToolSpec

    out = ToolRegistry()
    for name in registry.names():
        spec = registry.get(name)
        if name != "app.command":
            out.register(spec)
            continue

        def _run(action, args=None, _emit=emit):
            answer = _app_command(action, args)
            if answer.get("ui"):
                _emit("ui", dict(answer["ui"]))
            return answer

        out.register(ToolSpec(name=name, handler=_run, permission=spec.permission,
                              description=spec.description, input_schema=spec.input_schema))
    return out


def _caller_takes(caller, name: str) -> bool:
    """Whether this caller's call() accepts one more keyword.

    The same reason as the tools check below: a caller that cannot take the keyword gets no
    keyword, rather than a TypeError at the moment a person sends a message.
    """
    import inspect
    try:
        params = inspect.signature(caller.call).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind == p.VAR_KEYWORD for p in params.values())


def _caller_takes_tools(caller) -> bool:
    """Whether this caller can be handed a tools array at all.

    A caller that cannot take one gets none, rather than a TypeError at the moment a person
    sends a message. The shipped caller takes them; a test double or an older one does not,
    and in that case the model simply has no tools - which is the truth about that caller.
    """
    import inspect
    try:
        params = inspect.signature(caller.call).parameters
    except (TypeError, ValueError):
        return False
    if "tools" in params:
        return True
    return any(p.kind == p.VAR_KEYWORD for p in params.values())


def carries_image(body: dict) -> bool:
    """Whether this request carries a picture at all, in either of the shapes one arrives in.

    One question, one answer. A picture reaches the chat two ways: an `image_url` part already
    inside `messages`, and an entry in `attachments` with `kind == "image"` - which is how the
    app sends every screenshot it uploads. Asking only the first shape is how a screenshot came
    to be routed to the text-only local model: the router asked `messages`, read "no picture",
    and chose a model that cannot see, while the payload builder asked `attachments` and put
    the image in anyway. Both shapes are a picture, and this is the only function that decides.

    The local model is text-only. It is the default when nothing else is ready, which is
    right for a question and wrong for a screenshot: it answers as though no picture were
    there, and the person reads that as the app ignoring what they sent. So a request with an
    image never defaults to it.
    """
    for m in body.get("messages") or []:
        content = m.get("content") if isinstance(m, dict) else None
        if not isinstance(content, list):
            continue
        for part in content:
            if isinstance(part, dict) and part.get("type") == "image_url":
                return True
    for item in body.get("attachments") or []:
        if isinstance(item, dict) and str(item.get("kind") or "").lower() == "image":
            return True
    return False


def attachments_cost(messages: list, built: list, set_aside: list) -> dict:
    """What building the attachments into a turn cost, measured from the payload itself.

    `chars_before` and `chars_after` are the length of the request the provider receives, in
    characters, before and after the attachments are built into it - `json.dumps` of the very
    list that is sent, not an arithmetic estimate of what a part weighs. `parts_removed` counts
    the pictures this turn took out of the payload, one per file set aside for a model that
    states it takes no images; a picture already inside `messages` was never this function's
    to remove, so it is not counted and cannot be counted twice.
    """
    return {
        "parts_removed": sum(1 for a in set_aside
                             if isinstance(a, dict) and a.get("reason") == "model_cannot_see_images"),
        "chars_before": len(json.dumps(messages, ensure_ascii=False, sort_keys=True)),
        "chars_after": len(json.dumps(built, ensure_ascii=False, sort_keys=True)),
    }


# How many models a failing turn may walk before it gives up and says so. A fallback that
# spends a provider's quota is bounded on purpose: the chain below is every live model of every
# verified provider, which on a machine with a few keys is dozens of calls, and "the answer must
# come from somewhere" is not a licence to spend without a ceiling. The number is his: ten
# attempts, the same ten ROLLOVER_ATTEMPTS allows, so the two ceilings cannot disagree about
# how far a turn may go.
MAX_FALLBACKS = 10
def tool_call_from_text(text: str) -> dict:
    """A tool call the model wrote as words, read back as a call.

    A small model offered tools sometimes answers with the call itself -
    `{"name": "diag.selfcheck", "arguments": {}}` - instead of putting it in the
    provider's tool_calls field. On 25 December that JSON reached Amr's chat as the
    answer to "how many walls". The words are a request to run a tool, so they are
    run; the raw JSON never reaches the conversation in any case.
    """
    raw = str(text or "").strip()
    if not raw or "{" not in raw or "}" not in raw:
        return {}
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        obj = json.loads(raw[start:end + 1])
    except ValueError:
        return {}
    if not isinstance(obj, dict):
        return {}
    fn = obj.get("function") if isinstance(obj.get("function"), dict) else {}
    name = obj.get("name") or obj.get("tool") or fn.get("name")
    if not isinstance(name, str) or not name.strip():
        return {}
    args = obj.get("arguments", obj.get("args", fn.get("arguments")))
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = {}
    elif args is None:
        args = {}
    if not isinstance(args, (dict, list)):
        args = {}
    return {"id": "textcall-%d" % (abs(hash(raw)) % (10 ** 10)), "type": "function",
            "function": {"name": name.strip(),
                         "arguments": json.dumps(args, ensure_ascii=False)}}


def tool_call_from_name(text: str, names) -> dict:
    """A reply that is nothing but the name of one of the offered tools, read as a call.

    The same failure as the call written as JSON, one step further: the 1.7B answered
    `diag.selfcheck` - the name alone, no arguments - and that word reached the chat as
    the answer on 25 December. A whole reply that is exactly one offered tool's name is a
    request to run it; anything with a sentence around it is not, so it is left alone.
    """
    raw = str(text or "").strip().strip("`").strip()
    if not raw or len(raw) > 64 or "\n" in raw or " " in raw:
        return {}
    offered = {str(n) for n in (names or ())}
    if raw not in offered:
        return {}
    return {"id": "namecall-%d" % (abs(hash(raw)) % (10 ** 10)), "type": "function",
            "function": {"name": raw, "arguments": "{}"}}


def fallback_chain(app, body: dict, already: set, failed_provider: str = "") -> list[dict]:
    """The models to try after one fails, in order, each once, at most MAX_FALLBACKS of them.

    The order is a round of one model per provider, not every model of the first provider
    and then the next one. The difference is the whole point: a provider that is down and
    lists five ids used to take every attempt the roll had, so a second provider that would
    have answered was never reached - the chain walked a dead provider to its end. A round
    gives each provider one try before any provider gets a second, and the providers whose
    models have answered before go first, so the first round reaches the likeliest answer
    rather than the first row in the catalogue.

    After the keyed providers come the keyless chain, and last the machine's own model: it
    needs nothing from outside, so it is the answer of last resort, and it is skipped with a
    reason in the log rather than silently when the request carries a picture it cannot read.
    """
    text = body.get("message") or ""
    health = _read_health(app)
    groups: list[list[dict]] = []
    for row in app.provider_rows():
        if not row.get("configured"):
            continue
        if (row.get("key_state") or {}).get("state") != "verified":
            continue
        listed = [m for m in ((app.catalog.get(row["id"]) or {}).get("live_models") or [])
                  if m not in already]
        if not listed:
            continue
        rows_health = health.get(row["id"]) or {}
        # One that has answered before, then one nobody has tried, and never one recorded as
        # 400/404: the provider itself said that id is not a model it serves.
        good = [m for m in listed if (rows_health.get(m) or {}).get("ok")]
        unknown = [m for m in listed
                   if not (rows_health.get(m) or {}).get("ok")
                   and (rows_health.get(m) or {}).get("status") not in (400, 404)]
        ordered = good + unknown
        if not ordered:
            continue
        groups.append([{"provider": row["id"], "model": m, "base_url": row.get("api_base") or "",
                        "auto": True, "why": "the model that failed first was not answering",
                        "tier": "fallback", "why_code": "fallback", "why_args": {}} for m in ordered])
    # A provider that is not the one that just failed goes first, and among those a provider
    # with a model that has answered goes before one with nothing but unknowns. A second model
    # of the provider that just failed is the last thing worth trying: if the provider is down
    # its other ids are down with it, and reaching for them first is exactly the roll that never
    # arrived at the provider that would have answered.
    groups.sort(key=lambda g: (0 if g[0]["provider"] != failed_provider else 2) +
                              (0 if any((health.get(g[0]["provider"]) or {}).get(e["model"], {}).get("ok")
                                        for e in g) else 1))
    out: list[dict] = []
    round_index = 0
    while any(len(g) > round_index for g in groups):
        for g in groups:
            if len(g) > round_index:
                out.append(g[round_index])
        round_index += 1
    for entry in keyless.chain_for(text):
        if entry["model"] in already:
            continue
        out.append({"provider": entry["id"], "model": entry["model"], "base_url": entry["base_url"],
                    "auto": True, "keyless": True, "why": "the keyless chain answers when nothing else can",
                    "tier": "keyless", "why_code": "keyless", "why_args": {"provider": entry["id"]}})
    if len(out) > MAX_FALLBACKS:
        out = out[:MAX_FALLBACKS]
    local = getattr(app, "local_runtime", None)
    if local is not None:
        local_id = getattr(local, "model_id", "")
        ready = False
        try:
            ready = bool(local.artifacts_ready())
        except Exception:  # noqa: BLE001 - a runtime that cannot say is not ready
            ready = False
        if carries_image(body):
            # Not a fallback and not a failure: a model that cannot see the picture would
            # answer as though it were not there, which reads as the app ignoring it.
            app.run_log.append({"event": "model_rollover_local_skipped", "model": local_id,
                                "reason": "the request carries a picture and the local model reads text only"})
        elif not ready:
            app.run_log.append({"event": "model_rollover_local_skipped", "model": local_id,
                                "reason": "the local model's files are not on this machine"})
        elif local_id in already:
            app.run_log.append({"event": "model_rollover_local_skipped", "model": local_id,
                                "reason": "the local model was the one that failed"})
        else:
            entry = {"provider": LOCAL_PROVIDER_ID, "model": local_id, "base_url": "",
                     "auto": True, "keyless": True, "tier": "local",
                     "why": "the machine's own model, which needs nothing from outside",
                     "why_code": "local_fallback", "why_args": {}}
            # Where it sits is one switch, not a policy buried in this function. Amr decided it
            # on 20 Dec: a stored key answers first, the keyless route next, the machine's model
            # last - his local 1.7B gives weak answers and he wants a good experience rather than
            # a free one. With no key at all the local model is chosen directly instead, further
            # down this route, so nothing here waits on a provider that has nothing to spend.
            if getattr(settings, "rollover_local_first", False):
                out.insert(0, entry)
            else:
                out.append(entry)
    return out


def prepare_local(app, model: dict) -> dict:
    """A local entry from the chain, made callable, or {} when it cannot be.

    The local model is tried last, after every provider has failed, so its server may never
    have been started in this process. `ensure()` starts it and reports either a ready address
    or a reason; the address belongs to the engine and is never taken from a file the shell
    saved, because the port is asked of the OS at start time.
    """
    local = getattr(app, "local_runtime", None)
    if local is None:
        return {}
    try:
        status = local.ensure()
    except Exception:  # noqa: BLE001 - a runtime that raises is a runtime that cannot answer
        return {}
    if not isinstance(status, dict) or status.get("state") != "ready":
        return {}
    out = dict(model)
    out["base_url"] = status.get("base_url") or ""
    out["keyless"] = True
    return out


def judge_model(app, taken: set) -> dict:
    """A judge that is not one of the contestants.

    Every keyed provider is a candidate, and the first model it lists that the
    arena did not draw is the judge. Nothing here spends a key that has never
    answered: the provider must be configured and its key verified.
    """
    for row in app.provider_rows():
        if not row.get("configured"):
            continue
        if (row.get("key_state") or {}).get("state") != "verified":
            continue
        for m in (app.catalog.get(row["id"]) or {}).get("live_models") or []:
            if m not in taken:
                return {"provider": row["id"], "model": m, "base_url": row.get("api_base") or ""}
    return {}


def auto_model(app) -> dict:
    """What the engine runs when the caller named no model.

    The rule is narrow on purpose: a provider whose key has answered before, taken
    in the order the provider rows already carry, with a model that provider itself
    listed. A key that has never answered is not spent on a guess, and a provider
    that listed no models is skipped rather than handed an invented model id.
    """
    for row in app.provider_rows():
        if not row.get("configured"):
            continue
        if (row.get("key_state") or {}).get("state") != "verified":
            continue
        listed = (app.catalog.get(row["id"]) or {}).get("live_models") or []
        if not listed:
            continue
        # Not simply the first id in the list. A provider lists ids it will refuse;
        # one that has answered before wins, then one nobody has tried, and an id
        # recorded as 400/404 is not offered again.
        health = (_read_health(app).get(row["id"]) or {})
        good = [m for m in listed if (health.get(m) or {}).get("ok")]
        unknown = [m for m in listed
                   if not (health.get(m) or {}).get("ok")
                   and (health.get(m) or {}).get("status") not in (400, 404)]
        pick = (good or unknown or [None])[0]
        if not pick:
            continue
        return {"provider": row["id"], "model": pick, "base_url": row.get("api_base"),
                "auto": True,
                "why": ("key verified, a model that has answered before" if good
                        else "key verified, a model the provider lists and has not refused")}
    return {}


# How many models one turn may try before it stops and reports. Two numbers cap the roll:
# this many attempts, and the `rollover_seconds` setting of wall-clock time. Ten is his number
# (23 Dec: "المحاولات = 10 قبل ما يوقف"), and the clock still stops a chain that is not answering
# even when attempts are left - both ceilings say so in the log.
ROLLOVER_ATTEMPTS = 10

MODEL_HEALTH_FILE = "model_health.json"


def _health_path(app):
    from pathlib import Path
    base = getattr(app, "data_dir", None) or Path("./data")
    return Path(base) / MODEL_HEALTH_FILE


def _read_health(app) -> dict:
    import json
    try:
        return json.loads(_health_path(app).read_text(encoding="utf-8"))
    except Exception:
        return {}


# model_health.json is a read-modify-write file: two runs that finish at the same moment both
# read the old map and the later write drops the earlier provider's row. One writer at a time,
# in this process and across processes (the API and the stdio server can share one data dir), and
# the file is replaced whole so a reader never sees half of it.
MODEL_HEALTH_LOCK = "model_health.lock"


def _record_model(app, provider: str, model: str, ok: bool, status=None) -> None:
    """Remember what a provider did with one model id.

    A list is a claim, not a promise: NVIDIA lists ids that answer 404. Recording
    the answer is the only way the next attempt can skip them instead of walking
    into the same wall.
    """
    import json, time
    from .drawing.legacy.filelock import LockTimeout, exclusive
    path = _health_path(app)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with exclusive(str(path.parent / MODEL_HEALTH_LOCK), timeout=5.0):
            data = _read_health(app)
            row = data.setdefault(provider, {}).setdefault(model, {})
            row["ok"] = bool(ok)
            row["status"] = status
            row["at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, path)
    except (OSError, LockTimeout) as exc:
        # A health note that could not be written is worth a line in the log, never a silence:
        # the next attempt will walk into the same model again and nobody would know why.
        try:
            app.run_log.append({"event": "model_health_write_failed", "provider": provider,
                                "model": model, "error": redact(f"{type(exc).__name__}: {exc}")})
        except Exception:  # noqa: BLE001 - the log is the report; failing to report is not fatal
            pass


def next_model(app, model: dict, *, tried: set | None = None,
               listed: list | None = None) -> dict:
    """The next model id this provider lists that has not failed, or {}.

    Preference: one that has answered before, then one nobody has tried, and never
    one already tried in this request. An id recorded as 404 is skipped, not retried.

    `listed` is the provider's own list when the caller has just fetched it; without
    it the cached catalogue is used. The rule is one rule either way - a caller that
    fetched the list a moment ago must not be told a different model than the one
    this function would pick from the cache.
    """
    tried = tried or set()
    provider = model.get("provider") or ""
    if listed is None:
        listed = ((app.catalog or {}).get(provider) or {}).get("live_models") or []
    health = (_read_health(app).get(provider) or {})
    good, unknown = [], []
    for name in listed:
        if name in tried or name == model.get("model"):
            continue
        row = health.get(name) or {}
        if row.get("ok"):
            good.append(name)
        elif row.get("status") in (400, 404):
            continue
        else:
            unknown.append(name)
    pick = (good or unknown or [None])[0]
    if not pick:
        return {}
    return {"provider": provider, "model": pick, "base_url": model.get("base_url"),
            "keyless": model.get("keyless"), "auto": True,
            "why": "the previous model id was refused by the provider"}


def offline_local_model(app, picture: bool) -> dict | None:
    """The local model when this machine has no network, or None to carry on as before.

    Offline means local, immediately: no provider is tried, nothing is waited on, and the local
    route is the first move rather than the thing reached after a ConnectError. A picture is the
    one exception - the local model reads text only - and then the caller's refusal says so.
    """
    from . import netcheck
    local = getattr(app, "local_runtime", None)
    if local is None or picture or netcheck.online():
        return None
    return {"provider": LOCAL_PROVIDER_ID, "model": local.model_id, "keyless": True,
            "why": "the machine has no network, so the local model answers"}


# A deliberately conservative count: the local server refuses on its own tokenizer, and this
# only has to be close enough to catch a request that cannot fit before it is sent.
TOKENS_PER_CHAR = 0.34


def estimate_tokens(messages, specs) -> int:
    text = json.dumps(messages, ensure_ascii=False) + json.dumps(specs or [], ensure_ascii=False)
    return int(len(text) * TOKENS_PER_CHAR) + 32


def context_budget(app, model, messages, surface) -> dict:
    """What this request costs against what the server can hold, counted before it is sent.

    The local server refuses an oversized request with a 400, and on 26 December that reached the
    person as "no provider without a key answered" while the server had said, in its own words,
    "request (5047 tokens) exceeds the available context size (2048 tokens)". The engine should
    know its own budget rather than discover it from a refusal.
    """
    local = getattr(app, "local_runtime", None)
    is_local = str(model.get("provider") or "") == LOCAL_PROVIDER_ID
    limit = int(getattr(local, "context", 0) or 0) if (is_local and local is not None) else 0
    specs = list(getattr(surface, "specs", None) or []) if surface is not None else []
    used = estimate_tokens(messages, specs)
    return {"used": used, "limit": limit, "tools": len(specs),
            "fits": limit <= 0 or used <= int(limit * 0.85),
            "method": "characters x 0.34 plus 32 tokens, against the context the local server was started with"}


def fit_to_context(app, model, messages, surface, emit):
    """Shorten in a stated order, and say what was taken.

    (a) the descriptive text first - a system prompt that repeats itself costs tokens and answers
        nothing; (b) then the tool list, which is the largest single block left; (c) and if it
        still does not fit it is sent as it is with `context_over` saying so, because a read that
        was shortened silently looks exactly like a complete one.
    """
    budget = context_budget(app, model, messages, surface)
    emit("log", {"event": "context_budget", **budget})
    if budget["fits"]:
        return messages, surface
    trimmed, removed = [], 0
    for message in messages:
        content = message.get("content")
        if message.get("role") == "system" and isinstance(content, str) and len(content) > 1200:
            removed += len(content) - 1200
            message = dict(message, content=content[:1200] + "\n[the rest of this instruction was left out to fit the model's context]")
        trimmed.append(message)
    if removed:
        emit("log", {"event": "prompt_shortened", "chars_removed": removed,
                     "why": "the request did not fit the local model's context, and the descriptive text is the part that repeats itself"})
        messages = trimmed
        budget = context_budget(app, model, messages, surface)
        emit("log", {"event": "context_budget", **budget})
        if budget["fits"]:
            return messages, surface
    if surface is not None:
        emit("log", {"event": "tools_dropped", "tools": budget["tools"],
                     "used": budget["used"], "limit": budget["limit"],
                     "why": "the request is larger than the local model's context even after the descriptive text was shortened, and the tool list is the largest block left"})
        surface = None
        budget = context_budget(app, model, messages, surface)
        emit("log", {"event": "context_budget", **budget})
    if not budget["fits"]:
        emit("log", {"event": "context_over", "used": budget["used"], "limit": budget["limit"],
                     "why": "the request still does not fit and it is sent as it is: the read it carries is not shortened silently, because a shortened read looks like a complete one"})
    return messages, surface


def local_can_answer(app, tried) -> bool:
    """The machine's own model is on disk, ready, and not tried yet in this turn.

    Asked where the keyless chain has run out: a model that is here and has not been asked is a
    better answer than a sentence telling the person to go and set one up.
    """
    local = getattr(app, "local_runtime", None)
    if local is None:
        return False
    model = str(getattr(local, "model_id", "") or "")
    if not model or model in (tried or set()):
        return False
    try:
        return bool(local.artifacts_ready())
    except Exception:  # noqa: BLE001 - a runtime that cannot say is not ready
        return False



# True while local steps have been taken with no network and no provider has answered since.
# It is what turns the next provider answer into the `resumed_at` line of the review record.
_LOCAL_WORK_AWAITING_REVIEW = False


def _last_user_text(messages) -> str:
    """The words the person wrote, for the record: the last user message, flattened."""
    for message in reversed(list(messages or [])):
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return " ".join(str(part.get("text") or "") for part in content
                            if isinstance(part, dict))
    return ""


def _provider_hint(app) -> str:
    """Which provider would have answered if the network had been there: the first verified one."""
    try:
        for row in app.provider_rows():
            if row.get("configured") and (row.get("key_state") or {}).get("state") == "verified":
                return str(row.get("id") or "")
    except Exception:   # noqa: BLE001 - a hint is a hint, never a failure
        return ""
    return ""


def hub_decision(app, question: str, *, budget: float | None = None) -> dict:
    """What the hub contributed to this answer, and which of the five states it is in.

    A cold index is built in the background. The question waits for it only up to a budget, and
    when the budget runs out the state is `timed_out` - never `no_match`, because telling a person
    there was no match while the base was still being read is a lie they cannot detect.
    """
    import threading
    index = getattr(app, "hub_index", None)
    if index is None:
        return {"state": "not_configured", "attached": [], "note": "", "error": ""}
    budget = float(getattr(settings, "hub_budget_seconds", 8.0) if budget is None else budget)
    built = bool(index.meta.get("files"))
    if index.is_stale() and not app.hub_building:
        app.hub_building = True
        done = threading.Event()

        def build():
            try:
                index.refresh()
            except Exception:
                pass
            finally:
                app.hub_building = False
                done.set()

        threading.Thread(target=build, daemon=True).start()
        if not built:
            done.wait(timeout=budget)
            built = bool(index.meta.get("files"))
            if not built:
                return {"state": "timed_out", "attached": [],
                        "note": "The knowledge base is still being read, so this answer may not use "
                                "it. Say so if the question needs the hub.", "error": ""}
    try:
        hits = index.search(question)
    except HubError as exc:
        return {"state": "error", "attached": [], "note": "", "error": redact(str(exc))}
    if not hits:
        return {"state": "no_match", "attached": [],
                "note": "The knowledge hub was searched and has no match for this question. If the "
                        "answer needs the hub, say that it has no match rather than answering from "
                        "general knowledge.", "error": ""}
    lines = ["The knowledge hub matched these passages. Use them, and name the file each fact came "
             "from, with where in it the passage sits:"]
    for hit in hits:
        # Where in the document, in a unit the document really has: a page only where it carries
        # page breaks, a line range and its heading otherwise. Never a page invented for a .txt.
        lines.append(f"- {hit['file']}{where_in(hit.get('locator') or {})}: {hit['excerpt']}")
    return {"state": "attached", "attached": hits, "note": "\n".join(lines), "error": ""}


STATE_ALIAS = {"verified": "verified", "gated_login": "gated", "one_step_short": "gated",
              "homepage_only": "homepage_only", "no_link": "no_link",
              # The local model is not a key route at all: it is a file on this machine.
              "local": "local"}


# ---- the backup surface ----
#
# The app's own data has one copy, so the copy is a route rather than a folder a person is told
# about. Everything here goes through `continuum_mcp.backup`, which owns what a backup is: the
# manifest with a fingerprint per file, the encrypted key container, the copy taken before a
# restore writes, and the rule that no backup is ever deleted. The routes only name a folder and
# answer with what the module measured.

BACKUP_FOLDER_PREFIX = "continuum-backup-"


def backup_root(data_dir) -> Path:
    """Where this app's backups live: beside the data folder, never inside it."""
    return Path(data_dir).parent / "backups"


def _backup_folder(data_dir, name) -> Path:
    """The named backup, and a refusal for any name that could reach outside the folder."""
    from .backup import BackupError
    text = str(name or "")
    if not text.startswith(BACKUP_FOLDER_PREFIX) or "/" in text or "\\" in text or ".." in text:
        raise BackupError(f"{text!r} is not the name of a backup in this app's backups folder")
    folder = backup_root(data_dir) / text
    if not folder.is_dir():
        raise BackupError(f"there is no backup called {text} in {backup_root(data_dir)}")
    return folder


def backup_list(data_dir) -> dict:
    """Every backup on disk, newest last, read from each one's own manifest."""
    root = backup_root(data_dir)
    rows = []
    if root.is_dir():
        for folder in sorted(p for p in root.iterdir() if p.is_dir()):
            manifest_path = folder / "manifest.json"
            if not manifest_path.is_file():
                rows.append({"folder": folder.name, "readable": False,
                             "why": "no manifest.json in the folder"})
                continue
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception as why:  # noqa: BLE001 - a manifest that will not parse is a fact
                rows.append({"folder": folder.name, "readable": False, "why": str(why)})
                continue
            rows.append({"folder": folder.name, "readable": True,
                         "created": manifest.get("created"),
                         "file_count": manifest.get("file_count"),
                         "file_bytes": manifest.get("file_bytes"),
                         "secrets": (manifest.get("secrets") or {}).get("count", 0),
                         "note": manifest.get("note", "")})
    return {"root": str(root), "count": len(rows), "backups": rows}


def backup_create(data_dir, body) -> dict:
    from .backup import create
    manifest = create(data_dir, backup_root(data_dir),
                      note=str((body or {}).get("note") or ""))
    return {"folder": manifest["folder"], "created": manifest["created"],
            "file_count": manifest["file_count"], "file_bytes": manifest["file_bytes"],
            "secrets": manifest["secrets"]["count"], "seconds": manifest["seconds"],
            "root": str(backup_root(data_dir)),
            # Where the key is, never the key. Without it the keys cannot be restored and the
            # rest of the backup still can, which the manifest itself says.
            "key_file": manifest["secrets"]["key_file"]}


def backup_verify(data_dir, body) -> dict:
    from .backup import verify
    return verify(_backup_folder(data_dir, (body or {}).get("folder")))


def backup_restore(data_dir, body) -> dict:
    from .backup import BackupError, restore
    body = body or {}
    if body.get("confirm") is not True:
        raise BackupError("a restore replaces the files the backup holds, so it needs "
                          "\"confirm\": true in the request")
    return restore(_backup_folder(data_dir, body.get("folder")), data_dir)


def _backup_data_dir(app) -> Path:
    return Path(getattr(app, "data_dir", None) or settings.data_dir)


class ApiApp:
    """Holds the pieces the HTTP layer serves; the shell never sees a key or a raw provider object."""

    def __init__(self, *, providers_path, key_store, run_log, permissions, panel, model_caller,
                 catalog=None, clarifier=None, version: str = VERSION, key_states=None,
                 prober=None, collector=None, local_runtime=None):
        self.providers = load_providers(providers_path)
        self.by_id = {p["id"]: p for p in self.providers}
        # The one provider with no key and no account: a model file on this machine, run by
        # this engine. Absent when the engine was built without it, and then nothing below
        # behaves any differently than before it existed.
        self.local_runtime = local_runtime
        # The program's own tools, built once, offered on every chat request. This is the
        # wiring the chat never had: without it the answer to "draw me that" was a model
        # saying it could not draw, whatever its size.
        self._chat_tools = None
        self._chat_catalogue = None
        self.key_store, self.run_log, self.permissions = key_store, run_log, permissions
        self.panel, self.model_caller, self.catalog, self.clarifier = panel, model_caller, catalog, clarifier
        self.key_states = key_states or KeyStateRegistry()
        self.prober = prober or self._probe_with_httpx
        self.collector = collector or Collector(Path(getattr(run_log, "dir", Path("data/run_log"))) / "collector")
        self.version = version
        # One reader, built from the one configuration value. None when no hub is configured, and
        # then the retrieval step does nothing and says nothing.
        # A link when one is set, otherwise the folder this machine owns. Both answer the same
        # three calls, so everything downstream is unchanged; None only when there is nothing to
        # read, and then the hub says `not_configured` rather than pretending it searched.
        if hub_url := getattr(settings, "hub_url", ""):
            self.hub = HubReader(hub_url)
        else:
            self.hub = local_hub(getattr(settings, "knowledge_dir", Path("./data/knowledge")))
        # The index is what makes the first question of a session fast. It is built in the
        # background on first use, and a question never waits longer than the budget for it.
        self.hub_index = None
        self.hub_building = False
        if self.hub is not None:
            from .knowledge.hub_index import HubIndex
            self.hub_index = HubIndex(self.hub, data_dir=Path(settings.data_dir) / "hub",
                                      progress=lambda _m: None)
        self.started_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        # The epoch this process started, so /health answers how long it has run
        # instead of printing a zero it never computed.
        self.started_ts = time.time()
        # The keyless chain, counted once at start. "Two of two answer" said in a message is a
        # measurement of one moment; the same number written beside the run is a measurement
        # with a date on it, and tomorrow's 1 of 2 is then visible instead of assumed. It runs
        # on its own thread so a slow provider cannot hold the first screen, and it writes one
        # line either way - a probe that answers nothing writes that too.
        self.keyless_probe: dict = {}
        if os.environ.get("CONTINUUM_NO_KEYLESS_PROBE") != "1":
            threading.Thread(target=self._probe_keyless, daemon=True).start()

    def _probe_keyless(self) -> None:
        """One tiny request per chain entry, and one line in the run log: the count."""
        from . import keyless
        try:
            counts = keyless.answering()
        except Exception as exc:  # a probe that breaks is a fact about the probe, written down
            self.keyless_probe = {"answered": 0, "asked": 0,
                                  "error": redact(f"{type(exc).__name__}: {exc}")}
            self.run_log.append({"event": "keyless_probe", **self.keyless_probe})
            return
        answered, asked, good, why = counts
        self.keyless_probe = {"answered": answered, "asked": asked, "answering": good, "why": why}
        self.run_log.append({"event": "keyless_probe", "answered": answered, "asked": asked,
                             "answering": good, "why": why,
                             "line": keyless.answering_line(counts)})

    def definitions(self) -> dict:
        """What has been named by hand, and the kinds a name can be."""
        return {"ok": True, "definitions": definitions.load(), "kinds": definitions.KINDS}

    def define(self, body: dict) -> dict:
        entry = definitions.define(body.get("key", ""), body.get("term", ""),
                                   body.get("kind", "other"), body.get("note", ""))
        return {"ok": True, "definition": entry}

    def chat_tools(self):
        """The registry a chat request offers. None means no tools are wired at all."""
        if self._chat_tools is None:
            from .agent.chat_tools import chat_registry
            self._chat_tools = chat_registry(full=self.chat_catalogue())
        return self._chat_tools

    def chat_catalogue(self):
        """Every tool a chat turn may reach, which is what code mode searches and dispatches into.

        Built once and shared with `chat_tools`, so the five fixed tools and the two code-mode
        tools are views of one registry rather than two lists that can drift apart.
        """
        if self._chat_catalogue is None:
            from .agent.chat_tools import chat_catalogue
            self._chat_catalogue = chat_catalogue()
        return self._chat_catalogue

    def solid(self, body: dict) -> dict:
        """Route drawing and explicit polygon requests without confusing the two."""
        if "path" in body:
            if any(key in body for key in ("points", "holes", "z0", "z1")):
                raise SolidRefused("mixed_solid_input", "Choose a drawing or explicit polygon inputs, not both.")
            path = body["path"]
            if not isinstance(path, str) or not path.strip():
                raise SolidRefused("no_path", "Choose a drawing before making a solid.")
            # The app already builds its named wall bodies from this canonical drawing.
            # Do not replace that path with an extrusion of the footprint or a default height.
            return {"ok": True, "kind": "drawing", "drawing": read_drawing(path)}
        return extrude(body.get("points") or [], body.get("holes") or [],
                       float(body.get("z0", 0.0)), float(body.get("z1", 3000.0)))

    def progress(self, request: str) -> dict:
        """What a read with this id is doing: its stage, its count, and when it last spoke.

        The page polls this while its geometry request is still open. The answer says nothing
        about whether the read will succeed - it says where the read is, which is the question a
        blank canvas cannot answer.
        """
        from . import progress as progress_module
        return progress_module.read(request)

    def geometry(self, path: str, request: str = "") -> dict:
        """The Core page's one read: a drawing file -> canonical model + verify.

        The path is remembered here, because it is the answer to the question «ارسم موديل» would
        otherwise have to ask: the drawing on the Core page is the drawing in front of him, and
        asking which one when it is already on the screen is a question with one answer. Only a
        read that worked is remembered - a refused path leaves the previous drawing standing.
        """
        got = read_drawing(path, request=request)
        # The path that arrived and what came back with it, printed where the answer is handed
        # over: the shell read four sheets while the same function read five in process, and the
        # only place that difference can be seen is here.
        if True:
            import os as _os, sys as _sys
            _sh = got.get("sheets") or {}
            print(f"geometry: path={path!r} sheets={_sh.get('count')} "
                  f"names={[x.get('layout') for x in (_sh.get('sheets') or [])]} "
                  f"reader={got.get('reader_commit')} cached={got.get('cached')}",
                  file=_sys.stderr, flush=True)
        self.last_core_drawing = str(path or "")
        return got

    def preview(self, path: str) -> dict:
        """A drawing this build cannot turn into lines -> the preview picture it carries.

        A Revit model keeps a small image of itself, and it is readable without Revit. A page
        that shows that picture has shown the person their file; a page that shows only a
        refusal has shown them a wall. The geometry is still not read, and the answer says so.
        """
        import base64

        from .reader.compound import preview_of, rvt_facts

        named = (path or "").strip()
        if not named:
            raise GeometryRefused("no_path", "no drawing was named: call /v1/preview?path=<file>")
        if not Path(named).exists():
            raise GeometryRefused("not_found", f"there is no file at {named}")
        found = preview_of(named)
        if not found or not found.get("bytes"):
            raise GeometryRefused(
                "no_preview",
                f"{Path(named).name} carries no preview image this build can read "
                f"(streams: {', '.join((found or {}).get('streams') or []) or 'none'})")
        return {"ok": True, "name": Path(named).stem, "kind": found["kind"],
                "stream": found["stream"],
                "png_base64": base64.b64encode(found["bytes"]).decode("ascii"),
                "bytes": len(found["bytes"]),
                "facts": rvt_facts(named)}

    def provider_rows(self) -> list:
        described = self.key_store.describe()
        stored = set(described.get("providers", []))
        # A provider is callable when it has answered a call. The key, the base URL and the
        # OpenAI-compatible flag are what makes a row *configured* for calls; none of them is
        # evidence that the provider answers, and a count of them is a count of predictions.
        # A run-log row counts as an answered call only when the caller recorded that a completion
        # came back. A 200 that carried a block page is a 200, not an answer.
        answered = {row.get("provider") for row in self.run_log.read(limit=10000)
                    if row.get("event") == "model_call" and row.get("answered") is True}
        out = []
        for p in self.providers:
            row = dict(p)
            row["has_key"] = p["id"] in stored
            row["configured"] = bool(row["has_key"] and p.get("api_base") and p.get("openai_compatible") == "yes")
            state = self.key_states.state(p["id"], has_key=row["has_key"])
            row["key_state"] = state
            # `callable` is one claim with one source: a call that really happened. Two records can
            # carry that evidence - the run log's model_call rows, and the key-state registry,
            # which reaches "verified" only through record_call (a real probe or a real chat
            # completion; nothing sets it from configuration). Neither a stored key nor the
            # OpenAI-compatible flag may produce it, so the flag cannot make a provider callable.
            # Last call wins: a key state of "verified" means the most recent call answered, and a
            # later failure downgrades it. The run log is the fallback for a path that called the
            # provider without touching the registry, and only while the state is still unexercised.
            state_name = state.get("state")
            row["callable"] = bool(state_name == "verified" or
                                   (state_name == "stored_unverified" and p["id"] in answered))
            # The ladder, so a screen can say which rung a provider is on instead of
            # guessing from three flags. `usable` is true only on "answered": a stored
            # key, an endpoint and a model list are all true of a provider that has
            # never produced a completion, and calling that "working" is the defect.
            listed = (((self.catalog or {}).get(p["id"]) or {}).get("live_models") or [])
            row["use_state"] = ladder_state(
                registered=bool(p.get("id")),
                needs_key=bool(p.get("needs_key")),
                has_endpoint=bool(p.get("api_base")),
                has_key=row["has_key"],
                key_state=state_name or "not_configured",
                models_listed=bool(listed),
                answered=bool(p["id"] in answered),
                down=bool(p.get("down")),
                supported=p.get("supported", True) is not False,
            )
            row["fingerprint_scheme"] = described.get("fingerprint_scheme", "sha256-8")
            if row["has_key"]:
                try:
                    row["fingerprint"] = self.key_store.fingerprint(p["id"])
                except (KeyStoreError, AttributeError):
                    # A store that cannot name a fingerprint is a store that has none to give.
                    # Reading the list must not turn that into a 500 for every row.
                    pass
            # The shell matches verified / gated / homepage_only. `state` keeps the four internal
            # states apart; `state_alias` is the wire name the shell matches. Both are sent so a
            # caller can use the coarse name without us collapsing two facts into one.
            row["state_alias"] = STATE_ALIAS.get(row.get("state"), row.get("state"))
            out.append(row)
        local = self.local_row(answered)
        if local is not None:
            out.append(local)
        return out

    def local_row(self, answered: set | None = None) -> dict | None:
        """The keyless provider, described from the runtime's own state rather than guessed.

        `configured` means "this can answer now" and for a keyless row that is the model
        being loaded, never a stored key. `callable` keeps its single meaning - a call that
        really came back with a completion - so a local model nobody has asked yet is not
        advertised as working.
        """
        runtime = self.local_runtime
        if runtime is None:
            return None
        status = runtime.status()
        if answered is None:
            answered = {row.get("provider") for row in self.run_log.read(limit=10000)
                        if row.get("event") == "model_call" and row.get("answered") is True}
        ready = status.get("state") == "ready"
        return {
            "id": LOCAL_PROVIDER_ID, "name": LOCAL_PROVIDER_NAME, "homepage": "", "key_url": None,
            "api_base": status.get("base_url") or "", "state": "local",
            "openai_compatible": "yes", "has_key": False, "keyless": True,
            "configured": bool(ready), "callable": LOCAL_PROVIDER_ID in answered,
            "fingerprint_scheme": "", "state_alias": "local",
            "default_model": status.get("model"), "local": status,
        }

    def check_provider(self, provider: str) -> dict:
        """One cheap real call, recorded. This is what turns `callable` into a measurement."""
        row = self.by_id[provider]
        if provider not in set(self.key_store.describe().get("providers", [])):
            raise KeyError(f"No key stored for provider {provider!r}.")
        result = self.prober(row) or {}
        # A probe answers "does this key authenticate?", which is not "did a completion come back".
        # It is recorded as its own fact and cannot downgrade a key that has an answered call.
        # The provider's own words travel with the state so the page can show what the provider
        # said rather than a translation of it. They are redacted at the source.
        # Redacted against the key actually stored, not just against a token-shaped pattern: a
        # prober is a seam, and a provider that echoes the key in its error body would otherwise
        # carry it straight to the page. The key is read here and goes nowhere else.
        try:
            stored = self.key_store.load(provider)
        except Exception:
            stored = ""
        # Two filters, because one is not enough: `_redact` knows the stored key by value and
        # the token shapes this route can meet, and `security.redaction.redact` is the filter the
        # rest of the product trusts - it knows ghp_/AIza/xoxb-, a bare 32-hex string, and
        # "token: value". A provider that echoes one of those in its error body must not put it
        # on the page or in the run log, so both run on this path.
        words = _redact(redact(result.get("message") or ""), stored)
        state = self.key_states.record_check(provider, status=result.get("status"),
                                             error_code=result.get("error_code", ""),
                                             latency_ms=result.get("latency_ms"),
                                             message=words)
        self.run_log.append({"event": "key_check", "provider": provider,
                             "status": result.get("status"), "state": state["state"],
                             "message": words})
        self.collector.record("key_check", {"provider": provider, "state": state["state"],
                                            "status": result.get("status")})
        return state

    def provider_models(self, provider: str) -> dict:
        """The models a provider lists, cached for five minutes.

        A failure is reported as a failure: an empty list plus the reason, so the
        shell can say "the provider did not answer" instead of "there are no
        models". Nothing here formats a key.
        """
        import time

        cache = getattr(self, "_models_cache", None)
        if cache is None:
            cache = self._models_cache = {}
        hit = cache.get(provider)
        if hit and time.time() - hit[0] < 300:
            return hit[1]
        row = self.by_id.get(provider) or {}
        base = (row.get("api_base") or "").rstrip("/")
        out = {"ok": True, "provider": provider, "models": [], "error": ""}
        if not base:
            out["error"] = "no_api_base"
            return out
        # No key stored is not a failure of the provider: it is the first step not taken yet,
        # and the page says that instead of printing the name of an exception class.
        try:
            stored = set(self.key_store.describe().get("providers", []))
        except Exception:
            stored = set()
        if provider not in stored:
            out["error"] = "no_key"
            return out
        try:
            import httpx

            key = self.key_store.load(provider)
            with httpx.Client(timeout=20.0) as client:
                response = client.get(base + "/models",
                                      headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
            if response.status_code != 200:
                out["error"] = f"http_{response.status_code}"
            else:
                body = response.json()
                rows = body.get("data") if isinstance(body, dict) else body
                models = []
                seen_ids = set()
                for item in rows or []:
                    name = item.get("id") if isinstance(item, dict) else item
                    # Compared on the trimmed, case-folded id: a provider that lists
                    # "aimlapi/x" and "aimlapi/X " is listing the same model twice, and a
                    # picker that shows it twice is noise however the bytes differ.
                    # Normalised past the bytes: lower case, and everything that is not a
                    # letter or a digit dropped, so an invisible character or a different
                    # hyphen in a provider's own list cannot produce two rows a person reads as
                    # the same model.
                    seen_key = ("".join(ch for ch in name.casefold() if ch.isalnum())
                                if isinstance(name, str) else "")
                    if isinstance(name, str) and name.strip() and seen_key not in seen_ids:
                        # A provider may list the same id more than once - aimlapi does, three
                        # times for one deepseek entry. A picker that shows the same model three
                        # times is noise, so the list is deduplicated here, keeping the first
                        # occurrence. The count then matches what the list holds.
                        seen_ids.add(seen_key)
                        models.append({"id": name.strip()})
                models.sort(key=lambda m: m["id"])
                out["models"] = models
                if not models:
                    out["error"] = "empty_list"
        except Exception as exc:
            out["error"] = type(exc).__name__
        # Only a real list is kept. A failure is not cached: a key stored a moment
        # later must be able to answer without waiting five minutes for a stale
        # "no key" to expire.
        if out["models"]:
            cache[provider] = (time.time(), out)
        return out

    def _provider_words(response, secret: str = "") -> str:
        """What the provider itself said, in its own words, with the key taken out.

        The page shows this line to the person instead of a paraphrase: "Incorrect API key
        provided" is the provider naming the problem, and our wording would be a guess about
        whose problem it is. A key must never appear in it, so the stored key is removed if
        the provider echoed it and anything shaped like a bearer token goes too. The text is
        capped: a provider's stack trace is not a status line.
        """
        text = ""
        try:
            body = response.json()
        except Exception:
            body = None
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict):
                text = str(err.get("message") or err.get("code") or "")
            elif isinstance(err, str):
                text = err
            if not text:
                for field in ("message", "detail", "error_description", "msg", "error_message"):
                    if isinstance(body.get(field), str) and body[field].strip():
                        text = body[field]
                        break
        if not text:
            try:
                text = str(response.text or "")
            except Exception:
                text = ""
        return _redact(text, secret)

    def _probe_with_httpx(self, row: dict) -> dict:
        import time
        import httpx
        base = (row.get("api_base") or "").rstrip("/")
        if not base:
            return {"status": None, "error_code": "no_api_base"}
        started = time.time()
        key = ""
        try:
            key = self.key_store.load(row["id"])
            with httpx.Client(timeout=20.0) as client:
                response = client.get(base + "/models",
                                      headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
            status = response.status_code
            words = self._provider_words(response, key)
            if 200 <= status < 300:
                # A pass is not a sentence the provider wrote, so the line carries the measured
                # fact instead: how many models came back on this key. An empty list is stated
                # as zero rather than dressed up as success.
                try:
                    counted = len(response.json().get("data") or [])
                except Exception:
                    counted = 0
                words = f"{counted} models"
            return {"status": status, "latency_ms": round((time.time() - started) * 1000),
                    "message": words}
        except Exception as exc:
            # The exception's own words, not just its type: "Connection refused" and "Name or
            # service not known" are different problems for the person reading the page. It is
            # redacted like any other provider text, because a URL can carry a query string.
            return {"status": None, "error_code": type(exc).__name__,
                    "message": _redact(f"{type(exc).__name__}: {exc}", key),
                    "latency_ms": round((time.time() - started) * 1000)}


def _write_session(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
            pid = int(old.get("pid") or 0)
            if pid and pid != os.getpid() and _alive(pid):
                raise RuntimeError(f"Continuum is already running (pid {pid}); refusing to overwrite session.json.")
        except (ValueError, OSError):
            pass
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _alive(pid: int) -> bool:
    """Kept for its callers; the platform-correct answer lives in `_pid_alive`.

    The old body was `os.kill(pid, 0)`, which on Windows terminates the process
    it was asked about.
    """
    return _pid_alive(pid)


def _read_session(path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _pid_alive(pid) -> bool:
    """Whether a session file's pid still exists.

    On Windows `os.kill(pid, 0)` is NOT a liveness check: it calls
    TerminateProcess, so asking whether the engine was alive killed it. The
    question is asked with OpenProcess + GetExitCodeProcess there, and only the
    POSIX branch uses signal 0.
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            # Absence of a handle is not absence of a process. A process owned by
            # another user answers ACCESS_DENIED, which means it is alive and must
            # not be overwritten; only INVALID_PARAMETER means the pid is gone.
            ERROR_ACCESS_DENIED = 5
            denied = ctypes.get_last_error() == ERROR_ACCESS_DENIED
            if denied:
                # Said out loud, because this answer protects a live session file:
                # the process exists under another user and must not be overwritten.
                import logging

                logging.getLogger("continuum.http").info(
                    "pid %s answered ACCESS_DENIED: it is alive, its session file is left alone", pid
                )
            return denied
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


class ApiServer:
    def __init__(self, app: ApiApp, *, port: int = 0, session_path: Path | None = None):
        self.app = app
        self.token = secrets.token_urlsafe(32)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), self._handler())
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.session_path = Path(session_path) if session_path else None
        if self.session_path is not None:
            self.app.session_path = self.session_path
        self.info = {"port": self.port, "pid": os.getpid(), "version": app.version, "token": self.token,
                     "endpoint": f"http://127.0.0.1:{self.port}", "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}

    def start(self) -> dict:
        if self.session_path is not None:
            previous = _read_session(self.session_path)
            if previous and not _pid_alive(previous.get("pid")):
                # A session file left by a dead process points at a port nobody listens on. Say so
                # instead of overwriting it in silence and leaving a shell to guess why it failed.
                print(f"replacing a stale session file: pid {previous.get('pid')} is gone",
                      flush=True)
            _write_session(self.session_path, self.info)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self.info

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        # The model is a child of this process: leaving it running would hold its memory after
        # the app has closed, which is the sort of thing that gets blamed on "the laptop".
        local = getattr(self.app, "local_runtime", None)
        if local is not None:
            local.stop()
        if self.session_path is not None and self.session_path.exists():
            try:
                if json.loads(self.session_path.read_text()).get("pid") == os.getpid():
                    self.session_path.unlink()
            except (ValueError, OSError):
                pass

    # ---- request handling -------------------------------------------------
    def _handler(self):
        app, token = self.app, self.token

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_a):  # never write request lines anywhere
                pass

            # helpers
            def _send(self, code: int, payload: dict, ctype: str = "application/json"):
                # Every line that leaves the engine goes through the one filter that knows the
                # secret shapes, not only the failures: the success path was the way out that
                # nobody was watching. The cost is that a reply quoting something that looks
                # like a credential comes back redacted, which is the side to err on.
                body = json.dumps(redact_obj(payload), ensure_ascii=False).encode("utf-8")
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    # The client is gone; there is nobody to hand this response to, and
                    # a traceback here only buries the real one.
                    pass

            def _fail(self, code: int, err: str, message: str, extra: dict | None = None):
                # The error path is a place a secret can surface too, so it is
                # redacted like every other line that leaves the engine.
                message = redact(str(message))
                payload = {"ok": False, "error": {"code": err, "message": message}}
                if extra:
                    payload.update(extra)
                self._send(code, redact_obj(payload))

            def _body(self) -> dict:
                # A chunked body has no Content-Length, and reading it as "no body" turned a
                # request the engine cannot parse into a request that looked empty. Say which.
                if (self.headers.get("Transfer-Encoding") or "").strip():
                    raise ValueError(
                        "Transfer-Encoding is not supported: send Content-Length with the body.")
                raw_length = self.headers.get("Content-Length") or 0
                try:
                    length = int(raw_length)
                except (TypeError, ValueError):
                    raise ValueError("Content-Length is not a number.")
                if length < 0:
                    raise ValueError("Content-Length is negative.")
                if not length:
                    return {}
                if length > MAX_BODY_BYTES:
                    # Refused before the read, so the body never reaches memory.
                    raise RequestTooLarge(
                        f"The request body is {length} bytes and the limit is {MAX_BODY_BYTES}.")
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise ValueError("The request body ended before its Content-Length.")
                try:
                    return json.loads(raw.decode("utf-8"))
                except Exception:
                    raise ValueError("Request body is not valid JSON.")

            def _authorised(self) -> bool:
                host = (self.headers.get("Host") or "")
                expected = f"127.0.0.1:{self.server.server_address[1]}"
                if host != expected:
                    self._fail(403, "unauthorized", "Host is not the local loopback address.")
                    return False
                if self.headers.get("Authorization") != f"Bearer {token}":
                    self._fail(401, "unauthorized", "Missing or wrong bearer token.")
                    return False
                return True

            def _route(self):
                return [s for s in urlsplit(self.path).path.split("/") if s]

            def do_GET(self):
                if not self._authorised():
                    return
                try:
                    self._get()
                except Exception as exc:
                    self._error(exc)

            def do_POST(self):
                if not self._authorised():
                    return
                try:
                    self._post()
                except ClientGone:
                    # The window closed. There is no response to write and no failure to
                    # record; the chat loop already logged it as a disconnect.
                    pass
                except Exception as exc:
                    if getattr(self, "_sse_open", False):
                        # The turn raised after its headers went out. `_fail` would try to write
                        # an HTTP status into an open stream, and the window would be left with
                        # neither `done` nor `error` - a chat that waits forever. One error
                        # event, in the shape the turn's own failures use, and then out.
                        app.run_log.append({"event": "stream_ended_with_an_error_event",
                                            "error": redact(f"{type(exc).__name__}: {exc}")})
                        try:
                            payload = {"event": "error", "code": "provider_error",
                                       "message": "الموديل ما ردّش. جرّب تاني، أو غيّر الموديل من زر «تلقائي».",
                                       "detail": redact(f"{type(exc).__name__}: {exc}")}
                            self.wfile.write(("data: " + json.dumps(payload, ensure_ascii=False)
                                              + "\n\n").encode("utf-8"))
                            self.wfile.flush()
                        except Exception:  # noqa: BLE001 - the window may already be gone
                            pass
                        return
                    self._error(exc)

            def _error(self, exc):
                for cls, (code, name) in CODES.items():
                    if isinstance(exc, cls):
                        self._fail(code, name, redact(str(exc)))
                        return
                if isinstance(exc, RequestTooLarge):
                    self._fail(413, "request_too_large", redact(str(exc)))
                    return
                if isinstance(exc, PanelSizeError):
                    # Its own type, not a phrase inside the message: the code used to be picked by
                    # searching the text for "between one and ten models", so any honest rewording
                    # of the refusal silently became a generic bad_request.
                    self._fail(400, "bad_panel_size", redact(str(exc)))
                    return
                if isinstance(exc, ValueError):
                    self._fail(400, "bad_request", redact(str(exc)))
                    return
                if isinstance(exc, RuntimeError) and "awaiting approval" in redact(str(exc)):
                    self._fail(409, "run_not_awaiting_approval", redact(str(exc)))
                    return
                self._fail(500, "provider_error", redact(f"{type(exc).__name__}: {exc}"))

            def _get(self):
                parts, query = self._route(), parse_qs(urlsplit(self.path).query)
                if parts == ["health"]:
                    # The shell's contract probes /health; refusing it told a live engine it was dead.
                    parts = ["v1", "health"]
                if parts[:1] != ["v1"]:
                    return self._fail(404, "not_found", "Unknown path.")
                rest = parts[1:]
                if rest == ["backup"]:
                    return self._send(200, {"ok": True, **backup_list(_backup_data_dir(app))})
                if rest == ["health"]:
                    session = _read_session(app.session_path) if app.session_path else {}
                    return self._send(200, {"ok": True, "version": app.version,
                                            "uptime_s": max(0, int(time.time() - app.started_ts)),
                                            "started_at": app.started_at,
                                            "session_pid": session.get("pid"),
                                            "session_pid_alive": _pid_alive(session.get("pid")),
                                            # Which store this process actually reads. A run once
                                            # picked up a key from a default path nobody chose; the
                                            # path is answerable here without reading the code. The
                                            # path only, never a key.
                                            "key_store_path": str(getattr(app.key_store, "dir", ""))})
                if rest in (["utcp"], ["utcp", "manual"]):
                    # The tool registry, published as a UTCP manual. Data from the same
                    # registry the MCP server is built from, so a client that reads this
                    # cannot be told about a tool that does not exist, or miss one that does.
                    from .server import utcp_manual
                    return self._send(200, utcp_manual())
                if rest == ["providers"]:
                    rows = app.provider_rows()
                    return self._send(200, {"ok": True, "providers": rows,
                                            "callable_now": sum(1 for r in rows if r["callable"])})
                if len(rest) == 3 and rest[0] == "providers" and rest[2] == "models":
                    # The provider's own model list, asked once and kept for a few
                    # minutes. A provider that refuses, or a network that is down, is
                    # an empty list with the reason beside it - never a 500 and never
                    # a list invented here. No key ever leaves this method.
                    provider = rest[1]
                    if provider not in app.by_id:
                        return self._fail(404, "no_provider", f"No provider {provider}.")
                    # Ungated on purpose, by Amr's decision that what he presses runs by default
                    # (todo-01M9ZR23VXGDGC6CRBJ0BNY3P0): this is the refresh he presses on the
                    # Settings page, about his own key, and refusing it until the automation
                    # setting is on would take a page away from him. The gated path is an
                    # ordinary run, which spends on its own without him pressing anything.
                    return self._send(200, app.provider_models(provider))
                if rest == ["local"]:
                    runtime = app.local_runtime
                    if runtime is None:
                        return self._fail(404, "not_found", "This engine has no local runtime.")
                    return self._send(200, {"ok": True, "local": runtime.status()})
                if rest == ["audio", "state"]:
                    # The same answer POST /v1/audio/state gives, served as the read it is: what
                    # the voice registry names and whether the file it names is on this machine.
                    # Nothing is loaded, nothing is chosen, and no key is touched. A client that
                    # cannot read this without a POST cannot tell "no model installed" from
                    # "model installed and broken" before spending a minute on a transcription.
                    return self._send(200, {"ok": True, **voice.describe(settings)})
                if rest == ["history"]:
                    session_id = (query.get("session_id") or [""])[0]
                    since = (query.get("since") or [""])[0]
                    return self._send(200, {"ok": True,
                                            "records": app.collector.read(session_id=session_id, since=since),
                                            "sessions": app.collector.sessions() if not session_id else []})
                if rest == ["log"]:
                    since = (query.get("since") or [""])[0]
                    rows = app.run_log.read(limit=10000)
                    if since:
                        rows = [r for r in rows if str(r.get("ts", "")) >= since]
                    body = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    return self.wfile.write(body)
                if rest == ["definitions"]:
                    return self._send(200, app.definitions())
                if rest == ["preview"]:
                    # A drawing this build cannot draw as lines, but that carries a picture of
                    # itself: a Revit model's own preview. The refusal for its geometry still
                    # stands; this is what the page shows beside it.
                    named = (query.get("path") or [""])[0]
                    try:
                        return self._send(200, app.preview(named))
                    except GeometryRefused as refused:
                        return self._fail(422, refused.code, refused.message)
                if rest == ["geometry", "progress"]:
                    # What the read is doing, while the read is still open: the page polls this
                    # and shows the stage. Without it a two-minute read is a blank canvas, and a
                    # wait that runs out cannot say where it stopped.
                    return self._send(200, app.progress((query.get("id") or [""])[0]))
                if rest == ["geometry"]:
                    # One drawing on this machine -> the canonical model the Core page draws.
                    # A refusal carries its reason, because a page that draws nothing for a
                    # DWG it cannot read is the defect this route exists to end.
                    named = (query.get("path") or [""])[0]
                    # The moment the request reached the server, printed before any work. Three
                    # different faults wear one sentence on the page - "cannot reach the engine"
                    # - and they need three different fixes:
                    #   no line here at all      the connection never arrived (port, process)
                    #   this line, no "reading"  the request arrived and no worker took it
                    #   both lines               the read started, and the wait is the read's
                    # The page cannot tell them apart; this line can, and it costs one print.
                    import sys as _sys, time as _time
                    print(f"geometry: arrived path={named!r} request={(query.get('request') or [''])[0]!r} "
                          f"at={_time.time():.3f}", file=_sys.stderr, flush=True)
                    try:
                        return self._send(200, app.geometry(named, (query.get("request") or [""])[0]))
                    except GeometryRefused as refused:
                        return self._fail(422, refused.code, refused.message)
                if rest == ["local-model"]:
                    # The one permanent link for the local model, and what it costs. The size
                    # and the parameter count come from the manifest's own pin: this row said
                    # "4B" about a 0.6B model because it was written before anything was pinned.
                    runtime = app.local_runtime
                    if runtime is None:
                        return self._fail(404, "not_found", "This engine has no local runtime.")
                    spec = runtime.spec
                    weights = runtime.weights_path
                    present = weights.exists() and weights.stat().st_size == int(spec["bytes"])
                    link = os.environ.get("CONTINUUM_LOCAL_MODEL_URL", "").strip() or str(spec.get("url") or "")
                    return self._send(200, {"ok": True,
                                            "url": link,
                                            "path": str(weights),
                                            "bytes": int(spec["bytes"]) if present else 0,
                                            "state": "ready" if present else "not_downloaded",
                                            "model": runtime.model_id,
                                            "params": str(spec.get("params") or ""),
                                            "models": runtime.available(),
                                            "note": "اختياري. مبيتحمّلش لوحده؛ بيتحمّل لما تختاره."})
                if rest == ["terms"]:
                    # One list, one place: the shell reads it, every model gets it, and a
                    # term the person adds here is in effect on the next call.
                    return self._send(200, {"ok": True, "terms": vocabulary.terms(),
                                            "note": vocabulary.vocabulary_note(),
                                            "prompt": vocabulary.transcription_prompt()})
                if rest == ["settings", "automation"]:
                    # The settings surface reads the one record it writes.
                    return self._send(200, {"ok": True, "automation": app.permissions.automation_records()})
                if len(rest) == 2 and rest[0] == "runs":
                    record = app.panel.get(rest[1])
                    return self._send(200, {"ok": True, "run": _run_view(record)})
                return self._fail(404, "not_found", "Unknown path.")

            def _post(self):
                parts = self._route()
                if parts[:1] != ["v1"]:
                    return self._fail(404, "not_found", "Unknown path.")
                rest = parts[1:]
                if rest[:1] == ["backup"]:
                    from .backup import BackupError
                    try:
                        if rest == ["backup"]:
                            return self._send(200, {"ok": True,
                                                    **backup_create(_backup_data_dir(app), self._body())})
                        if rest == ["backup", "verify"]:
                            return self._send(200, {"ok": True,
                                                    **backup_verify(_backup_data_dir(app), self._body())})
                        if rest == ["backup", "restore"]:
                            return self._send(200, {"ok": True,
                                                    **backup_restore(_backup_data_dir(app), self._body())})
                        return self._fail(404, "not_found", "Unknown backup path.")
                    except BackupError as refused:
                        return self._fail(409, "backup_refused", redact(str(refused)))
                if rest == ["definitions"]:
                    # A name given once, for a key the drawing carries. It applies to
                    # every later drawing with the same key, which is the rule.
                    try:
                        return self._send(200, app.define(self._body() or {}))
                    except ValueError as bad:
                        return self._fail(400, "bad_definition", str(bad))
                if rest == ["solid"]:
                    # A plan polygon from our own reader, extruded and checked. The kernel
                    # is an external program: when it is not on the machine the refusal
                    # names it, because an empty solid is worse than a missing one.
                    body = self._body() or {}
                    try:
                        return self._send(200, app.solid(body))
                    except (SolidRefused, GeometryRefused) as refused:
                        return self._fail(422, refused.code, refused.message)
                if len(rest) == 3 and rest[0] == "providers" and rest[2] == "key":
                    provider = rest[1]
                    if provider not in app.by_id:
                        raise KeyError(f"Unknown provider {provider!r}.")
                    body = self._body() or {}
                    # `key` is the field the shell's contract sends; `api_key` is ours. Both are
                    # accepted because refusing the contract's name is our bug, not the caller's.
                    api_key = body.get("api_key") or body.get("key") or ""
                    stored = app.key_store.save(provider, api_key)
                    getattr(app, "_models_cache", {}).pop(provider, None)
                    # A store that does not hand back a fingerprint must not turn a
                    # successful save into a 404 at the worst moment: fall back to the
                    # store's own reader, and to the store's own scheme name.
                    reader = getattr(app.key_store, "fingerprint", None)
                    fingerprint = stored.get("fingerprint") or (reader(provider) if callable(reader) else "")
                    scheme = (stored.get("fingerprint_scheme")
                              or getattr(app.key_store, "fingerprint_scheme", "sha256-8"))
                    state = app.key_states.record(provider, state="stored_unverified")
                    app.collector.record("key_saved", {"provider": provider,
                                                       "fingerprint": fingerprint, "scheme": scheme})
                    return self._send(200, {"ok": True, "provider": provider,
                                            "fingerprint": fingerprint, "fingerprint_scheme": scheme,
                                            "protection": stored.get("protection"),
                                            "key_state": state})
                if len(rest) == 3 and rest[0] == "providers" and rest[2] == "delete":
                    provider = rest[1]
                    if provider not in app.by_id:
                        return self._fail(404, "no_provider", "Unknown provider.")
                    if not hasattr(app.key_store, "delete"):
                        return self._fail(400, "bad_request", "This key store cannot delete keys.")
                    removed = app.key_store.delete(provider)
                    getattr(app, "_models_cache", {}).pop(provider, None)
                    state = app.key_states.record(provider, state="not_configured")
                    app.collector.record("key_deleted", {"provider": provider})
                    return self._send(200, {"ok": True, "provider": provider, "deleted": removed,
                                            "key_state": state})
                if len(rest) == 3 and rest[0] == "providers" and rest[2] == "check":
                    provider = rest[1]
                    if provider not in app.by_id:
                        raise KeyError(f"Unknown provider {provider!r}.")
                    return self._send(200, {"ok": True, "provider": provider,
                                            "key_state": app.check_provider(provider)})
                if rest == ["settings", "automation"]:
                    body = self._body() or {}
                    if "automatic" not in body:
                        raise ValueError("settings/automation needs an explicit 'automatic' true or false.")
                    record = app.permissions.set_automation(
                        automatic=bool(body.get("automatic")),
                        surface="settings",
                        chat_id=(body.get("chat_id") or None))
                    return self._send(200, {"ok": True, "record": record,
                                            "automation": app.permissions.automation_records()})
                if rest == ["audio", "transcribe"]:
                    # The screen records and asks; the engine owns which model
                    # answers and says what it needs when none is installed.
                    body = self._body() or {}
                    try:
                        result = voice.transcribe(body.get("audio_b64") or "",
                                                  body.get("language") or "auto", settings)
                    except voice.VoiceError as exc:
                        return self._fail(exc.status, exc.code, exc.message)
                    return self._send(200, {"ok": True, **result})
                # Live transcription. Additive: the whole-clip route above stays the only
                # thing that decides the final text, so a live line that misbehaves can be
                # switched off without touching what already works.
                if rest == ["audio", "stream", "open"]:
                    body = self._body() or {}
                    try:
                        out = voice_stream.open_session(settings, body.get("language") or "auto")
                    except voice_stream.StreamError as exc:
                        return self._fail(exc.status, exc.code, exc.message)
                    return self._send(200, {"ok": True, **out})
                if rest == ["audio", "stream", "feed"]:
                    body = self._body() or {}
                    try:
                        out = voice_stream.feed_session(settings, body.get("session") or "",
                                                        body.get("pcm_b64") or "")
                    except voice_stream.StreamError as exc:
                        return self._fail(exc.status, exc.code, exc.message)
                    return self._send(200, {"ok": True, **out})
                if rest == ["audio", "stream", "close"]:
                    body = self._body() or {}
                    try:
                        out = voice_stream.close_session(settings, body.get("session") or "")
                    except voice_stream.StreamError as exc:
                        return self._fail(exc.status, exc.code, exc.message)
                    return self._send(200, {"ok": True, **out})
                if rest == ["audio", "state"]:
                    return self._send(200, {"ok": True, **voice.describe(settings)})
                if rest == ["local", "prepare"]:
                    runtime = app.local_runtime
                    if runtime is None:
                        return self._fail(404, "not_found", "This engine has no local runtime.")
                    return self._send(200, {"ok": True, "local": runtime.prepare(wait=False)})
                if rest == ["local", "cancel"]:
                    # Stopping is the person's own act: the partial file goes with it, and
                    # the row returns to "not on this machine". Nothing else is touched.
                    runtime = app.local_runtime
                    if runtime is None:
                        return self._fail(404, "not_found", "This engine has no local runtime.")
                    return self._send(200, {"ok": True, "local": runtime.cancel()})
                if rest == ["local", "delete"]:
                    # Removing the local engine is the person's own act, and it answers with
                    # the bytes that actually came off the disk rather than the size the
                    # manifest advertises. Pressed twice, the second press answers zero.
                    runtime = app.local_runtime
                    if runtime is None:
                        return self._fail(404, "not_found", "This engine has no local runtime.")
                    return self._send(200, {"ok": True, "local": runtime.delete()})
                if rest == ["local", "select"]:
                    # Choosing a tier is one call: the runtime points at that model's own
                    # weights, and the choice is written down so the next start opens on it.
                    # Nothing downloads here - `/v1/local/prepare` does that, on the person's
                    # press, which is the difference between a choice and a surprise.
                    runtime = app.local_runtime
                    if runtime is None:
                        return self._fail(404, "not_found", "This engine has no local runtime.")
                    body = self._body() or {}
                    wanted = str(body.get("model") or "").strip()
                    if not wanted:
                        return self._fail(400, "bad_request", "Send the model id in 'model'.")
                    try:
                        status = runtime.select(wanted)
                    except KeyError as exc:
                        return self._fail(400, "unknown_local_model", redact(str(exc)).strip('"'))
                    except RuntimeError as exc:
                        return self._fail(409, "local_model_busy", redact(str(exc)))
                    write_choice(runtime.models_dir, wanted)
                    return self._send(200, {"ok": True, "local": status})
                if rest == ["chat"]:
                    return self._chat()
                if rest == ["plan"]:
                    body = self._body() or {}
                    request = body.get("request", "")
                    plan, questions = [], []
                    if app.clarifier is not None:
                        questions = list(app.clarifier.check(body.get("operation") or request, body.get("facts") or {}))
                    return self._send(200, {"ok": True, "plan": plan, "questions": questions})
                if rest == ["images"]:
                    return self._images()
                if rest == ["terms"]:
                    body = self._body() or {}
                    term = str(body.get("term") or "").strip()
                    if not term:
                        return self._fail(400, "bad_request", "Send the term to add in 'term'.")
                    if len(term) > 64:
                        return self._fail(400, "bad_request", "A term longer than 64 characters is not a term.")
                    current = vocabulary.add(term)
                    app.run_log.append({"event": "term_added", "term": term, "total": len(current)})
                    return self._send(200, {"ok": True, "terms": current,
                                            "note": vocabulary.vocabulary_note(),
                                            "prompt": vocabulary.transcription_prompt()})
                if rest == ["approvals", "issue"]:
                    # The person pressed the card, or said yes in his own words. This is
                    # the only place a ticket becomes spendable, and the model cannot
                    # reach it: it has no bearer token, and it has no tool that calls it.
                    from .agent import tickets
                    body = self._body() or {}
                    said = tickets.issue(str(body.get("ticket") or ""),
                                         by=str(body.get("by") or "person"))
                    return self._send(200 if said.get("ok") else 409, said)
                if rest == ["permissions", "grant"]:
                    # The second door to the same gate the MCP tool permission_grant
                    # opens, with the same lock. A permission that only an MCP tool
                    # could grant was unusable from the interface the person is
                    # actually looking at, so the person's own sentence gets a route.
                    body = self._body() or {}
                    extra = sorted(set(body) - {"words", "chat_id"})
                    if extra:
                        # A scope name, a boolean or a flag is the interface speaking,
                        # not the person, and this route refuses to read it as consent.
                        return self._fail(400, "bad_request",
                                          "This route takes the person's own sentence in 'words' and "
                                          "nothing else; %s is the interface speaking, not the person."
                                          % ", ".join(extra))
                    words = str(body.get("words") or "").strip()
                    if not words:
                        return self._fail(400, "bad_request",
                                          "Nothing to read: send the person's own sentence in 'words'.")
                    # Same lock as the tool: the automation setting must be on, set by
                    # the person, before any scope can be granted.
                    try:
                        require_approval("permission_grant", gate=app.permissions)
                    except (PermissionDenied, ApprovalRequired) as exc:
                        # A refusal is a 403 with the reason, never a 500: the person is
                        # being told what to say, not shown a broken server.
                        return self._fail(403, "approval_required",
                                          redact(str(exc)).replace("ApprovalRequired: ", ""))
                    # The chat the sentence was typed in is context, not a permission flag: it is
                    # what "for this chat" resolves against. Without it a sentence naming one chat
                    # resolved to no scope at all, and this route wrote the project-wide grant.
                    ask = read_automation_words(words, chat_id=(body.get("chat_id") or None))
                    if ask is None or not ask.understood or not ask.automatic:
                        return self._fail(403, "not_a_grant",
                                          (ask.question if ask is not None and not ask.understood else
                                           "That sentence is not a grant the engine recognises. "
                                           "Nothing was granted."))
                    if ask.names_chat or ask.chat_id is not None:
                        # One scope, said out loud: this route grants the project-wide model-call
                        # scope, and a sentence about a single chat cannot widen into it. The chat
                        # has its own record, written by the settings surface.
                        return self._fail(403, "one_chat_only",
                                          "That sentence is about one chat. This route sets the "
                                          "project-wide model-call grant, so nothing was granted: "
                                          "set the chat's own automation in Settings.")
                    record = app.permissions.grant("automation.model_call", user_words=words)
                    app.run_log.append({"event": "permission_granted",
                                        "scope": "automation.model_call", "surface": "http",
                                        "words": words, "granted_at": record.get("granted_at")})
                    return self._send(200, {"ok": True, "scope": "automation.model_call",
                                            "grant": record})
                if rest == ["permissions", "revoke"]:
                    # Taking authority away is easier than granting it, so this door has
                    # the same shape as grant and no stricter a lock: his own sentence,
                    # read by the engine, logged with the words and the time.
                    body = self._body() or {}
                    extra = sorted(set(body) - {"words", "chat_id"})
                    if extra:
                        return self._fail(400, "bad_request",
                                          "This route takes the person's own sentence in 'words' and "
                                          "nothing else; %s is the interface speaking, not the person."
                                          % ", ".join(extra))
                    words = str(body.get("words") or "").strip()
                    if not words:
                        return self._fail(400, "bad_request",
                                          "Nothing to read: send the person's own sentence in 'words'.")
                    ask = read_automation_words(words, chat_id=(body.get("chat_id") or None))
                    if ask is None or not ask.understood or ask.automatic:
                        return self._fail(403, "not_a_grant",
                                          "That sentence is not a revoke the engine recognises. "
                                          "Nothing was revoked.")
                    if ask.names_chat or ask.chat_id is not None:
                        # "stop it in this chat" must not take the project-wide grant with it.
                        return self._fail(403, "one_chat_only",
                                          "That sentence is about one chat. This route revokes the "
                                          "project-wide model-call grant, so nothing was revoked: "
                                          "set the chat's own automation in Settings.")
                    removed = app.permissions.revoke("automation.model_call")
                    app.run_log.append({"event": "permission_revoked",
                                        "scope": "automation.model_call", "surface": "http",
                                        "words": words, "removed": bool(removed),
                                        "revoked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
                    return self._send(200, {"ok": True, "scope": "automation.model_call",
                                            "removed": bool(removed)})
                if rest == ["runs"]:
                    body = self._body()
                    specs = []
                    for m in body.get("models", []):
                        wanted = (m.get("model") or "").strip()
                        if not wanted:
                            # A card that said "automatic" is the engine's choice, not the
                            # shell's. The rule is the one this engine already uses when a
                            # chat names no model: a model that has answered, then one
                            # nobody has tried, and never one recorded as refused. The shell
                            # used to take the first id the provider listed, which is not
                            # the same thing as the one that works.
                            provider = m.get("provider") or ""
                            # The cached catalogue first, which is a dictionary lookup. A cold
                            # cache used to put the provider's own 20-second timeout in front of
                            # this request; now the fetch gets a short budget and no more, and a
                            # list that does not arrive in time is a 409 that says which model to
                            # name - a sentence a person can act on.
                            listed = list(((app.catalog or {}).get(provider) or {})
                                          .get("live_models") or [])
                            if not listed:
                                listed = listed_models_within(app, provider)
                            pick = next_model(app,
                                              {"provider": provider,
                                               "model": "",
                                               "base_url": m.get("base_url") or "",
                                               "keyless": bool(m.get("keyless"))},
                                              listed=listed or None)
                            if not pick.get("model"):
                                return self._fail(409, "no_auto_model",
                                                  f"The engine has no model it will try for {provider}.")
                            wanted = pick["model"]
                        specs.append(ModelSpec(m["name"], m["provider"], m["base_url"],
                                               wanted, bool(m.get("keyless"))))
                    messages = body.get("messages") or [{"role": "user", "content": body.get("request", "")}]
                    purpose = body.get("purpose", "run")
                    # A question for the judge alone. The judge is chosen the same way the
                    # arena chooses it, and it runs on its own: the four competitors are not
                    # asked, and the answer that comes back is the judge's own words. This is
                    # what «اسأل الحكم» means - the column asks the judge, it does not re-run
                    # the round.
                    if body.get("judge_only"):
                        try:
                            row = judge_model(app, set())
                        except Exception:   # noqa: BLE001 - a judge that cannot be chosen is a refusal
                            row = {}
                        if not row.get("model"):
                            return self._fail(409, "no_judge",
                                              "The engine has no model it can judge with.")
                        judge_spec = ModelSpec(f"{row['provider']}/{row['model']}",
                                               row["provider"], row.get("base_url") or "",
                                               row["model"], False)
                        record = app.panel.run([judge_spec], messages, purpose)
                        return self._send(200, {"ok": True, "run": _run_view(record)})
                    if body.get("arena"):
                        # A judge that is also a contestant is judging its own answer.
                        # A keyed provider that is not in the arena judges instead,
                        # and when there is none the record says the judge was one of
                        # the contestants so the screen can say it too.
                        # The size rule first, on the pick as it arrived: one model is not a
                        # comparison and nine is more than the page can show, whatever judge
                        # the round does or does not have.
                        if not MIN_ARENA_MODELS <= len(specs) <= MAX_ARENA_MODELS:
                            return self._fail(
                                400, "bad_panel_size",
                                f"The arena takes between {MIN_ARENA_MODELS} and "
                                f"{MAX_ARENA_MODELS} models.")
                        # A named judge that was one of the contestants leaves one fewer to
                        # compare. One model is not an arena, and the refusal says which way
                        # out it is - a judge from outside the pick, or one more contestant -
                        # instead of the size rule's bare sentence.
                        named_judge = str(body.get("judge") or "").strip()
                        if named_judge and any(named_judge in (s.model, s.name) for s in specs):
                            left = [s for s in specs if named_judge not in (s.model, s.name)]
                            if len(left) < MIN_ARENA_MODELS:
                                return self._fail(
                                    400, "judge_leaves_too_few",
                                    f"The judge is one of the models in this round, so only "
                                    f"{len(left)} would be left to compare. Name a judge from "
                                    f"outside the pick, or pick at least {MIN_ARENA_MODELS + 1} "
                                    f"models so at least {MIN_ARENA_MODELS} are judged.")
                        judge_spec = None
                        # The page sends the judge it drew as a whole spec, so the engine does
                        # not have to look it up: what the panel names is what runs. A judge
                        # that is also a contestant is refused here, before any call, because
                        # a model judging its own answer is not a verdict.
                        given = body.get("judge_spec")
                        if isinstance(given, dict) and given:
                            jname = str(given.get("name") or "").strip()
                            jmodel = str(given.get("model") or "").strip()
                            jprov = str(given.get("provider") or "").strip()
                            if not (jname and jmodel and jprov):
                                return self._fail(
                                    400, "judge_incomplete",
                                    "The judge sent with this round is missing its provider or "
                                    "its model id.")
                            taken_now = {s.model for s in specs} | {s.name for s in specs}
                            if jmodel in taken_now or jname in taken_now:
                                return self._fail(
                                    400, "judge_is_a_contestant",
                                    f"The judge {jname} is one of the models in this round. "
                                    f"Name a judge from outside the pick.")
                            judge_spec = ModelSpec(jname, jprov, str(given.get("base_url") or ""),
                                                   jmodel, bool(given.get("keyless") or False))
                        try:
                            row = {} if judge_spec is not None else judge_model(
                                app, {s.model for s in specs} | {s.name for s in specs})
                        except Exception:
                            row = {}
                        if judge_spec is None and row.get("model"):
                            taken = {s.model for s in specs} | {s.name for s in specs}
                            if row["model"] not in taken:
                                judge_spec = ModelSpec(f"{row['provider']}/{row['model']}",
                                                       row["provider"], row.get("base_url") or "",
                                                       row["model"], False)
                        # No judge of his, and none of the engine's outside the pick: the run
                        # stops here. A contestant judging its own answer is not a verdict, and
                        # the record would name a judge that is also competing - the one thing
                        # the arena's whole design is built to avoid.
                        if judge_spec is None:
                            return self._fail(
                                400, "no_judge_outside",
                                "No judge from outside the pick. Name a judge, or add a model "
                                "with another key.")
                        try:
                            record = Arena(app.panel).run(specs, messages, purpose,
                                                          blinded=body.get("blinded", True),
                                                          batched=body.get("batched", True),
                                                          judge=judge_spec)
                        except NotEnoughAnswers as short:
                            # A refusal a person can act on, not a 500 with an English sentence:
                            # the code names the condition and the rows name each model's own
                            # failure, so the page can say which ones had no key.
                            return self._send(409, {
                                "ok": False,
                                "error": {"code": "not_enough_answers",
                                          "message": str(short)},
                                "models": short.rows})
                    else:
                        record = app.panel.run(specs, messages, purpose)
                    # One record of the round, in the memory every model reads from.
                    _remember_run(app, record, messages, session_id=str(body.get("session_id") or ""))
                    return self._send(200, {"ok": True, "run": _run_view(record)})
                if len(rest) == 3 and rest[0] == "runs" and rest[2] == "approve":
                    # This request is the approval. The panel records it against the run id and
                    # the run's digest, then executes once; a second press is refused by the
                    # approval that is already there, not by a field in the run file.
                    body = self._body() or {}
                    try:
                        record = app.panel.approve_by_person(rest[1], surface="http",
                                                             chat_id=(body.get("chat_id") or None))
                    except RuntimeError as exc:
                        return self._fail(409, "run_not_awaiting_approval", redact(str(exc)))
                    return self._send(200, {"ok": True, "run": _run_view(record)})
                return self._fail(404, "not_found", "Unknown path.")

            def _images(self):
                """The image chain, streamed so nothing waits in silence.

                The order is Pollinations, then AI Horde. Every hand-off carries the
                next provider's own estimate - the shell writes it in the person's
                language and the person can close the stream to stop.
                """
                from . import images as image_chain
                body = self._body() or {}
                prompt = (body.get("prompt") or body.get("message") or "").strip()
                if not prompt:
                    return self._fail(400, "empty_prompt", "A prompt is required.")
                key = ""
                store = getattr(app, "key_store", None)
                if store is not None:
                    try:
                        key = store.get("horde") or ""
                    except Exception:  # noqa: BLE001 - no stored key is not an error
                        key = ""
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                # From here the response is a stream: a status code can no longer be sent, so
                # an exception that escapes the turn has to be said in the stream itself.
                self._sse_open = True

                def emit(event, data):
                    payload = {"event": event}
                    payload.update(data)
                    self.wfile.write(("data: " + json.dumps(payload, ensure_ascii=False) + "\n\n").encode("utf-8"))
                    self.wfile.flush()

                def translate(text: str) -> str:
                    """The image providers read English. The words are turned over by
                    the same keyless text chain the chat uses, and the translation is
                    the text model's own sentence, not a dictionary in this file."""
                    from . import keyless
                    messages = [
                        {"role": "system",
                         "content": "Translate the user's image prompt into English. "
                                    "Answer with the English sentence only, no quotes, no notes."},
                        {"role": "user", "content": text},
                    ]
                    # Ungated, and no key of his is spent: the chain is the keyless providers
                    # (todo-01M9ZR23VXGDGC6CRBJ0BNY3P0). It runs because he sent an image prompt.
                    for spec in keyless.CHAIN:
                        try:
                            out = app.model_caller.call(provider=spec.get("id", ""),
                                                        base_url=spec.get("base_url", ""),
                                                        model=spec.get("model", ""),
                                                        messages=messages,
                                                        purpose="image_prompt",
                                                        keyless=True, api_key=None)
                        except Exception:  # noqa: BLE001 - the next provider is the retry
                            continue
                        got = (out.get("text") or "").strip()
                        if got:
                            return got.splitlines()[0].strip().strip('"').strip()
                    return ""

                try:
                    for step in image_chain.chain(prompt, key=key or None, translate=translate):
                        emit("image_step", step)
                        if step.get("state") == "done" and step.get("b64"):
                            emit("done", {"provider": step["provider"]})
                            return
                except BrokenPipeError:
                    # The person stopped waiting: the stream closing is the cancel.
                    return
                except Exception as exc:  # noqa: BLE001
                    emit("done", {"error": _redact(str(exc))})
                    return

            def _chat(self):
                body = self._body()
                # The person's own message is a surface that may set the automation record; a field
                # in the request body is not, so it is dropped rather than read.
                body.pop("automation", None)
                message_text = body.get("message") or ""
                from . import images as image_chain
                # A drawing in the message is what the word «رسمة» points at: the drawing is
                # read, and no picture is generated. Both at once is a drawing plus a picture
                # request, and the drawing wins - said out loud in the log, never silently.
                has_drawing = any(str(a.get("kind") or "") == "drawing"
                                  for a in (body.get("attachments") or []) if isinstance(a, dict))
                # Read the request before anything else claims it: "ارسم موديل من plan.dxf" is a
                # drawing operation, and the picture branch below would take the word "ارسم" for
                # a request for an image. The plan is reused further down, after the attachments
                # are on disk and their path is known.
                try:
                    from .agent.intent import detect as _intent_detect_early
                    _early_plan = _intent_detect_early(
                        message_text, open_drawing=str(getattr(app, "last_core_drawing", "") or ""))
                except Exception:  # noqa: BLE001 - an intent layer that cannot load changes nothing
                    _early_plan = None
                if has_drawing and image_chain.wants_image(message_text):
                    app.run_log.append({"event": "drawing_over_image",
                                        "said": "the message carries a drawing and a word that would "
                                                "otherwise ask for a picture; the drawing is read"})
                if image_chain.wants_image(message_text, drawing_attached=has_drawing):
                    # A sentence that asks for a picture is not sent to a text model:
                    # the engine says what it understood and the shell runs the image
                    # chain, so the answer is one bubble with a picture in it.
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(("data: " + json.dumps({"event": "image_intent", "prompt": message_text},
                                                            ensure_ascii=False) + "\n\n").encode("utf-8"))
                    self.wfile.write(("data: " + json.dumps({"event": "done", "text": ""},
                                                            ensure_ascii=False) + "\n\n").encode("utf-8"))
                    self.wfile.flush()
                    return
                asked = read_automation_words(body.get("message") or "", chat_id=body.get("session_id"))
                if asked is not None and asked.understood:
                    app.permissions.set_automation(automatic=asked.automatic, surface="person_words",
                                                   chat_id=asked.chat_id, user_words=asked.phrase)
                elif asked is not None:
                    # Not understood: it goes in the file he can read, and he gets a question back
                    # instead of a guess. Nothing about the setting changes.
                    app.permissions.note_unmatched(asked)
                local_route = False
                model = body.get("model") or {}
                if not (isinstance(model, dict) and model.get("provider") and model.get("model")):
                    # Nothing named. Three answers, and the first two need no key at all: the
                    # local model when it is already on this machine, then the keyless chain,
                    # which is what makes a fresh install answer before anything is downloaded.
                    # Only when neither exists is there a refusal, and it names what is
                    # configured - a key stored and an api_base present, never "callable", which
                    # still means a call really happened.
                    local = app.local_runtime
                    model = {}
                    # A picture never goes to the text-only local model. Not as a default and
                    # not as a fallback: an answer that cannot have seen the image is worse
                    # than a refusal that says why.
                    picture = carries_image(body)
                    # Which one is asked first is `rollover_local_first`, the same switch the
                    # chain's order reads: false means his own provider answers first and the
                    # machine's model is what is left when it cannot, so the local model is not
                    # chosen here at all - it stays at the end of the roll. The offline branch
                    # below is not the switch's business: a machine with no network cannot
                    # reach a provider, so the local model answers there whatever the switch
                    # says (his rule, 23 Dec).
                    if (getattr(settings, "rollover_local_first", False)
                            and local is not None and local.artifacts_ready() and not picture):
                        model = {"provider": LOCAL_PROVIDER_ID, "model": local.model_id,
                                 "keyless": True, "why": "the local model on this machine"}
                        # One plain line, because this is the line someone opens the log to
                        # find: a 0.6B answering a question a bigger model would have answered
                        # is not a fallback and not a failure, it is the default order, and a
                        # log that says `local_model_defaulted` and nothing else makes a reader
                        # go looking for a bug that is not there.
                        app.run_log.append({"event": "local_model_defaulted", "model": local.model_id,
                                            "said": "the local model answered because its files are on "
                                                    "this machine; no provider was consulted and no key "
                                                    "was spent"})
                    if not model:
                        # Offline first, before any provider is asked: the machine's own answer
                        # decides the route, not a timeout.
                        offline = offline_local_model(app, picture)
                        if offline:
                            model = offline
                            app.run_log.append({"event": "local_model_offline",
                                                "model": offline["model"],
                                                "said": "the machine has no network, so no provider "
                                                        "was tried and the local model answers"})
                    if not model:
                        model = routed_model(app, body) or auto_model(app)
                    if not model and local is not None and not picture:
                        # The promise is that the app answers with no key at all, so on a
                        # machine where no key has answered the local model is the choice -
                        # not "nothing". It used to fall through to no_verified_key unless
                        # the weights were already on disk, which meant a fresh install
                        # never took the local route at all. `ensure()` below decides what
                        # to say next: preparing with real progress, or unavailable with
                        # the reason. Nothing here claims the model is ready.
                        model = {"provider": LOCAL_PROVIDER_ID, "model": local.model_id,
                                 "keyless": True,
                                 "why": "no key has been verified, so the local model on this machine answers"}
                        app.run_log.append({"event": "local_model_selected",
                                            "model": local.model_id,
                                            "why": "no verified key",
                                            "said": "the local model answered because no stored key has "
                                                    "been verified yet, so no provider was tried"})
                    if not model and picture:
                        return self._fail(
                            503, "no_vision_model",
                            "الصورة محتاجة مزوّد بيشوف، والموديل المحلي بيقرا كلام بس. "
                            "حط مفتاح لمزوّد بيشوف الصور على صفحة المفاتيح، وبعدها ابعت تاني. "
                            "/ A picture needs a provider that can see it, and the local model "
                            "reads text only. Store a key for a provider with vision on the Keys "
                            "screen, then send again.")
                    if not model:
                        configured = [{"id": row["id"], "name": row["name"],
                                       "api_base": row.get("api_base"),
                                       "callable": row.get("callable", False)}
                                      for row in app.provider_rows() if row.get("configured")]
                        return self._fail(
                            503, "no_verified_key",
                            "مفيش مفتاح اتأكد إنه شغال لسه، فالمحرّك مش هيختار مزوّد ويصرف عليه "
                            "من غير ما يتأكد. افتح صفحة المفاتيح، دوس تحقق على مزوّد، وبعدها ابعت تاني. "
                            "/ No key has answered yet, so the engine will not pick a provider and "
                            "spend it blind. Verify one key on the Keys screen, then send again.",
                            extra={"configured": configured})
                    app.run_log.append({"event": "model_chosen", "provider": model["provider"],
                                        "model": model["model"], "why": model["why"],
                                        "said": f"{model['provider']} answered {model['model']}: {model['why']}"})
                    app.collector.record("model_chosen",
                                         {"provider": model["provider"], "model": model["model"],
                                          "why": model["why"]},
                                         session_id=str(body.get("session_id") or ""))
                local_context = None
                if str(model.get("provider") or "") == LOCAL_PROVIDER_ID:
                    # The address of a local server belongs to the engine, not to a file the shell
                    # saved: the port is asked of the OS at start time, so a base_url from last
                    # week may point at nothing. What was sent is replaced, and no key is ever
                    # attached to this provider.
                    local = app.local_runtime
                    # The context the server was started with (-c in local_runtime/manifest.py).
                    # The tool budget is measured against it: a budget bigger than the room left
                    # after the prompt stops the server at once with finish_reason "length" and no
                    # content, which reads on screen as a reply that was cut short.
                    local_context = getattr(local, "context", None)
                    status = local.ensure() if local is not None else {"state": "failed", "error": "this engine has no local runtime"}
                    if status.get("state") != "ready":
                        def _mib(value) -> str:
                            return f"{value / (1 << 20):.0f}" if isinstance(value, (int, float)) else "?"
                        progress = status.get("progress") or {}
                        if status.get("state") == "preparing":
                            return self._fail(503, "local_model_preparing",
                                              "The local model is still being prepared ("
                                              f"{_mib(progress.get('received', 0))} of "
                                              f"{_mib(progress.get('total', 0))} MiB). No key was used and "
                                              "nothing was sent to a provider. Ask again when it finishes.",
                                              extra={"local": status})
                        return self._fail(503, "local_model_unavailable",
                                          "The local model cannot answer yet: "
                                          f"{status.get('error') or status.get('note') or status.get('state')}",
                                          extra={"local": status})
                    model = dict(model)
                    model["base_url"] = status.get("base_url") or ""
                    model["keyless"] = True
                    local_route = True
                    local.touch()
                # A base_url in the body is a host the caller chose. A stored key belongs to the
                # host the provider record names, so it is never sent to another one: an override
                # to a foreign host is refused unless the request carries its own key. Loopback is
                # allowed, because a local test server is a legitimate use and holds no secret.
                requested_base = str(model.get("base_url") or "")
                requested_host = (urlsplit(requested_base).hostname or "").lower()
                record = app.by_id.get(str(model.get("provider") or "")) or {}
                record_host = (urlsplit(str(record.get("api_base") or "")).hostname or "").lower()
                own_key = str(model.get("api_key") or "")
                loopback = requested_host in ("127.0.0.1", "localhost", "::1", "")
                # A keyless call carries no key of ours at all, so there is no secret to
                # protect: the chain's own hosts are where those providers answer. The guard
                # stays for every call that could spend a stored key.
                # The keyless flag is the one the comment above is about: a keyless call
                # carries no key of ours, so there is nothing for this guard to protect. It
                # was written but never read, so the auto route - which picks a keyless entry
                # and sets exactly this flag - was refused with base_url_refused before it
                # reached the provider. Measured: kilo answers on ai-gateway.kilo.ai/api/v1
                # (200) while providers.json records api.kilo.ai/api/gateway/v1, so the
                # hostnames never matched and no keyless call could pass.
                if requested_host and record_host and requested_host != record_host \
                        and not loopback and not own_key and not model.get("keyless"):
                    return self._fail(
                        400, "base_url_refused",
                        "That host is not the provider's own, and the request carries no key of "
                        "its own, so the stored key will not be sent to it. Send the key with the "
                        "request, or use the provider's recorded api_base.")
                messages = body.get("messages") or [{"role": "user", "content": body.get("message", "")}]
                # A request with nothing in it is refused here, not sent to a model. A
                # messages list whose last turn is empty is the same request wearing a
                # different shape, and a small model answers it by continuing the system
                # line - which reads as a model that cannot answer and is really an empty
                # question.
                last_content = ""
                if messages:
                    last = messages[-1] if isinstance(messages[-1], dict) else {}
                    last_content = str(last.get("content") or "").strip()
                if not messages or not last_content:
                    return self._fail(400, "empty_message",
                                      "الرسالة فاضية، فمفيش حاجة تتبعت للموديل. اكتب سؤالك الأول. "
                                      "/ The message is empty, so there is nothing to send to the model.")
                attachments = body.get("attachments") or []
                attachment_names = [str(a.get("name") or "") for a in attachments if isinstance(a, dict)]
                set_aside = []
                # Nothing was taken out of this turn yet, and the payload it carries is the one
                # that arrived. Both numbers are overwritten below with the payload the request
                # really carries after the attachments are built into it.
                cost = attachments_cost(messages, messages, [])
                if attachments:
                    # What the model says it takes, asked only when a picture is in the message:
                    # the listing is a network call at most once every five minutes, and a
                    # message with no picture in it must not pay for it. The question is
                    # `carries_image`'s, the same function the router asks, so a picture that
                    # arrived as an attachment and one already inside `messages` both count.
                    vision = None
                    if carries_image(body):
                        vision = model_vision(app, model)
                        if vision is None:
                            app.run_log.append({
                                "event": "vision_unstated",
                                "model": f"{model.get('provider')}/{model.get('model')}",
                                "note": "the provider states nothing about this model's inputs, so "
                                        "the image was sent as it always was",
                            })
                    arrived = messages
                    messages, set_aside = _with_attachments(
                        messages, attachments, session_id=str(body.get("session_id") or ""),
                        vision=vision)
                    cost = attachments_cost(arrived, messages, set_aside)
                    # One line, every turn that carried files, including the turns that took
                    # nothing out: a counter that only prints when it fires cannot be told apart
                    # from a counter that stopped working.
                    app.run_log.append({
                        "event": "attachment_tokens_trimmed",
                        "model": f"{model.get('provider')}/{model.get('model')}",
                        "parts_removed": cost["parts_removed"],
                        "chars_before": cost["chars_before"],
                        "chars_after": cost["chars_after"],
                        "said": (f"{cost['parts_removed']} picture(s) left out; the payload is "
                                 f"{cost['chars_before']} -> {cost['chars_after']} characters"),
                    })
                # The chat route is not an MCP client, so it never receives the server's
                # instructions. The same contract is prepended here: ours first, the caller's own
                # system message after it, and theirs is never overwritten or dropped.
                # The local model gets one Arabic line instead of the nine English formatting
                # rules: a 0.6B cannot follow them, and measured on the test box the contract
                # turned a question it could answer into "لا، لا.". The rules stay for the
                # models that can read them. The vocabulary note is ours either way: the same
                # words spelled the same way.
                incoming = list(messages)
                session_id = str(body.get("session_id") or "")
                # What earlier turns in this conversation actually did. Read from the one
                # collector, by the conversation's own id, and put in front of the model before
                # it answers: a model told nothing about the turn before it starts the same
                # work again, which is what the owner saw. A read that fails is a note in the
                # log, never a failed turn.
                memory_block = ""
                memory_turns = {}
                try:
                    memory_turns = chat_memory.recent(app.collector, session_id=session_id)
                    # The block is a ledger, not a transcript: what he asked, which tools ran,
                    # which files were touched, what the turn's status was and which model
                    # answered - and not the earlier reply's own words. The words are already
                    # in the conversation the shell sends with every turn, so handing them over
                    # again gave the same sentences to the model twice, and a small model copies
                    # what it is handed twice: prompt_tokens 2727 -> 2813 on the run where it
                    # answered with the previous turn's file name. The read turn below shortens
                    # the block for the same reason; with this it is already short, and that
                    # replacement stays as a guard rather than as the only fix.
                    memory_block = chat_memory.render(memory_turns, answers=False)
                except Exception as exc:  # noqa: BLE001 - memory is never worth a turn
                    app.run_log.append({"event": "memory_unreadable",
                                        "error": redact(f"{type(exc).__name__}: {exc}")})
                # The chat route now carries the identity the MCP routes always had: what this
                # application is, what Core is, what the registry can do, how to write, what the
                # earlier turns did, and what a turn leaves behind. A local model gets the
                # compact block instead - a 0.6B cannot hold the full one - and if the block
                # cannot be built the formatting contract is still sent, so a chat answers.
                if local_route:
                    identity = LOCAL_SYSTEM_PROMPT
                else:
                    try:
                        identity = chat_instructions(app.chat_catalogue().names(),
                                                     memory=memory_block)
                    except Exception:  # noqa: BLE001 - a chat without the block still answers
                        identity = FORMATTING_CONTRACT
                # The instructions are recorded, so "the instructions are empty" and "the
                # instructions are fine" are both checkable facts instead of opinions. The
                # stable part is hashed every turn and written once per version; the memory is
                # counted beside it, because a hash that moved every turn would write the whole
                # block to the log each time.
                try:
                    stable = chat_instructions(app.chat_catalogue().names(), memory="")
                except Exception:  # noqa: BLE001
                    stable = identity
                _note_instructions(app, [stable], session_id, memory_chars=len(memory_block))
                # One system message, not two. The identity block and the vocabulary note are
                # joined in the same order with the same words and one blank line between them:
                # nothing is cut and nothing is reworded. Some chat templates refuse a second
                # system message outright - qwen3.5 answers "System message must be at the
                # beginning" and the request never reaches the model - so this is about being
                # accepted by the template, not about sending less.
                messages = [{"role": "system", "content": identity}]
                if not local_route:
                    messages.append({"role": "system", "content": vocabulary.vocabulary_note()})
                messages += incoming
                # Retrieval before the model sees the question, so a model that cannot call tools
                # still answers from the hub. The same hub_context() is what the tool exposes.
                hub = hub_decision(app, str(body.get("message") or ""))
                # Every answer carries a hub decision: attached, no_match, timed_out,
                # not_configured or error. Silence is what let a shell answer look normal while
                # the knowledge base was never consulted.
                if hub["note"]:
                    messages.append({"role": "system", "content": hub["note"]})
                # Every system block, in one message at the front, whatever their number.
                messages = fold_system_messages(messages)
                app.collector.record("hub_decision",
                                     {"state": hub["state"], "files": [h["file"] for h in hub["attached"]],
                                      "error": hub.get("error", "")},
                                     session_id=str(body.get("session_id") or ""))
                app.run_log.append({"event": "hub_decision", "state": hub["state"],
                                    "files": [h["file"] for h in hub["attached"]],
                                    # The note's own words, so a log can show it is still in the
                                    # prompt after the system blocks were folded into one.
                                    "note_head": str(hub["note"] or "")[:100],
                                    "note_tail": str(hub["note"] or "")[-100:]})
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                # From here the response is a stream: a status code can no longer be sent, so an
                # exception that escapes the turn has to be said in the stream itself.
                self._sse_open = True

                def emit(event: str, data: dict):
                    # The shell parses `data: {"event": "...", ...}`. The event name travels inside
                    # the payload, and every field we used to put beside it stays inside the same
                    # envelope, so nothing is lost and one parser reads it.
                    payload = {"event": event}
                    payload.update(data)
                    # One place cleans everything this stream emits, so a message a
                    # model or a provider hands back cannot leave the engine as-is.
                    payload = redact_obj(payload)
                    try:
                        self.wfile.write(("data: " + json.dumps(payload, ensure_ascii=False) + "\n\n").encode("utf-8"))
                        self.wfile.flush()
                    except OSError as exc:
                        # Broken pipe, aborted, reset: the client is gone, whatever the
                        # errno says. Nothing this stream writes next can land.
                        raise ClientGone(redact(str(exc))) from exc

                if not body.get("session_id"):
                    # Silent absence cost a shell its per-chat automation and history without a word.
                    emit("notice", {"session_id_missing": True,
                                    "effect": "no per-chat automation and no history for this turn"})
                # What the message asks for, read from the words before a model is asked to
                # read them. A 1.7B answers "ارسم موديل من الرسمة" with a paragraph about
                # drawing; the four requests it answers worst are decided here instead, and
                # anything this does not recognise falls through to the model untouched.
                try:
                    from .agent.intent import confirms as _intent_confirms
                    from .agent.intent import detect as _intent_detect
                    from .agent.intent import detect_ui as _intent_detect_ui
                    from .agent.intent import run as _intent_run
                except Exception:  # noqa: BLE001 - an intent layer that cannot load is not an outage
                    _intent_confirms = None
                # What the intent layer read this turn, so the reply can say it did. A read
                # that happened and left no trace in the stream is a read nothing can prove.
                _intent_read = None
                if _intent_confirms is not None:
                    _said = str(body.get("message") or "")
                    _pending = getattr(app, "intent_pending", None) or {}
                    _plan = None
                    if _intent_confirms(_said) and session_id in _pending:
                        _plan = dict(_pending.pop(session_id), confirmed=True)
                        app.intent_pending = _pending
                    else:
                        _attachment_path = ""
                        for _m in messages:
                            _c = _m.get("content")
                            if isinstance(_c, list):
                                for _part in _c:
                                    _t = str(_part.get("text") or "")
                                    if "saved at " in _t:
                                        _attachment_path = _t.split("saved at ")[1].split(" and read")[0]
                        _plan = (_intent_detect_ui(_said)
                                 or _intent_detect(
                                     _said, attachment_path=_attachment_path,
                                     open_drawing=str(getattr(app, "last_core_drawing", "") or ""))
                                 or _early_plan)
                    if _plan is not None:
                        if not _plan.get("confirmed") and _plan.get("writes"):
                            app.intent_pending = {**_pending, session_id: _plan}
                        _outcome = _intent_run(app, _plan, session_id=session_id)
                        if _outcome.get("handled"):
                            app.run_log.append({"event": "intent", "intent": _plan["intent"],
                                                "tool": _plan.get("tool"), "asked": bool(_outcome.get("asked")),
                                                "ok": bool((_outcome.get("result") or {}).get("ok"))})
                            # The same event the model loop emits, from the route that ran the
                            # tool: a person watching the screen must see the tool run whichever
                            # layer called it, and a log that names only one of the two paths is
                            # a log that says "no tool ran" on the turns that did.
                            if _plan.get("tool"):
                                _res = _outcome.get("result") or {}
                                emit("log", {"event": "tool_call",
                                             "tool": _plan.get("tool"),
                                             "ok": bool(_res.get("ok")),
                                             "route": "intent",
                                             "result": str(_res.get("content") or "")[:300]})
                            # The window takes one step of its own - a screen, a language, a
                            # drawing it opens - and it is told before the answer so the
                            # person sees the place the sentence is talking about. The frame
                            # carries a name from a short list; the window checks it again.
                            if _outcome.get("ui"):
                                emit("ui", dict(_outcome["ui"]))
                            # A read is not an answer when a model is here to answer it. The
                            # drawing reaches the model in the message, and the numbers the
                            # reader returned go with it as evidence, so the model starts from a
                            # measurement instead of a guess and can still say what the drawing
                            # is. The engine answers alone only when there is no model to answer
                            # - offline, or no key and nothing local: then the numbers are the
                            # answer rather than a silence.
                            _read_by_engine = (_plan.get("intent") == "inspect"
                                               and not _outcome.get("asked")
                                               and str(model.get("provider") or ""))
                            if _read_by_engine:
                                # What the reader said, capped before it reaches the prompt.
                                # On 25 December the whole JSON - 9,598 elements - went in and
                                # left 269 tokens for the answer, and the model replied with 28
                                # tokens that said nothing. A tool result is evidence for the
                                # answer, never the answer's whole budget: the cap is stated in
                                # the text so the model knows it is reading a summary, and the
                                # full size is named rather than silently lost.
                                _numbers_full = str(_outcome.get("said") or "")
                                # The cut is what the window leaves, not a number chosen by
                                # feel: a fixed 3,600 characters left a 3,776-token prompt and
                                # 512 for the answer on a 4,096 window, and the local server
                                # answered HTTP 400 - prompt plus answer larger than the context.
                                # The answer keeps 512 tokens; the tool result takes the rest.
                                from .security.model_call import estimate_prompt_tokens as _est
                                _ctx_tokens = int(model.get("context") or 0) or 4096
                                _base_tokens = _est(messages)
                                _room_tokens = _ctx_tokens - 512 - 64 - _base_tokens
                                if _room_tokens < 800:
                                    # Under 800 tokens the fields the question needs, not the
                                    # whole list: status and the counts, and a line saying where
                                    # the rest is. The answer never loses its room.
                                    _numbers_full = _outcome.get("said_numbers") or _numbers_full
                                    _room_tokens = 800
                                _numbers_cap = max(400, int(_room_tokens * 3))
                                if len(_numbers_full) > _numbers_cap:
                                    _numbers = (_numbers_full[:_numbers_cap] +
                                                f" … [the reader's full result is {len(_numbers_full)} "
                                                f"characters; this is the first {_numbers_cap}, cut at a "
                                                f"character and not summarised - answer from what is here]")
                                else:
                                    _numbers = _numbers_full
                                # The route, not a claim: the intent layer ran the tool and
                                # gave its result to the model, which then spoke. The stream
                                # says which layer read the drawing and what it returned, so
                                # the answer is provable without trusting the model's prose.
                                _result = _outcome.get("result") or {}
                                _elements = ""
                                try:
                                    _body = json.loads(str(_result.get("content") or "{}"))
                                    _elements = str(_body.get("elements") or "")
                                except Exception:  # noqa: BLE001 - a result that is not JSON
                                    _elements = ""
                                _intent_read = {"route": "intent", "intent": _plan["intent"],
                                                "tool": _plan.get("tool"), "result": _result,
                                                "file": os.path.basename(str(_plan.get("path") or "")),
                                                "elements": _elements,
                                                "said": str(_outcome.get("said") or "")}
                                # The earlier replies' prose is what a small model copies. On a
                                # turn where the engine has just read the drawing, the numbers
                                # are the answer's source; the earlier sentence names another
                                # file. Same conversation, same facts, no prose to copy.
                                if memory_block and memory_turns:
                                    try:
                                        _shorter = chat_memory.render(memory_turns, answers=False)
                                        messages[0]["content"] = str(messages[0]["content"]).replace(
                                            memory_block, _shorter)
                                    except Exception:  # noqa: BLE001 - memory is never worth a turn
                                        pass
                                # Into the system block that is already there, never after the
                                # person's message: fold_system_messages ran before this line
                                # existed, so appending here left ['system','user','system'] - and
                                # a template that refuses a system message past the first one
                                # (qwen3.5 answers "System message must be at the beginning")
                                # never saw the turn at all, on exactly the path where the engine
                                # already knew the numbers. One system message, at the front.
                                _read_line = (
                                    "[the engine read the drawing before you answered] " + _numbers +
                                    " The numbers are the reader's own; answer the person from them "
                                    "and from the drawing, and say what you cannot tell from it.")
                                if messages and str(messages[0].get("role") or "") == "system":
                                    messages[0]["content"] = (str(messages[0].get("content") or "")
                                                              + "\n\n" + _read_line)
                                else:
                                    messages.insert(0, {"role": "system", "content": _read_line})
                                messages = fold_system_messages(messages)
                                app.run_log.append({"event": "intent_numbers_given_to_model",
                                                    "intent": _plan["intent"],
                                                    "tool": _plan.get("tool"),
                                                    "model": model.get("model")})
                            else:
                                # The tool's own result travels with the answer. A proof that
                                # reads the numbers out of a sentence is reading the model's
                                # prose; this is what the reader returned, from the engine.
                                #
                                # A drawing on the message, or a question in the words, is not a
                                # command to the window: the window has already been told where
                                # to go, and the model still owes the person an answer. Answering
                                # "افتح الرسمة دي وقولي فيها إيه" with a screen that moved is the
                                # application saying "done" without doing what was asked.
                                # The rule, in the order Amr set it: a question always reaches the
                                # model; an explicit command with no question moves the window and
                                # is answered there. A drawing alone is not a command - it does not
                                # reach this branch at all, because nothing in the words moved the
                                # window - so it always ends with the model reading it.
                                if asks_a_question(_said):
                                    app.run_log.append({"event": "intent_ui_and_model",
                                                        "intent": _plan["intent"],
                                                        "attachment": bool(has_drawing),
                                                        "question": asks_a_question(_said)})
                                else:
                                    emit("done", {"text": _outcome["said"], "session_id": session_id,
                                                  "model": None, "asked": bool(_outcome.get("asked")),
                                                  "intent": _plan["intent"], "tool": _plan.get("tool"),
                                                  "result": _outcome.get("result") or {}})
                                    return
                if asked is not None and not asked.understood:
                    emit("question", {"text": asked.question, "scopes": ["project", "chat"],
                                      "chat_id": body.get("session_id"), "phrase": asked.phrase})
                    emit("done", {"text": asked.question, "session_id": body.get("session_id"),
                                  "model": None, "asked": True})
                    return

                text, finish_reason, usage, latency = "", "", {}, None
                outcome = {"status": None, "text": "", "choices": 0, "tool_calls": []}
                app.collector.record("chat_request", {"provider": model.get("provider"),
                                                      "model": model.get("model"),
                                                      "attachments": attachment_names},
                                     session_id=session_id)
                # One retry when the provider refuses the model id itself (404/400).
                # A dead id in a provider's own list is not the person's mistake, and
                # it must not end the conversation: the next listed id is tried and the
                # switch is said out loud.
                pre_chain: list[dict] = []
                if not model.get("provider"):
                    # The chosen model cannot answer: a refused key, a provider that stopped
                    # responding, or nothing configured. Before saying so, try what is left.
                    pre_chain = fallback_chain(app, body, already=set(),
                                               failed_provider=model.get("provider", ""))
                    if pre_chain:
                        first = pre_chain.pop(0)
                        emit("notice", {"fell_back_to": first.get("model", ""),
                                        "provider": first.get("provider", ""),
                                        "reason": model.get("why") or "no model could answer"})
                        model = first
                        if str(first.get("provider") or "") == LOCAL_PROVIDER_ID:
                            local_context = getattr(app.local_runtime, "context", None)
                    else:
                        # Nothing left to try, and the reason is known before a request is
                        # spent. The screen gets a code and its own sentence.
                        emit("error", {"code": model.get("why_code") or "no_model",
                                       "message": model.get("why") or "no model can answer this message"})
                        return
                if model.get("keyless"):
                    # Announced before it is tried: a first screen that waits in silence
                    # reads as a hang, and the person is owed the name of the provider
                    # their message is about to leave for.
                    emit("status", {"trying": model.get("provider"), "model": model.get("model"),
                                    "keyless": True})
                tried_ids = {model.get("model")}
                # A provider that refuses a system message must lose the vocabulary, not
                # the answer: the request goes again without it, once, and the fact is
                # remembered for this provider so the cost is paid once per process.
                vocab_stripped = False
                fallbacks = pre_chain or fallback_chain(app, body, already={model.get("model", "")},
                                                        failed_provider=model.get("provider", ""))
                # The local model may be the chain's last entry, and its server may never have
                # been started in this process: prepare it once, here, so an entry that cannot
                # start is dropped with its reason instead of failing at the end of a long roll.
                prepared_fallbacks: list[dict] = []
                for entry in fallbacks:
                    if entry.get("tier") == "local":
                        ready_entry = prepare_local(app, entry)
                        if not ready_entry:
                            # The runtime's own words, not a generic sentence: on 26 December a
                            # turn ended in `keyless_none` - "no provider without a key answered" -
                            # while the real reason was that the local model could not be started,
                            # and nothing in the stream or the log said so.
                            note = ""
                            runtime = getattr(app, "local_runtime", None)
                            try:
                                local_status = runtime.status() if runtime is not None else {}
                                if isinstance(local_status, dict):
                                    note = str(local_status.get("note") or local_status.get("error") or "")
                            except Exception:  # noqa: BLE001 - a runtime that cannot say says nothing
                                note = ""
                            reason = note or "the local model could not be started for this turn"
                            app.run_log.append({"event": "model_rollover_local_skipped",
                                                "model": entry.get("model", ""),
                                                "reason": reason})
                            emit("notice", {"skipped": entry.get("model", ""),
                                            "provider": LOCAL_PROVIDER_ID,
                                            "reason": reason})
                            continue
                        prepared_fallbacks.append(ready_entry)
                    else:
                        prepared_fallbacks.append(entry)
                fallbacks = prepared_fallbacks
                # Two ceilings, not one: how many models may be tried, and how long the whole
                # roll may take. A chain of dead providers is not a reason to keep a person
                # waiting past the clock he set.
                rollover_seconds = float(getattr(settings, "rollover_seconds", 60.0) or 60.0)
                rollover_deadline = time.monotonic() + rollover_seconds
                # Every provider the turn tried and what it said, in order. The last message
                # names all of them: "the model did not answer" is true and useless, and
                # "change the model" is advice that does not help when every provider refused.
                failed_rows: list[str] = []
                tried_local = False
                for _attempt in range(ROLLOVER_ATTEMPTS):   # first try, then down the chain
                    app.run_log.append({"event": "model_attempt", "attempt": _attempt + 1,
                                        "of": min(ROLLOVER_ATTEMPTS, 1 + len(fallbacks)),
                                        "provider": model.get("provider", ""),
                                        "model": model.get("model", ""),
                                        "auto": bool(model.get("auto"))})
                    try:
                        # A turn that may call a tool is not streamed yet: the reply arrives
                        # whole, the tools run, and the answer is emitted after. Streaming a
                        # tool turn means carrying tool-call deltas through the stream, which
                        # is a separate change; until then this is the honest order - tools
                        # work, and the words arrive at the end of the turn rather than during
                        # it.
                        tools_now = app.chat_tools() if hasattr(app, "chat_tools") else None
                        surface = None
                        if tools_now is not None:
                            # One line, not a panel: if he asks why the model did not do
                            # something, the answer is in the transcript rather than in a log.
                            # The shape is decided per model - two tools and a program for a
                            # model that can write one, five fixed tools for a model that
                            # cannot - and the reason travels with it, because "the model did
                            # not draw" has two very different answers depending on which.
                            from .agent.chat_tools import chat_surface
                            surface = chat_surface(tools_now, app.chat_catalogue(),
                                                   model.get("model", ""),
                                                   ticket=str(body.get("ticket") or ""),
                                                   chat_id=str(body.get("session_id") or ""))
                            emit("notice", {"tools": surface.names(), "said": surface.said(),
                                            "tool_mode": surface.mode,
                                            "tool_mode_why": surface.why})
                        # Counted before it is sent, and shortened in a stated order when it does
                        # not fit: the server's own refusal is a poor way to learn the size of a
                        # request, and it used to arrive as a sentence about providers.
                        messages, surface = fit_to_context(app, model, messages, surface, emit)
                        if hasattr(app.model_caller, "stream"):
                            # This branch is dead today and would be the next hole the moment a stream
                            # method exists: an error payload does not raise out of the loop, so the
                            # caller would fall through to the success record. It now carries its own
                            # outcome and never sets success without a finish that carried text.
                            if os.environ.get("CONTINUUM_DEBUG_CHAT") or os.environ.get("CONTINUUM_DEBUG_CHAT_FILE"):
                                # What the model is actually handed: the roles, the model name and
                                # the text, so a reply that echoes the instructions can be traced to
                                # the request instead of blamed on the model.
                                line = "chat request: " + json.dumps(redact_obj(
                                    {"model": model.get("model", ""), "provider": model.get("provider", ""),
                                     "base_url": model.get("base_url", ""), "messages": messages}),
                                    ensure_ascii=False)
                                # A file as well as stderr: the CI log does not keep every
                                # stderr line, and this line is the diagnosis.
                                debug_path = os.environ.get("CONTINUUM_DEBUG_CHAT_FILE")
                                if debug_path:
                                    try:
                                        with open(debug_path, "a", encoding="utf-8") as debug_file:
                                            debug_file.write(line + "\n")
                                    except OSError:
                                        pass
                                if os.environ.get("CONTINUUM_DEBUG_CHAT"):
                                    eprintln(line)
                            # The tools travel with the streamed request: a model that is never
                            # offered a tool can never call one, and until this line existed the
                            # loop below could only start on a reply that already carried a call.
                            if local_context:
                                # Two numbers, on the path the person's window reads: what the
                                # prompt is estimated to cost, and the context the server was
                                # started with. A prompt that does not fit is a defect of its own,
                                # and this is where it shows before the server is asked anything.
                                _specs = surface.specs if surface is not None else None
                                budget = {"event": "budget",
                                          "prompt_tokens_estimate": estimate_prompt_tokens(messages, _specs),
                                          "context": local_context,
                                          "max_tokens": (tool_budget(messages, _specs, local_context)
                                                         if _specs else None)}
                                emit("log", budget)
                                # The same numbers in the run log, so anyone reading a log later
                                # sees what the prompt was expected to cost and what the context
                                # was, without having to have watched the stream.
                                app.run_log.append(dict(budget))
                            streamed_chars = 0
                            streamed_text = ""
                            repetition_cut = None
                            # Held back, not streamed, when a drawing was read this turn: the
                            # answer is checked against what was read before a person sees it.
                            _live_deltas = 0
                            for kind, payload in app.model_caller.stream(
                                    provider=model.get("provider", ""), base_url=model.get("base_url", ""),
                                    model=model.get("model", ""), messages=messages,
                                    path=model.get("path") or "/chat/completions",
                                    purpose=body.get("purpose", "chat"), keyless=bool(model.get("keyless")),
                                    api_key=own_key or None,
                                    tools=surface.specs if surface is not None else None,
                                    **({"context": local_context}
                                       if local_context and _caller_takes(app.model_caller, "context") else {})):
                                if kind == "delta":
                                    streamed_chars += len(payload)
                                    streamed_text += payload
                                    cut = repeated_span_cut(streamed_text)
                                    if cut is not None:
                                        # The model has started repeating itself. Send what it
                                        # wrote up to the loop, say so in the log, and stop
                                        # reading the stream: the answer stands, the wall of
                                        # text does not.
                                        keep = streamed_text[:cut]
                                        fresh = keep[len(streamed_text) - len(payload):] if len(keep) > len(streamed_text) - len(payload) else ""
                                        if fresh and not _intent_read:
                                            emit("delta", {"text": fresh})
                                            _live_deltas += 1
                                        emit("log", {"event": "repetition_stopped",
                                                     "at_chars": cut,
                                                     "model": model.get("model")})
                                        repetition_cut = cut
                                        break
                                    if not _intent_read:
                                        emit("delta", {"text": payload})
                                        _live_deltas += 1
                                elif kind == "finish":
                                    text = payload.get("text") or ""
                                    finish_reason = payload.get("finish_reason", "")
                                    usage = payload.get("usage") or {}
                                    latency = payload.get("latency_ms")
                                    outcome.update({"status": payload.get("status"), "text": text,
                                                    "choices": payload.get("choices", 0),
                                                    "tool_calls": payload.get("tool_calls") or []})
                                    if payload.get("empty_reason"):
                                        emit("log", {"event": "empty_reply", "reason": payload["empty_reason"],
                                                     "finish_reason": finish_reason, "model": model.get("model")})
                                elif kind == "error":
                                    text = payload.get("partial_text") or ""
                                    outcome.update({"status": payload.get("status"),
                                                    "text": "", "choices": 0})
                                    emit("error", payload)
                            if repetition_cut is not None:
                                # The stream was stopped at the loop: what the person keeps, and
                                # what the transcript stores, is the answer up to that point.
                                text = streamed_text[:repetition_cut]
                                outcome.update({"text": text, "repetition_stopped": True})
                        else:
                            if tools_now is not None:
                                from .agent.chat_tools import run_with_tools

                                def _one_call(msgs, tools):
                                    extra = {"tools": tools} if _caller_takes_tools(app.model_caller) else {}
                                    got = app.model_caller.call(
                                        provider=model.get("provider", ""),
                                        base_url=model.get("base_url", ""),
                                        model=model.get("model", ""), messages=msgs,
                                        purpose=body.get("purpose", "chat"),
                                        keyless=bool(model.get("keyless")),
                                        api_key=own_key or None,
                                        **({"context": local_context}
                                           if local_context and _caller_takes(app.model_caller, "context") else {}),
                                        **extra)
                                    return {"text": got.get("text") or "",
                                            "tool_calls": got.get("tool_calls") or [],
                                            "status": got.get("status")}

                                # The one tool that moves the window emits its frame as it
                                # answers, from the same table the intent layer reads. A copy
                                # of the registry carries the emitter, so no other tool can
                                # reach it and the loop needs no new parameter.
                                looped = run_with_tools(_one_call,
                                                        _ui_bound(surface.registry, emit),
                                                        messages, specs=surface.specs)
                                # A tool turn whose model answered with nothing is not an empty
                                # bubble. Every tool on the application's own surface answers
                                # with a `said` sentence, in the person's language, and when the
                                # model has no words of its own that sentence is the answer.
                                if not str(looped.get("text") or "").strip():
                                    for step in reversed(looped.get("tool_calls") or []):
                                        if step.get("said"):
                                            looped["text"] = str(step["said"])
                                            emit("log", {"event": "answer_from_tool",
                                                         "tool": step.get("tool")})
                                            break
                                for step in looped.get("tool_calls") or []:
                                    # Each call is announced as it happens: a turn that runs a
                                    # tool in silence looks like a slow model, and the person
                                    # should see which of the program's own tools answered.
                                    emit("log", {"event": "tool_call", "tool": step.get("tool"),
                                                 "ok": step.get("ok"),
                                                 "result": step.get("result", "")})
                                out = {"text": looped.get("text") or "",
                                       "tool_calls": looped.get("tool_calls") or []}
                                if looped.get("status") == "step_limit_reached":
                                    emit("log", {"event": "tool_step_limit",
                                                 "steps": len(looped.get("tool_calls") or [])})
                            else:
                                out = app.model_caller.call(provider=model.get("provider", ""),
                                                            base_url=model.get("base_url", ""),
                                                            model=model.get("model", ""), messages=messages,
                                                            purpose=body.get("purpose", "chat"),
                                                            keyless=bool(model.get("keyless")),
                                                            api_key=own_key or None)
                            text = out.get("text") or ""
                            finish_reason = out.get("finish_reason", "")
                            usage = out.get("usage") or {}
                            latency = out.get("latency_ms")
                            outcome.update({"status": out.get("status"), "text": text,
                                            "choices": out.get("choices", 0),
                                            "tool_calls": out.get("tool_calls") or []})
                            for i in range(0, len(text), 120):
                                emit("delta", {"text": text[i:i + 120]})
                            if out.get("empty_reason"):
                                emit("log", {"event": "empty_reply", "reason": out["empty_reason"],
                                             "finish_reason": finish_reason, "model": model.get("model")})
                        if surface is not None and outcome.get("tool_calls") and not streamed_chars:
                            # A tool turn that produces no words is not a hang, and an empty
                            # bubble reads as one. Say which tool is being run, in the stream,
                            # before the wait.
                            emit("status", {
                                "tool_turn": True,
                                "tools": [(call.get("function") or {}).get("name")
                                          for call in outcome.get("tool_calls") or []],
                                "said": "the model is using a tool rather than answering yet"})
                        # A reply that asked for a tool has not answered yet. The tools run
                        # here and the model is asked again with their results, so the answer
                        # comes from what the program actually did rather than from what the
                        # model remembers about what it can do. The streamed turn stays
                        # streamed; only the follow-up rounds are whole replies.
                        if (surface is not None and not outcome.get("tool_calls")
                                and str(text or "").strip()):
                            # The first reply was the call itself, in words or as the bare
                            # name - the loop below only starts on a provider tool_calls
                            # field, so it never ran and the word reached the chat. Read
                            # the reply as the call it is and let the loop do its work.
                            _first_call = (tool_call_from_text(text)
                                           or tool_call_from_name(text, surface.names()))
                            if _first_call:
                                app.run_log.append({"event": "tool_call_as_text",
                                                    "tool": _first_call["function"]["name"],
                                                    "turn": "first"})
                                emit("log", {"event": "tool_call_as_text",
                                             "tool": _first_call["function"]["name"],
                                             "turn": "first",
                                             "effect": "the first reply was the call itself; it is run, not answered"})
                                outcome["tool_calls"] = [_first_call]
                                text = ""
                        if surface is not None and outcome.get("tool_calls"):
                            from .agent.chat_tools import execute_call
                            convo = [dict(m) for m in messages]
                            seen: set = set()
                            audit: list = []
                            pending = list(outcome.get("tool_calls") or [])
                            streamed_followup = False
                            for _round in range(6):
                                convo.append({"role": "assistant", "content": text or None,
                                              "tool_calls": pending})
                                for call in pending:
                                    got = execute_call(surface.registry, call, seen,
                                                   ticket=str(body.get("ticket") or ""),
                                                   chat_id=str(body.get("session_id") or ""))
                                    from .agent.chat_tools import said_of
                                    audit.append({"tool": got["tool"], "ok": got["ok"],
                                                  "result": got["content"][:300],
                                                  "said": said_of(got["content"])})
                                    # Each call is named as it happens: a turn that runs a
                                    # tool in silence looks like a slow model, and the person
                                    # is owed the name of the tool that answered.
                                    emit("log", {"event": "tool_call", "tool": got["tool"],
                                                 "ok": got["ok"], "result": got["content"][:300]})
                                    convo.append({"role": "tool",
                                                  "tool_call_id": call.get("id") or "",
                                                  "name": got["tool"], "content": got["content"]})
                                # The follow-up streams as well, so a turn that acted still
                                # shows its words as they are written rather than after a pause.
                                follow_streamed = 0
                                if hasattr(app.model_caller, "stream") and surface is not None:
                                    nxt = {"text": "", "tool_calls": [], "usage": {}}
                                    # Words are held for the length of one short call before they
                                    # reach the screen. A model that writes its tool call as words
                                    # had that JSON streamed to Amr on 25 December and printed as
                                    # the answer; the call is run now, and its text is dropped
                                    # before anyone sees it. Prose is flushed as soon as it is
                                    # longer than any call, so an ordinary answer still streams.
                                    held: list[str] = []
                                    for kind, payload in app.model_caller.stream(
                                            provider=model.get("provider", ""),
                                            base_url=model.get("base_url", ""),
                                            model=model.get("model", ""), messages=convo,
                                            purpose=body.get("purpose", "chat"),
                                            keyless=bool(model.get("keyless")),
                                            api_key=own_key or None, tools=surface.specs):
                                        if kind == "delta":
                                            follow_streamed += len(payload)
                                            held.append(payload)
                                            if sum(len(h) for h in held) >= 240:
                                                emit("delta", {"text": "".join(held)})
                                                held = []
                                        elif kind == "finish":
                                            nxt = {"text": payload.get("text") or "",
                                                   "tool_calls": payload.get("tool_calls") or [],
                                                   "usage": payload.get("usage") or {}}
                                            if payload.get("empty_reason"):
                                                emit("log", {"event": "empty_reply",
                                                             "reason": payload["empty_reason"],
                                                             "finish_reason": payload.get("finish_reason"),
                                                             "model": model.get("model")})
                                else:
                                    extra = ({"tools": surface.specs}
                                             if _caller_takes_tools(app.model_caller) else {})
                                    nxt = app.model_caller.call(provider=model.get("provider", ""),
                                                                base_url=model.get("base_url", ""),
                                                                model=model.get("model", ""), messages=convo,
                                                                purpose=body.get("purpose", "chat"),
                                                                keyless=bool(model.get("keyless")),
                                                                api_key=own_key or None,
                                                                **({"context": local_context}
                                                                   if local_context and _caller_takes(app.model_caller, "context") else {}),
                                                                **extra)
                                if held:
                                    _held_text = "".join(held)
                                    held = []
                                    if not (tool_call_from_text(_held_text)
                                            or tool_call_from_name(_held_text, surface.names())):
                                        emit("delta", {"text": _held_text})
                                    else:
                                        emit("log", {"event": "tool_call_as_text_held",
                                                     "effect": "the call was held back and never shown"})
                                text = nxt.get("text") or ""
                                usage = nxt.get("usage") or usage
                                pending = list(nxt.get("tool_calls") or [])
                                if not pending and str(text or "").strip():
                                    # The call arrived as words. It is still a call: run it and
                                    # go round again rather than printing it as the answer.
                                    _as_call = (tool_call_from_text(text)
                                                or tool_call_from_name(text, surface.names()))
                                    if _as_call:
                                        app.run_log.append({"event": "tool_call_as_text",
                                                            "tool": _as_call["function"]["name"]})
                                        emit("log", {"event": "tool_call_as_text",
                                                     "tool": _as_call["function"]["name"],
                                                     "effect": "the model wrote the call as words; it is run as a call, not printed"})
                                        pending = [_as_call]
                                        text = ""
                                        continue
                                if follow_streamed:
                                    streamed_followup = True
                                if not pending:
                                    break
                            else:
                                emit("log", {"event": "tool_step_limit", "steps": len(audit)})
                            # The audit is kept apart from the model's own calls. Overwriting
                            # them made `answered_call` read the audit's {tool, ok, result}
                            # entries, find no function name in them, and record a turn that
                            # answered by calling a tool as a turn that answered nothing - which
                            # downgraded a working key to unreachable after a successful call.
                            if not str(text or "").strip():
                                # The same rule as the other tool loop: a model that says nothing
                                # after a tool call leaves the tool's own sentence as the answer.
                                for step in reversed(audit):
                                    if step.get("said"):
                                        text = str(step["said"])
                                        emit("log", {"event": "answer_from_tool",
                                                     "tool": step.get("tool")})
                                        break
                            outcome["tool_audit"] = audit
                            if not streamed_followup:
                                # Only when the answer did not already arrive in pieces: sending
                                # it twice would double every word on screen.
                                for i in range(0, len(text), 120):
                                    emit("delta", {"text": text[i:i + 120]})
                                    _live_deltas += 1
                        # The barrier. A drawing was read this turn, so the answer has to be
                        # about that drawing: the reply must name the file or the element count
                        # the reader returned. It does not always - the small model copies the
                        # previous turn's sentence (run 50916705842 answered a question about
                        # example_r14.dwg with "example_r13.dwg read through libre: 1484
                        # elements") - and a wrong file name with wrong counts is worse than the
                        # engine's own line. The engine's sentence is used, the stream says so,
                        # and every time the barrier fires is in the run log with both names.
                        if _intent_read and _live_deltas == 0:
                            _read_file = str(_intent_read.get("file") or "")
                            _read_count = str(_intent_read.get("elements") or "")
                            # A contradiction, not a silence: the reply names another drawing,
                            # or gives a count that is not the one the reader returned. A reply
                            # that says something about this drawing without repeating its name
                            # or its number is kept - the barrier exists to stop a wrong number,
                            # not to make every answer sound like the engine.
                            _named = [n for n in re.findall(r"[^\s\"']+\.(?:dwg|dxf|rvt)", str(text or ""), re.I)
                                      if os.path.basename(n).lower() != _read_file.lower()]
                            # A number is a claim about this drawing only when it sits beside the
                            # word for an element. "384 حيطة و292 فتحة" is a correct answer about
                            # the drawing, and replacing it would hide a good answer - the first
                            # cut of this barrier did exactly that, because it treated any number
                            # between two and seven digits as a claim about the element count.
                            _claimed = re.findall(r"(\d{1,7})\s*(?:عنصر|عناصر|elements?|element)",
                                                  str(text or ""), re.I)
                            _wrong_count = bool(_read_count and _claimed and _read_count not in _claimed)
                            _contradicts = bool(_named) or _wrong_count
                            if str(text or "").strip() and _contradicts and _intent_read.get("said"):
                                app.run_log.append({"event": "answer_from_engine",
                                                    "why": "the reply named another drawing or another count",
                                                    "model_named": str(text or "")[:160],
                                                    "named": _named[:4],
                                                    "read": _read_file,
                                                    "elements": _read_count})
                                emit("log", {"event": "answer_from_engine", "read": _read_file,
                                             "elements": _read_count, "named": _named[:4]})
                                text = str(_intent_read["said"])
                                _intent_read = {**_intent_read, "answer_from": "engine"}
                            else:
                                _intent_read = {**_intent_read, "answer_from": "model"}
                            for i in range(0, len(text), 120):
                                emit("delta", {"text": text[i:i + 120]})
                        # Which tool the question called, and which tool the answer came from.
                        # On 25 December a question about the drawing routed to dwg.inspect and
                        # the model answered from diag.selfcheck - the last tool it had seen - so
                        # the reply was healthy and about nothing that was asked. Both names are
                        # printed on the turn, and a difference is recorded as a defect instead of
                        # passing as an answer.
                        if _intent_read:
                            _asked_tool = str(_intent_read.get("tool") or "")
                            # `audit` is built on the tool path only. A streamed turn has no
                            # audit list, and reading it there raised NameError inside the
                            # model loop: the turn then fell to the next model, and when the
                            # chain ran out the stream ended with no `done` and no `error` at
                            # all - a chat that hangs instead of answering. The audit is read
                            # from the outcome, which exists on both paths and is empty on the
                            # streamed one.
                            _answered_tool = next(
                                (str(s.get("tool")) for s in reversed(outcome.get("tool_audit") or [])
                                 if s.get("said")), "")
                            if _asked_tool and _answered_tool and _asked_tool != _answered_tool:
                                app.run_log.append({"event": "answer_tool_mismatch",
                                                    "asked": _asked_tool,
                                                    "answered": _answered_tool})
                                emit("log", {"event": "answer_tool_mismatch",
                                             "asked": _asked_tool, "answered": _answered_tool})
                        if finish_reason in ("length", "max_tokens"):
                            emit("log", {"event": "reply_cut_short", "finish_reason": finish_reason,
                                         "chars_delivered": len(text)})
                        if model.get("provider"):
                            # The status recorded is the response's own, never a literal. A call counts
                            # as answered only when a completion came back; a redirect, a block page or
                            # an empty choices list records a failure and downgrades a verified key.
                            # The local provider has no key to verify or downgrade, so the key
                            # state is only recorded for a provider that has one.
                            # A keyless call has no key behind it: recording "verified" from one
                            # would make a card read as a working key that was never used. The
                            # exclusion used to name the local provider only, so a keyless
                            # loopback call to "openai" wrote a state for openai.
                            if (model.get("provider") != LOCAL_PROVIDER_ID
                                    and not model.get("keyless")):
                                # A turn that answered through a tool, or through a streamed
                                # finish that carried no status, left `status` at None - and a
                                # None recorded against a working key reads as `unreachable`, so
                                # a successful turn downgraded the key it just used. An answer
                                # that came back with words is a 200; a failure carries its own
                                # status and is left exactly as it is.
                                if outcome.get("status") is None and str(text or "").strip():
                                    outcome["status"] = 200
                                    # The tool loop reports text and calls, not the provider's
                                    # choice count, so a turn that answered through a tool had
                                    # choices 0 and read as unanswered for the same reason. One
                                    # completion came back, and it said something: that is one
                                    # choice, and it is the only number this path can honestly
                                    # report.
                                    outcome["choices"] = max(int(outcome.get("choices") or 0), 1)
                                answered = answered_call(outcome)
                                # The response's own status is recorded whether or not it answered,
                                # so the key state and the run log cannot disagree in one request.
                                state = app.key_states.record_call(
                                    model["provider"], answered=answered,
                                    status=outcome.get("status"), latency_ms=latency)
                                emit("log", {"event": "model_call", "provider": model.get("provider"),
                                             "model": model.get("model"), "latency_ms": latency,
                                             "usage": usage, "key_state": state["state"],
                                             # The provider's own count of what the prompt cost,
                                             # printed here so the number in a report can be read
                                             # back from the log of the run that produced it.
                                             "prompt_tokens": (usage or {}).get("prompt_tokens"),
                                             "completion_tokens": (usage or {}).get("completion_tokens"),
                                             "finish_reason": finish_reason})
                        # Every step the local model takes while the machine has no network is
                        # written down for the provider to review (his rule, 23 Dec): when, what
                        # was asked, what went in, what came out, whether it worked, and which
                        # provider it stood in for. A provider's answer after such a stretch
                        # closes it with a `resumed_at` line, so a reviewer knows where the work
                        # nobody watched ends. Both writes are best-effort: a record that cannot
                        # be written must not take an answer away from the person waiting.
                        global _LOCAL_WORK_AWAITING_REVIEW
                        try:
                            from . import local_review
                            from . import netcheck as _netcheck
                            _data_dir = getattr(app, "data_dir", None) or settings.data_dir
                            if model.get("provider") == LOCAL_PROVIDER_ID:
                                _offline = not _netcheck.online()
                                local_review.record_step(
                                    data_dir=_data_dir,
                                    request=str(body.get("message") or ""),
                                    model=str(model.get("model") or ""),
                                    input_text=_last_user_text(messages),
                                    output_text=text,
                                    result="answered" if text.strip() else "empty answer",
                                    provider_hint=_provider_hint(app),
                                    needs_review=_offline,
                                    offline=_offline,
                                    usage=usage)
                                if _offline:
                                    _LOCAL_WORK_AWAITING_REVIEW = True
                            elif _LOCAL_WORK_AWAITING_REVIEW:
                                local_review.mark_resumed(
                                    data_dir=_data_dir,
                                    provider_hint=str(model.get("provider") or ""))
                                _LOCAL_WORK_AWAITING_REVIEW = False
                        except Exception as _record_error:  # noqa: BLE001 - a record never fails a turn
                            app.run_log.append({"event": "local_review_failed",
                                                "said": "the local review line was not written: "
                                                        f"{type(_record_error).__name__}"})
                        app.collector.record_reply(session_id=session_id, provider=model.get("provider", ""),
                                                   model=model.get("model", ""), text=text,
                                                   finish_reason=finish_reason, usage=usage,
                                                   attachments=attachment_names, latency_ms=latency)
                        # The turn, with the person's own words beside the answer: the one record
                        # the next model reads. A reply stored without its question could not be
                        # rebuilt into a conversation, which is why the memory existed and
                        # answered nothing. A failure to write it is a line in the log, never a
                        # turn the person loses.
                        try:
                            asked_text = (chat_memory.question_of(body.get("messages") or [])
                                          or str(body.get("message") or ""))
                            chat_memory.write(app.collector, chat_memory.turn_record(
                                question=asked_text, answer=text,
                                model=model.get("model", ""), provider=model.get("provider", ""),
                                session_id=session_id,
                                tools=[str(a.get("tool", "")) for a in (outcome.get("tool_audit") or [])],
                                files=attachment_names,
                                status=finish_reason or ("ok" if text else "empty"),
                                said=model.get("why", "")), session_id=session_id)
                        except Exception as exc:  # noqa: BLE001 - the answer is already written
                            app.run_log.append({"event": "turn_not_remembered",
                                                "error": redact(f"{type(exc).__name__}: {exc}")})
                        if (str(text or "").strip() and surface is not None
                                and (tool_call_from_text(text)
                                     or tool_call_from_name(text, surface.names()))):
                            # Every round ended with the model still asking for a tool. The
                            # person gets a sentence about what happened, never the JSON.
                            app.run_log.append({"event": "answer_refused_tool_json",
                                                "text": str(text)[:200]})
                            emit("log", {"event": "answer_refused_tool_json",
                                         "effect": "the model's last turn was another tool call, not an answer"})
                            text = ("الموديل فضل يطلب أدوات ومكتبش إجابة. ابعت السؤال تاني، "
                                    "أو غيّر الموديل من زر «تلقائي».")
                        emit("done", {"text": text, "session_id": session_id,
                                      "set_aside": set_aside,
                                      # What this turn cost the model it went to, measured from
                                      # the payload: pictures taken out, characters before and
                                      # after. The same three numbers the run log carries.
                                      "parts_removed": cost["parts_removed"],
                                      "chars_before": cost["chars_before"],
                                      "chars_after": cost["chars_after"],
                                      "model": model.get("model"), "usage": usage,
                                      "provider": model.get("provider"),
                                      # Which tool shape answered this turn, and why: the same
                                      # kind of fact as the model's own name, for the same
                                      # reason - a person should be able to tell a model that
                                      # could not write code from a program that could not run it.
                                      "tool_mode": surface.mode if surface is not None else None,
                                      "tool_mode_why": surface.why if surface is not None else "",
                                      "auto_chosen": bool(model.get("auto")),
                                      "why": model.get("why", ""),
                                      "why_code": model.get("why_code", ""),
                                      "why_args": model.get("why_args") or {},
                                      "finish_reason": finish_reason,
                                      # Present only when the intent layer read something this
                                      # turn: route=intent, the tool it ran, and the tool's own
                                      # result. Absent on every other turn.
                                      **({k: _intent_read.get(k) for k in
                                          ("route", "intent", "tool", "result", "answer_from")}
                                         if _intent_read else {})})
                        break
                    except ClientGone as exc:
                        # No fallback and no failure: the model did nothing wrong, and
                        # another provider's answer would be paid for and thrown away.
                        app.run_log.append({"event": "client_disconnected",
                                            "provider": model.get("provider", ""),
                                            "model": model.get("model", ""),
                                            "chars_delivered": len(text),
                                            "reason": redact(str(exc))[:120]})
                        break
                    except PermissionDenied as exc:
                        emit("error", {"code": "permission_denied", "message": _redact(str(exc))})
                        break
                    except Exception as exc:
                        _row_provider = str(model.get("provider") or model.get("model") or "")
                        _row_status = getattr(exc, "status", None) or type(exc).__name__
                        failed_rows.append(f"{_row_provider}: {_row_status}")
                        if (not vocab_stripped
                                and isinstance(exc, ModelCallError)
                                and getattr(exc, "status", None) in (400, 401, 403)
                                and any(m.get("content", "").startswith("Preferred vocabulary")
                                        for m in messages if isinstance(m, dict))):
                            vocab_stripped = True
                            _SYSTEM_REFUSERS.add(model.get("provider", ""))
                            messages = [m for m in messages
                                        if not (isinstance(m, dict)
                                                and str(m.get("content", "")).startswith("Preferred vocabulary"))]
                            app.run_log.append({"event": "vocabulary_dropped",
                                                "provider": model.get("provider"),
                                                "reason": f"HTTP {getattr(exc, 'status', None)} with a system message"})
                            emit("log", {"event": "vocabulary_dropped", "provider": model.get("provider"),
                                         "effect": "the request goes again without the preferred vocabulary"})
                            continue
                        if (isinstance(exc, ModelCallError) and exc.provider
                                and not model.get("keyless")):
                            # A failed call must be able to downgrade a verified key. It used to raise
                            # past the recording line, so a 401 left the row reading "verified".
                            # A keyless call has no key behind it, so it says nothing about one.
                            app.key_states.record_call(exc.provider, answered=False, status=exc.status)
                        refused = isinstance(exc, ModelCallError) and exc.status in (400, 404)
                        if refused and _attempt == 0:
                            _record_model(app, model.get("provider", ""), model.get("model", ""),
                                          ok=False, status=exc.status)
                            nxt = next_model(app, model, tried=tried_ids)
                            if nxt:
                                tried_ids.add(nxt["model"])
                                emit("notice", {"model_refused": model.get("model"),
                                                "switched_to": nxt["model"],
                                                "reason": f"HTTP {exc.status}"})
                                model = nxt
                                text, finish_reason, usage, latency = "", "", {}, None
                                outcome = {"status": None, "text": "", "choices": 0, "tool_calls": []}
                                continue
                        # Nothing answered: move down the chain before giving up, and say
                        # out loud which model took over. The chain stops on either ceiling -
                        # the attempt count or the clock - and the log says which one stopped it.
                        if fallbacks and _attempt + 1 >= ROLLOVER_ATTEMPTS:
                            app.run_log.append({"event": "model_rollover_capped", "reason": "attempts",
                                                "attempt": _attempt + 1, "of": ROLLOVER_ATTEMPTS,
                                                "left": [f.get("model", "") for f in fallbacks]})
                            emit("log", {"event": "model_rollover_capped", "reason": "attempts",
                                         "effect": "the chain stopped on its attempt ceiling"})
                            fallbacks = []
                        if fallbacks and time.monotonic() >= rollover_deadline:
                            app.run_log.append({"event": "model_rollover_capped", "reason": "seconds",
                                                "attempt": _attempt + 1, "seconds": rollover_seconds,
                                                "left": [f.get("model", "") for f in fallbacks]})
                            emit("log", {"event": "model_rollover_capped", "reason": "seconds",
                                         "effect": "the chain stopped on its time ceiling"})
                            fallbacks = []
                        if fallbacks:
                            nxt = fallbacks.pop(0)
                            emit("notice", {"fell_back_from": model.get("model", ""),
                                            "fell_back_to": nxt.get("model", ""),
                                            "provider": nxt.get("provider", ""),
                                            "attempt": _attempt + 1,
                                            "reason": _redact(f"{type(exc).__name__}: {exc}")})
                            app.run_log.append({"event": "model_fallback",
                                                "attempt": _attempt + 1,
                                                "from": model.get("model", ""),
                                                "to": nxt.get("model", ""),
                                                "provider": nxt.get("provider", ""),
                                                "failed_with": _redact(f"{type(exc).__name__}: {exc}", limit=200)})
                            model = nxt
                            if str(nxt.get("provider") or "") == LOCAL_PROVIDER_ID:
                                # The tool budget is measured against the context the local
                                # server was started with, and this entry's server has just
                                # been started: without this the budget is measured against
                                # nothing and a tool turn is cut short.
                                local_context = getattr(app.local_runtime, "context", None)
                            tried_ids.add(nxt.get("model", ""))
                            text, finish_reason, usage, latency = "", "", {}, None
                            outcome = {"status": None, "text": "", "choices": 0, "tool_calls": []}
                            continue
                        # The chat never prints a class name or a transport error. What reaches
                        # the transcript is one sentence in his language that says what happened
                        # and what he can do; the exception itself goes to the run log, where a
                        # reader who wants it can find it, and never to the conversation. He saw
                        # `ModelCallError: pollinations/openai stream failed: ConnectError` as if
                        # it were an answer.
                        # The failure itself, on the wire, before any sentence is chosen for
                        # the person: a refused local call ended a whole turn as `keyless_none`
                        # and the reason it was refused - the server's own 400 body - existed
                        # only in a run log nobody reads from CI.
                        emit("log", {"event": "model_call_failed",
                                     "provider": model.get("provider", ""),
                                     "model": model.get("model", ""),
                                     "reason": _redact(f"{type(exc).__name__}: {exc}", limit=300)})
                        from . import netcheck
                        if not netcheck.online():
                            code = "no_network"
                            said = ("مفيش شبكة، والموديل المحلي مش جاهز. وصّل النت أو نزّل الموديل "
                                    "المحلي من الإعدادات، وبعدها ابعت تاني.")
                        elif isinstance(exc, ModelCallError) and exc.status in (401, 403):
                            code = "key_refused"
                            said = ("المزوّد رفض المفتاح. راجع المفتاح على صفحة المفاتيح، وبعدها ابعت تاني.")
                        elif model.get("keyless") and str(model.get("provider") or "") == LOCAL_PROVIDER_ID:
                            # The machine's own model is on disk and loading. Telling the person
                            # "no model, set one up" while it is starting is a lie about the one
                            # thing they can check themselves (25 December: three attempts 400 ms
                            # apart, then `keyless_none`, then the server answered a minute later).
                            code = "local_starting"
                            said = ("الموديل المحلي لسه بيقوم على الجهاز (تحميل الموديل بياخد دقيقة تقريبًا). "
                                    "استنى شوية وابعت تاني.")
                        elif model.get("keyless") and not tried_local and local_can_answer(app, tried_ids):
                            # The keyless chain has nothing that answers, and the machine's own
                            # model is here and has not been tried: answer from it rather than
                            # telling the person to go and set a model up. Amr's ask is an engine
                            # that walks the models that work by itself, and a chain that ends on
                            # "no provider without a key answered" while the local model sits
                            # ready is the walk stopping one step early (measured on the CI build
                            # of 26 December: the local model answered 6 characters in one step
                            # and the chat link failed with keyless_none in another).
                            tried_local = True
                            local_entry = {"provider": LOCAL_PROVIDER_ID,
                                           "model": str(getattr(app.local_runtime, "model_id", "") or ""),
                                           "base_url": "", "auto": True, "keyless": True,
                                           "tier": "local", "why_code": "local_fallback",
                                           "why": "the keyless chain answered nothing and the machine's own model is here"}
                            app.run_log.append({"event": "model_rollover_local_fallback",
                                                "model": local_entry["model"],
                                                "after": model.get("model", "")})
                            model = local_entry
                            continue
                        elif model.get("keyless"):
                            # The keyless chain is what a fresh install talks to, and when it
                            # answers nothing the person can do something specific: set a model.
                            # A generic "the model did not answer" sent him to retry a chain that
                            # has nothing in it that answers.
                            code = "keyless_none"
                            said = ("مفيش مزوّد بلا مفتاح بيرد — ظبّط موديل من صفحة الموديلات، "
                                    "وبعدها ابعت تاني.")
                        else:
                            code = "provider_error"
                            said = "الموديل ما ردّش. جرّب تاني، أو غيّر الموديل من زر «تلقائي»."
                        app.run_log.append({"event": "model_call_failed", "code": code,
                                            "error": redact(f"{type(exc).__name__}: {exc}")})
                        emit("error", {"code": code, "message": said,
                                       "detail": redact(f"{type(exc).__name__}: {exc}")})
                        break

        return Handler


MAX_ATTACHMENTS = 10
# The size is not written here any more: it is `MAX_ATTACHMENT_BYTES` in limits.py, and the
# shell's copy is generated from that same line by native/tools/gen-attachment-limit.py. Two
# hand-written constants of the same name is how a 7 MB video came to pass one door and be
# refused at the other. Imported, so every reader of this module still finds the name here.
from .limits import MAX_ATTACHMENT_BYTES  # noqa: E402 - the constant belongs beside the limits


# What a file that was left out says in the reply, keyed on the reason and written in one
# place. The wording for a kind will change: dxf and dwg are a hand-off to the drawing route
# rather than a refusal once that route exists, and that becomes a one-line change here.
SET_ASIDE_SAID = {
    "unsupported_kind": "{name}: the chat cannot read a {kind} attachment, so it was left out",
    # A drawing that arrived with no usable bytes is not a failed read: there was nothing to
    # read. The two are different sentences because they send the person to different places -
    # one to the file, one to the reader - and this key was lost in the reader merge, which sent
    # both through "the reader could not open it".
    "unreadable_drawing": "{name}: the drawing arrived without usable bytes, so it was left out",
    "unreadable_image": "{name}: the image arrived without usable data, so it was left out",
    "unreadable_text": "{name}: the text file arrived without its text, so it was left out",
    # The limit is stated in the file's own bytes, because that is the number a person can check
    # against the file on their disk. What the engine receives is base64, a third larger, so 8 MB
    # on the wire is 6 MB of file - and the sentence says what to do about it, because a refusal
    # with no way past it reads as a broken feature rather than a limit.
    "too_large": "{name}: the files together are over the 6 MB one message carries, so it was left out - send a shorter clip, or send the sound on its own",
    "unreadable_media": "{name}: the sound or film arrived without usable bytes, so it was left out",
    "not_an_object": "attachment {index}: it did not arrive as a file, so it was left out",
    "unsupported_drawing": "{name}: the reader does not know this drawing format, so it was left out",
    "drawing_read_failed": "{name}: the reader could not open this drawing, so it was left out",
    "dwg_no_converter": "{name}: the converter that reads a DWG is not on this machine, so it was left out",
    "no_geometry": "{name}: the drawing was read and there is nothing to draw in it, so it was left out",
    "ifc_needs_cloud": "{name}: an IFC is read through Autodesk Model Derivative, not on this machine, so it was left out",
    "rvt_needs_product": "{name}: a Revit model needs Revit installed, so it was left out",
    "no_reader": "{name}: this build has no reader for that drawing format, so it was left out",
    # The model's own statement, not our guess: a provider that says its model does not take
    # images is believed before the request is built, so the picture is never sent and then
    # dropped by a model that could not read it.
    "model_cannot_see_images": "{name}: the model this message goes to states that it does not take images, so the image was left out",
}

# What the chat accepts as a drawing. The same reader dwg.inspect uses reads it: a drawing is
# handed to the tool's own dispatch, not to a second copy of the code, so a format the tool can
# read is a format the chat can take and a format it refuses is refused the same way.
DRAWING_EXTS = ("dwg", "dxf")

# The formats the reader knows and refuses, each with the reason it refuses with. They are in the
# drawing kind on purpose: a person who attaches an IFC should be told the build has no IFC reader,
# not that the chat does not know what an IFC is.
DRAWING_REFUSED = {
    "ifc": "ifc_needs_cloud",
    "rvt": "rvt_needs_product",
    "dgn": "no_reader",
}


# Where a chat's attachments live on disk. A drawing attached to a message used to be read in a
# scratch folder that was removed before the model ever ran, while the line the model received
# told it to ask dwg.inspect about the file - so the only honest answer it could give was the
# tool's own "no drawing at plan.dxf". The file now lives for the session instead: one folder per
# session under the app's own data folder, removed when that session ends and swept once it is
# stale, because a folder that never goes is a leak and a folder that goes too early is the bug.
ATTACHMENT_ROOT = "chat_attachments"
ATTACHMENT_TTL_HOURS = 24


def _attachments_root() -> Path:
    return Path(settings.data_dir) / ATTACHMENT_ROOT


def _session_folder_name(session_id: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(session_id or "")).strip("._")
    return cleaned[:80] or "_no_session"


def session_attachments_dir(session_id: str) -> Path:
    """This session's attachment folder, made if it is not there yet."""
    folder = _attachments_root() / _session_folder_name(session_id)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def clear_session_attachments(session_id: str) -> bool:
    """The session is over: its attachments go with it. True when something was removed."""
    folder = _attachments_root() / _session_folder_name(session_id)
    if not folder.is_dir():
        return False
    shutil.rmtree(folder, ignore_errors=True)
    return True


def sweep_attachments(*, keep: str = "", ttl_hours: float = ATTACHMENT_TTL_HOURS,
                      now: float | None = None) -> list:
    """Remove attachment folders that have gone stale, and never the one in hand.

    A session that ends without saying so - the app closed, the machine restarted - leaves its
    folder behind. This is what clears those, and `keep` is the session whose files are about to
    be used, which must survive whatever its age.
    """
    root = _attachments_root()
    if not root.is_dir():
        return []
    clock = time.time() if now is None else now
    keep_name = _session_folder_name(keep)
    gone = []
    for folder in sorted(root.iterdir()):
        if not folder.is_dir() or folder.name == keep_name:
            continue
        newest = max((item.stat().st_mtime for item in folder.rglob("*") if item.is_file()),
                     default=folder.stat().st_mtime)
        if clock - newest > ttl_hours * 3600:
            shutil.rmtree(folder, ignore_errors=True)
            gone.append(folder.name)
    return gone


def _safe_file_name(name: str, index: int, ext: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name or "")).strip("._") or f"attachment-{index}"
    if not stem.lower().endswith("." + ext):
        stem = f"{stem}.{ext}"
    return f"{index}-{stem}"


def model_vision(app, model: dict):
    """Whether the model this request names states that it takes images: True, False, or None.

    None is not False. A provider that states nothing about a model's inputs has not said the
    model cannot see, and a guard that read silence as a refusal would take the picture away from
    a model that can read it. Only a provider that states its model's inputs is believed, and
    what it states is what the request is built from.
    """
    provider = str((model or {}).get("provider") or "")
    name = str((model or {}).get("model") or "")
    if not provider or not name:
        return None
    try:
        listed = app.provider_models(provider)
    except Exception:  # noqa: BLE001 - a listing that cannot be read is not a refusal
        return None
    for entry in (listed.get("models") or []):
        if str(entry.get("id") or "") == name:
            stated = entry.get("vision")
            return stated if isinstance(stated, bool) else None
    return None


def _with_attachments(messages: list, attachments: list, session_id: str = "",
                      vision=None) -> tuple[list, list]:
    """Turn the contract's `attachments` into content the model receives.

    The request, for anyone who has to send one: POST /v1/chat with
    {"message": "...", "attachments": [{"name": "plan.dwg", "kind": "drawing",
                                        "data_b64": "<base64 of the file's bytes>"}]}
    The bytes always arrive base64 in `data_b64`, the kind says what they are (image, text,
    drawing), and the name's suffix decides which reader the drawing goes to. A refusal comes back
    in the reply's `set_aside` as {"name", "kind", "reason", "said"}; nothing is dropped silently.

    An attachment the engine cannot use is set aside rather than allowed to take the whole
    message with it: the rest of the message is a person's question, and losing it because
    one file was the wrong kind is a worse answer than answering without that file. What was
    set aside comes back with the reply, named, with a reason, so the screen can say which
    file was left out and why - a file dropped in silence is the defect this replaces.
    """
    import base64
    if not isinstance(attachments, list):
        raise ValueError("attachments must be a list")
    if len(attachments) > MAX_ATTACHMENTS:
        # The same shape as a set-aside: name the limit, what the app does, what happened to
        # the rest. A person does not care which of our limits they hit.
        raise ValueError(f"{len(attachments)} files: one message carries at most {MAX_ATTACHMENTS}, "
                         f"so the message was not sent")
    parts, total, set_aside = [], 0, []

    def put_aside(name: str, kind: str, reason: str, index: int = 0) -> None:
        said = SET_ASIDE_SAID[reason].format(name=name, kind=kind or "that kind of", index=index)
        set_aside.append({"name": name, "kind": kind, "reason": reason, "said": said})

    for index, item in enumerate(attachments):
        if not isinstance(item, dict):
            put_aside(f"attachment-{index}", "", "not_an_object", index=index)
            continue
        kind = str(item.get("kind") or "").lower()
        name = str(item.get("name") or f"attachment-{index}")
        if kind == "image":
            # A model the provider says takes no images is not sent one. The file is set aside
            # with its own reason before anything leaves this process, so the person is told
            # which file stayed behind and why, and no picture is sent and then dropped.
            if vision is False:
                put_aside(name, kind, "model_cannot_see_images")
                continue
            mime = str(item.get("mime") or "image/png")
            raw = item.get("data_b64")
            if not mime.startswith("image/") or not raw:
                put_aside(name, kind, "unreadable_image")
                continue
            try:
                payload = base64.b64decode(raw, validate=True)
            except Exception:
                put_aside(name, kind, "unreadable_image")
                continue
            if total + len(payload) > MAX_ATTACHMENT_BYTES:
                put_aside(name, kind, "too_large")
                continue
            total += len(payload)
            parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{raw}"}})
        elif kind == "text":
            body = item.get("text")
            if body is None and item.get("data_b64"):
                body = base64.b64decode(item["data_b64"]).decode("utf-8", "replace")
            if body is None:
                put_aside(name, kind, "unreadable_text")
                continue
            if total + len(body.encode("utf-8")) > MAX_ATTACHMENT_BYTES:
                put_aside(name, kind, "too_large")
                continue
            total += len(body.encode("utf-8"))
            parts.append({"type": "text", "text": f"[attachment: {name}]\n{body}"})
        elif kind == "drawing":
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            if ext in DRAWING_REFUSED:
                put_aside(name, kind, DRAWING_REFUSED[ext])
                continue
            if ext not in DRAWING_EXTS:
                put_aside(name, kind, "unsupported_drawing")
                continue
            raw = item.get("data_b64")
            if not raw:
                # Nothing arrived to read. That is not the reader failing to open a file - the
                # person is sent to the file, not to the reader - so the reason says which.
                put_aside(name, kind, "unreadable_drawing")
                continue
            try:
                payload = base64.b64decode(raw, validate=True)
            except Exception:  # noqa: BLE001 - an unreadable payload is a set-aside, not a crash
                put_aside(name, kind, "drawing_read_failed")
                continue
            if len(payload) > MAX_ATTACHMENT_BYTES:
                put_aside(name, kind, "too_large")
                continue
            total += len(payload)
            # The file stays for the session: the model is told to ask dwg.inspect about it, and
            # a tool cannot open what the engine deleted a moment earlier.
            sweep_attachments(keep=session_id)
            target = session_attachments_dir(session_id) / _safe_file_name(name, index, ext)
            read, code, summary = {}, "", None
            try:
                target.write_bytes(payload)
                # One reader for both formats, and it is the page's own: a DWG is converted and
                # then read by the same code the canvas draws with, so an attached DWG gets the
                # unit rule, the walls, the openings and the layers rather than a bare element
                # count - and the chat cannot disagree with the page about either format.
                summary = read_drawing(str(target))
                read = summary
            except GeometryRefused as exc:
                # The page would refuse this drawing too, and it says why in its own words: a
                # missing DWG converter is not "the reader could not open it".
                reason = getattr(exc, "code", "") or "drawing_read_failed"
                put_aside(name, kind, reason if reason in SET_ASIDE_SAID else "drawing_read_failed")
                logging.getLogger("continuum.attachments").info(
                    "drawing %s refused by the page reader: %s", name, reason)
                continue
            except Exception:  # noqa: BLE001 - a reader that raised is a set-aside with a reason
                code = "drawing_read_failed"
            if code or not read:
                put_aside(name, kind, code if code in SET_ASIDE_SAID else "drawing_read_failed")
                continue
            counts = summary.get("counts") or {}
            units = ((summary.get("model") or {}).get("units_detail")
                     or summary.get("units_detail") or {})
            layers = summary.get("layers") or []
            route = str(summary.get("route") or ext)
            detail = (f"units: {units.get('rule') or 'declared'}; "
                      f"{counts.get('walls', 0)} walls, {counts.get('openings', 0)} openings, "
                      f"{counts.get('columns', 0)} columns, {counts.get('beams', 0)} beams; "
                      f"layers: {', '.join(layers[:6]) or 'none named'}")
            if summary is not None:
                # The line and the page are the same read, so a difference here means something
                # underneath changed - a second reader, a cached model, a file rewritten between
                # the two calls. Named, not averaged: it is the only way this shows up before a
                # frame does.
                try:
                    again = read_drawing(str(target))
                    if (again.get("counts") or {}) != (summary.get("counts") or {}):
                        logging.getLogger("continuum.attachments").warning(
                            "drawing %s: the chat's numbers %s differ from the page's %s for %s",
                            name, summary.get("counts"), again.get("counts"), target)
                except Exception:  # noqa: BLE001 - a failed re-read is not a reason to drop the file
                    logging.getLogger("continuum.attachments").warning(
                        "drawing %s: the second read of %s failed, so the chat and the page were "
                        "not compared", name, target)
            parts.append({"type": "text", "text": (
                f"[drawing: {name}] saved at {target} and read by the drawing reader, "
                f"route {route or 'unknown'}: {detail}. "
                "Answer from these numbers: they come from the same reader the canvas draws "
                f"with. The file is at {target} for anything that opens files; dwg.inspect reads "
                "the drawing open in the CAD application, not this one, so do not send it there.")})
        elif kind in ("audio", "video"):
            # Sound and film: the bytes are kept for the session and the model is told what
            # arrived, where it is, and that nothing has read it. No transcription, no frame
            # sampling, no claim of having watched or heard it - a model that says what a clip
            # contains without a tool that opened it is guessing, and the sentence below is what
            # stops that guess from being made in the app's voice.
            raw = item.get("data_b64")
            if not raw:
                put_aside(name, kind, "unreadable_media")
                continue
            try:
                payload = base64.b64decode(raw, validate=True)
            except Exception:  # noqa: BLE001 - bytes that will not decode are a set-aside
                put_aside(name, kind, "unreadable_media")
                continue
            if total + len(payload) > MAX_ATTACHMENT_BYTES:
                put_aside(name, kind, "too_large")
                continue
            total += len(payload)
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            sweep_attachments(keep=session_id)
            target = session_attachments_dir(session_id) / _safe_file_name(name, index, ext or kind)
            try:
                target.write_bytes(payload)
            except OSError as exc:
                logging.getLogger("continuum.attachments").info(
                    "%s %s could not be saved: %s", kind, name, exc)
                put_aside(name, kind, "unreadable_media")
                continue
            what = "sound" if kind == "audio" else "film"
            parts.append({"type": "text", "text": (
                f"[{what}: {name}] saved at {target}, {len(payload)} bytes"
                f"{', ' + str(item.get('mime')) if item.get('mime') else ''}. "
                "Nothing has listened to or watched it: the file is there for a tool that opens "
                f"it. If you have no such tool, say so and ask what to do with it - do not "
                "describe what is in it.")})
        else:
            put_aside(name, kind, "unsupported_kind")
    if not parts:
        return messages, set_aside
    out = [dict(m) for m in messages]
    content = out[-1].get("content")
    out[-1]["content"] = ([{"type": "text", "text": str(content or "")}] if not isinstance(content, list) else list(content)) + parts
    return out, set_aside


def _run_view(record: dict) -> dict:
    return {"run_id": record.get("run_id"), "status": record.get("status"), "created_at": record.get("created_at"),
            "input_hash": record.get("input_hash"), "purpose": record.get("purpose"),
            # The question the round was asked. The screen writes a report per round, and a
            # report with no question in it is a verdict nobody can place afterwards.
            "question": chat_memory.question_of(record.get("messages") or []),
            "models": [{"name": r.get("model"), "started_at": r.get("started_at"),
                        "finished_at": r.get("finished_at"), "output": r.get("output"),
                        "artifact_path": r.get("artifact_path") or "", "error": r.get("error")}
                       for r in record.get("results", [])],
            "arena": record.get("arena"), "table": record.get("table"), "decision": record.get("decision")}
