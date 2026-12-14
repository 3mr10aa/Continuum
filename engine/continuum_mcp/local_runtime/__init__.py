"""The local model: pinned weights, a pinned llama.cpp build, one loopback server, no key."""
from __future__ import annotations

from .manifest import DEFAULT_MODEL, LLAMA_BUILD, LOCAL_SYSTEM_PROMPT, MODELS, model_spec
from .server import LOCAL_PROVIDER_ID, LOCAL_PROVIDER_NAME, LocalRuntime

__all__ = ["DEFAULT_MODEL", "LLAMA_BUILD", "LOCAL_SYSTEM_PROMPT", "MODELS", "model_spec",
           "LOCAL_PROVIDER_ID", "LOCAL_PROVIDER_NAME", "LocalRuntime"]
