"""One list of the tools that change state, and the one gate each of them goes through.

The contract's promise is that nothing executes without a person approving it. A promise is
only true where it is enforced, so the list is held once, here, and the server asks it in the
two places that matter: the top of every changing tool, and the registry the plan dispatcher
builds. A changing tool shipped without a line in this file is what test_approve_only.py
fails on.
"""
from __future__ import annotations

from .policy import PolicyEngine
from .registry import ToolSpec

# The scope a person grants, in their own words, before anything here may run. It is the same
# scope the approve endpoint has always required, so there is one answer to "has this been
# approved", not two.
APPROVAL_SCOPE = "automation.execute"

MUTATING_TOOLS = {
    "workspace_write": "write",
    "knowledge_ingest": "index_write",
    "web_ingest": "index_write",
    "provider_key_save": "write",
    "permission_grant": "write",
    "models_refresh": "write",
    "run_approve": "write",
    # Changes one setting and writes it to the settings file the configuration reads at the next
    # start. A write that outlives the process is a write, and it goes through the same gate.
    "settings.set": "write",
    # Draws a rectangle in the application's own session model - a file it writes under data/,
    # never the person's drawing. Derived from its call path (path.write_text) and named here so
    # the plan dispatcher builds it a spec instead of running it free.
    "draw.rectangle": "write",
    "agent_run": "write",
    "agent_execute_plan": "write",
    # Spend-capable tools, found by deriving the set from the call path rather than by
    # reading a list: each of these reaches a provider and costs money.
    "model_call": "spend",
    "panel_run": "spend",
    "panel_discuss": "spend",
    "arena_run": "spend",
    "chain_run": "spend",
}

# Offered to nobody. The approval record and the keystore are the window's job: a client that
# can write the list the gate reads makes every gate below it optional, and a client that can
# plant a key has the key.
NOT_OFFERED_TO_CLIENTS = frozenset({"permission_grant", "provider_key_save"})


def spec_for(name: str) -> ToolSpec:
    """The policy spec a changing tool is judged by, built from the list above."""
    if name not in MUTATING_TOOLS:
        raise KeyError(f"{name} is not a declared changing tool")
    return ToolSpec(name=name, handler=lambda **_kwargs: None,
                    permission=MUTATING_TOOLS[name], requires_approval=True)


def require_approval(name: str, *, gate, chat_id: str | None = None) -> None:
    """Refuse before the body runs, and leave the refusal in the log where refusals go.

    `gate` is the PermissionGate: it holds the one automation record, so this function never
    decides for itself whether something may run.
    """
    approved = gate.automation_allowed(chat_id)
    try:
        PolicyEngine().authorize(spec_for(name), approved=approved)
    except Exception:
        if getattr(gate, "runlog", None) is not None:
            gate.runlog.append({"event": "approval_required", "tool": name,
                                "scope": APPROVAL_SCOPE, "chat_id": chat_id})
        raise


# ---- one action, once -------------------------------------------------------------

def claim_once(name: str, args: dict, *, ledger) -> dict:
    """Take this exact action, or say what is already known about it.

    Returns {"replay": <result to return>} when the action has already finished,
    {"claim": <the open claim>} when the caller should run it and settle afterwards.
    Raises InFlight when the same call is running right now: that is the case that charges
    twice, so it is a refusal with a named cause, not a second run.
    """
    from ..security.idempotency import InFlight

    state = ledger.claim(name, args)
    if state["state"] == "done":
        return {"replay": {**(state.get("result") or {}),
                           "repeated": True,
                           "original_finished_at": state.get("finished_at")}}
    if state["state"] == "in_flight":
        raise InFlight(
            f"this exact {name} call started at {state['started_at']} and has not finished; "
            "it will not run twice")
    return {"claim": state}


def settle_once(claim: dict, result=None, error: str = "", *, ledger) -> None:
    """Write down how the action ended, so a later caller gets the same answer."""
    ledger.settle(claim["key"], result=result, error=error)
