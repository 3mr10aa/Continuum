from __future__ import annotations
import asyncio
from typing import Any
from ..models import AgentToolCall
from .registry import ToolRegistry
from .policy import PolicyEngine
from .validation import validate_arguments

class AgentOrchestrator:
    """Bounded tool executor. Planning/model selection is deliberately outside this class."""
    def __init__(self,registry:ToolRegistry,policy:PolicyEngine|None=None,max_steps:int=12):
        self.registry=registry; self.policy=policy or PolicyEngine(); self.max_steps=max(1,min(max_steps,100))
    async def run_plan(self,calls:list[AgentToolCall|dict[str,Any]],approved_tools:set[str]|None=None,progress=None)->dict[str,Any]:
        if len(calls)>self.max_steps: raise ValueError("Plan exceeds maximum tool-step budget.")
        approved=approved_tools or set(); results=[]; seen=set()
        for index, item in enumerate(calls, start=1):
            if progress is not None:
                await progress(index, len(calls), "Executing bounded plan step")
            call=item if isinstance(item,AgentToolCall) else AgentToolCall.model_validate(item)
            fingerprint=(call.tool_name,repr(sorted(call.arguments.items())))
            if fingerprint in seen: raise ValueError("Repeated identical tool call detected; stopping loop.")
            seen.add(fingerprint)
            spec=self.registry.get(call.tool_name)
            self.policy.authorize(spec,approved=call.tool_name in approved)
            validate_arguments(spec.input_schema,call.arguments)
            if asyncio.iscoroutinefunction(spec.handler): result=await asyncio.wait_for(spec.handler(**call.arguments),timeout=spec.timeout_seconds)
            else: result=await asyncio.wait_for(asyncio.to_thread(spec.handler,**call.arguments),timeout=spec.timeout_seconds)
            results.append({"tool":call.tool_name,"result":result})
        return {"steps_executed":len(results),"results":results}
