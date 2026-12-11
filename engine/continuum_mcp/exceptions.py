"""Typed, safe-to-display application errors."""
class ContinuumError(Exception):
    """Base application error."""
class ConfigurationError(ContinuumError): pass
class APSAuthError(ContinuumError): pass
class APSTokenExpiredError(APSAuthError): pass
class APSConfigurationError(APSAuthError): pass
class APSUpstreamError(APSAuthError): pass
class StorageError(ContinuumError): pass
class EmbeddingError(ContinuumError): pass
class IngestionError(ContinuumError): pass
class RetrievalError(ContinuumError): pass
class ExternalFetchError(ContinuumError): pass
class PolicyDenied(ContinuumError): pass
class ApprovalRequired(ContinuumError): pass
class ToolExecutionError(ContinuumError): pass
