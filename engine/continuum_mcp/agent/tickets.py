"""One call, one ticket: the person's approval for a single write, spent once.

The gate in `write_gate` decides which classes may never run unattended. This file is the other
half: the thing a person can hand back so that one exact call runs.

A ticket is bound to three things - the tool's name, a digest of the exact arguments, and the
chat it was asked in - and it moves through three states: `pending` when the refusal names it,
`issued` when the person's own words or a pressed card approve it, `spent` once it has run. A
second spend is refused by name, not by a generic error, and a ticket for one call cannot be
spent on another.

Nothing here is reachable from the tool registry. `issue` is called from the surface the
person's approval arrives on, so a model cannot mint its own permission by quoting a standing
instruction: those pre-authorise a class of writes through `allow_writes`, and a ticket is for
the single call in front of him.

Lifetime: short on purpose. A ticket that outlives the conversation it was issued in is a
standing permission wearing a different name, so it expires 180 seconds after it is asked for,
and an expired ticket is replaced by a fresh pending one rather than quietly revived.
"""
from __future__ import annotations

import hashlib
import json
import time

TTL_SECONDS = 180

# ticket id -> {"call": fingerprint, "chat": str, "name": str, "kind": str,
#               "asked_at": float, "state": "pending"|"issued"|"spent", "by": str}
STORE: dict[str, dict] = {}


def fingerprint(call: dict) -> str:
    """What makes this call this call: the tool's name and its arguments, canonicalised.

    Both shapes a call arrives in are read here, not only the short one. A model's tool call is
    {"function": {"name", "arguments"}}, and reading only the short shape gave every such call
    the same fingerprint - empty name, no arguments - so one ticket approved any tool with any
    arguments on that chat. `execute_call` now hands this function the normalised call, and this
    is the second half of the same fix: a caller that passes the raw shape anyway gets the name
    and arguments it meant, rather than a hash of nothing.
    """
    call = call or {}
    inner = call.get("function") if isinstance(call.get("function"), dict) else None
    if inner:
        name = str(inner.get("name") or "")
        args = inner.get("arguments")
    else:
        name = str(call.get("name") or "")
        args = call.get("arguments")
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except Exception:
            pass
    body = json.dumps(args, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(f"{name}\n{body}".encode("utf-8")).hexdigest()


def _fresh_id() -> str:
    return "tk-" + hashlib.sha256(f"{time.time_ns()}".encode()).hexdigest()[:12]


def _expired(entry: dict) -> bool:
    return (time.monotonic() - float(entry.get("asked_at") or 0)) > TTL_SECONDS


def request(call: dict, chat_id: str, name: str, kind: str) -> str:
    """Register a pending ticket for this exact call and return its id.

    The refusal carries this id, so the same call is re-issued with it rather than rebuilt.
    Asking twice for the same call in the same chat returns the pending ticket already open
    instead of piling up ids a person has to choose between.
    """
    mark = fingerprint(call)
    for tid, entry in STORE.items():
        if (entry["state"] == "pending" and entry["call"] == mark
                and entry["chat"] == (chat_id or "") and not _expired(entry)):
            return tid
    tid = _fresh_id()
    STORE[tid] = {"call": mark, "chat": chat_id or "", "name": name, "kind": kind,
                  "asked_at": time.monotonic(), "state": "pending", "by": ""}
    return tid


def issue(ticket_id: str, by: str = "person") -> dict:
    """Approve one pending ticket. `by` says where the approval came from.

    Only a person's own words or a pressed card may issue. Anything claiming to be the model,
    a standing instruction or a program is refused, because that is exactly the substitution
    this file exists to prevent.
    """
    if by not in ("person", "card"):
        return {"ok": False, "error": "not_a_person",
                "message": "التذكرة بتتصدر من كلامك إنت أو من زرار بتدوسه، مش من الموديل."}
    entry = STORE.get(ticket_id or "")
    if entry is None:
        return {"ok": False, "error": "unknown_ticket",
                "message": "مفيش تذكرة بالرقم ده، فمفيش حاجة اتنفّذت."}
    if entry["state"] == "spent":
        return {"ok": False, "error": "spent_ticket",
                "message": "التذكرة دي استُخدمت قبل كده ومش بتنفع تاني، فمفيش حاجة اتنفّذت."}
    if _expired(entry):
        return {"ok": False, "error": "expired_ticket",
                "message": "التذكرة دي انتهت صلاحيتها، فمفيش حاجة اتنفّذت. لازم توافق من جديد."}
    entry["state"] = "issued"
    entry["by"] = by
    return {"ok": True, "ticket": ticket_id, "name": entry["name"], "kind": entry["kind"]}


def spend(ticket_id: str, call: dict, chat_id: str, kind: str = "") -> str | None:
    """Spend this ticket on this exact call, or say why it cannot be spent.

    None means the call may run. Anything else is the Arabic sentence for the person, and the
    call does not run.
    """
    entry = STORE.get(ticket_id or "")
    name = str((call or {}).get("name") or "")
    if entry is None:
        return "مفيش تذكرة بالرقم ده، فمفيش حاجة اتنفّذت."
    if entry["state"] == "pending":
        return (f"الطلب «{name}» لسه مستني موافقتك، فمفيش حاجة اتنفّذت. "
                f"رقم الطلب: {ticket_id}")
    if entry["state"] == "spent":
        return (f"التذكرة دي استُخدمت قبل كده، فمفيش حاجة اتنفّذت تاني. "
                f"لو عايز تنفّذها من جديد، اطلبها من أول وجديد.")
    if _expired(entry):
        return (f"الموافقة على «{name}» انتهت صلاحيتها، فمفيش حاجة اتنفّذت. "
                f"لازم توافق من جديد.")
    # Name and kind are compared as well as the fingerprint, and on purpose: the fingerprint
    # already covers the name, so this is the second lock on the same door. A spend that passes
    # sets allowed=True in execute_call, which skips the policy check and the class gate with it
    # - so a ticket a person issued for a harmless write would carry a destructive tool straight
    # through, once, in that chat. If someone changes the fingerprint tomorrow, this still holds.
    if entry.get("name") and entry["name"] != name:
        return (f"التذكرة دي اتصدرت لـ«{entry['name']}»، مش لـ«{name}»، فمفيش حاجة اتنفّذت. "
                f"«{name}» محتاج تذكرة لنفسه.")
    if kind and entry.get("kind") and entry["kind"] != kind:
        return (f"التذكرة دي اتصدرت لعملية من نوع «{entry['kind']}»، و«{name}» من نوع "
                f"«{kind}»، فمفيش حاجة اتنفّذت.")
    if entry["call"] != fingerprint(call):
        return (f"التذكرة دي اتصدرت لطلب تاني، فمفيش حاجة اتنفّذت. "
                f"«{name}» محتاج تذكرة لنفسه.")
    if entry["chat"] != (chat_id or ""):
        return "التذكرة دي اتصدرت في محادثة تانية، فمفيش حاجة اتنفّذت هنا."
    entry["state"] = "spent"
    return None


def state(ticket_id: str) -> str:
    entry = STORE.get(ticket_id or "")
    if entry is None:
        return "unknown"
    if entry["state"] in ("pending", "issued") and _expired(entry):
        return "expired"
    return entry["state"]


def clear() -> None:
    """Empty the store. For tests, and for a restart: nothing here outlives the process."""
    STORE.clear()
