from __future__ import annotations
from ..exceptions import PolicyDenied, ApprovalRequired
from .registry import ToolSpec

class PolicyEngine:
    def authorize(self, spec:ToolSpec, *, approved:bool=False)->None:
        if spec.permission not in {"read","external_network","write","destructive","index_write","spend"}:
            raise PolicyDenied("Unknown permission class.")
        if spec.requires_approval and not approved: raise ApprovalRequired(f"Tool '{spec.name}' requires explicit approval.")
        if spec.permission=="destructive" and not approved: raise ApprovalRequired("Destructive actions require explicit approval.")
