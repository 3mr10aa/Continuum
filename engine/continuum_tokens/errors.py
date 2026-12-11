"""Error taxonomy for continuum_tokens.

Every public call either returns a result or raises a :class:`TokensError`
subclass.  An error carries a stable machine ``code``, a human ``message`` and
optional structured ``details``.  Error text and details never contain a
secret value: upstream bodies are redacted before they are quoted.
"""

from __future__ import annotations


class TokensError(Exception):
    """Base class for every error the module raises."""

    code = "tokens_error"

    def __init__(self, message, *, code=None, details=None):
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        self.details = dict(details or {})

    def to_dict(self):
        out = {"code": self.code, "message": self.message}
        if self.details:
            out["details"] = dict(self.details)
        return out

    def __str__(self):  # pragma: no cover - trivial
        return self.message


# -- caller mistakes -------------------------------------------------------
class ValidationError(TokensError):
    code = "validation_error"


class NotFoundError(TokensError):
    code = "not_found"


class ConflictError(TokensError):
    code = "conflict"


# -- storage ---------------------------------------------------------------
class BackendUnavailable(TokensError):
    code = "backend_unavailable"


class StorageError(TokensError):
    code = "storage_error"


class StoreBusy(StorageError):
    """The store file is held open by another process.

    Nothing was written, and the file the other process holds is untouched.
    The caller closes whatever holds it and tries again; this error is not a
    retry signal for the store itself.
    """

    code = "store_busy"


# -- provider --------------------------------------------------------------
class ProviderAuthError(TokensError):
    code = "provider_auth"


class ProviderRateLimitError(TokensError):
    code = "provider_rate_limit"


class ProviderResponseError(TokensError):
    code = "provider_bad_response"


class ProviderHttpError(TokensError):
    code = "provider_http_error"


class ProviderTimeout(TokensError):
    code = "provider_timeout"


class ProviderStreamError(TokensError):
    code = "provider_stream_error"
