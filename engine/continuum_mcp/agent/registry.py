from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Callable
from ..exceptions import PolicyDenied

@dataclass
class ToolSpec:
    name: str
    handler: Callable[...,Any]
    permission: str="read"
    timeout_seconds: float=15
    requires_approval: bool=False
    description: str=""
    input_schema: dict[str,Any]|None=None

class ToolRegistry:
    def __init__(self): self._tools:dict[str,ToolSpec]={}
    def register(self,spec:ToolSpec):
        if spec.name in self._tools: raise ValueError(f"Duplicate tool: {spec.name}")
        self._tools[spec.name]=spec
    def get(self,name:str)->ToolSpec:
        if name not in self._tools: raise PolicyDenied(f"Tool is not registered: {name}")
        return self._tools[name]
    def names(self)->list[str]: return sorted(self._tools)
