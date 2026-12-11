"""continuum_tokens - standalone token store, provider layer and tool-proposal
playground for the Continuum application.

Public surface (see CONTRACT.md).  The store's UI surface never returns a key
value; the UI sees a label and a fingerprint.  The storage and credential
adapters do return key material by design - EncryptedFileBackend.read() returns
the decrypted document, KeyringKeySource.get_or_create() the master key - and
neither is for a window to call.  The module never executes a tool, never
runs a command and never writes to a drawing.
"""

from __future__ import annotations

from .errors import (
    BackendUnavailable,
    ConflictError,
    NotFoundError,
    ProviderAuthError,
    ProviderHttpError,
    ProviderRateLimitError,
    ProviderResponseError,
    ProviderStreamError,
    ProviderTimeout,
    StorageError,
    StoreBusy,
    TokensError,
    ValidationError,
)
from .collector import LocalCollector
from .filebackend import EncryptedFileBackend
from .keybackend import KeyringKeySource
from .playground import Playground, Proposal, Refusal, ToolSpec, TurnResult
from .provider import ChatResult, ModelInfo, OpenAICompatProvider, ProviderConfig, ToolCall
from .store import TokenRecord, TokenStore

__version__ = "1.0.0"

__all__ = [
    "BackendUnavailable",
    "ChatResult",
    "ConflictError",
    "EncryptedFileBackend",
    "KeyringKeySource",
    "LocalCollector",
    "ModelInfo",
    "NotFoundError",
    "OpenAICompatProvider",
    "Playground",
    "Proposal",
    "ProviderAuthError",
    "ProviderConfig",
    "ProviderHttpError",
    "ProviderRateLimitError",
    "ProviderResponseError",
    "ProviderStreamError",
    "ProviderTimeout",
    "Refusal",
    "StorageError",
    "StoreBusy",
    "TokenRecord",
    "TokenStore",
    "TokensError",
    "ToolCall",
    "ToolSpec",
    "TurnResult",
    "ValidationError",
    "__version__",
]
