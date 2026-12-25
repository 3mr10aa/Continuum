from __future__ import annotations
from ..exceptions import PolicyDenied, ApprovalRequired
from .registry import ToolSpec

class PolicyEngine:
    def authorize(self, spec:ToolSpec, *, approved:bool=False)->None:
        # `session` is a class the gate knows by name: a tool that changes the application's own
        # session model and no file of the person's. It is listed here rather than mapped to
        # `read`, because calling a write a read is how a class stops meaning anything.
        if spec.permission not in {"read","external_network","write","destructive","index_write","spend","session"}:
            raise PolicyDenied("Unknown permission class.")
        if spec.requires_approval and not approved: raise ApprovalRequired(f"Tool '{spec.name}' requires explicit approval.")
        if spec.permission=="destructive" and not approved: raise ApprovalRequired("Destructive actions require explicit approval.")
