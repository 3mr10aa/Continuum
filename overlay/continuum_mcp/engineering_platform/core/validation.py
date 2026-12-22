"""Acceptance rules distinguish structural validity from scoped geometry checks."""
from dataclasses import dataclass
from .contracts import Acceptance, Finding, EngineResult

@dataclass(frozen=True)
class ValidationPolicy:
    required_checks: tuple[str,...] = ()
    require_no_warnings: bool = False


def determine_acceptance(findings: list[Finding], performed_checks: tuple[str,...],
                         policy: ValidationPolicy) -> Acceptance:
    if any(f.severity.lower()=="error" for f in findings): return Acceptance.REJECTED
    if policy.require_no_warnings and any(f.severity.lower() in {"warning","review"} for f in findings):
        return Acceptance.REVIEW_REQUIRED
    missing=set(policy.required_checks)-set(performed_checks)
    if missing: return Acceptance.REVIEW_REQUIRED
    if any(f.severity.lower() in {"warning","review"} for f in findings): return Acceptance.REVIEW_REQUIRED
    if policy.required_checks: return Acceptance.GEOMETRY_CHECKS_PASSED
    return Acceptance.STRUCTURE_VALID


def validate_result(result: EngineResult, policy: ValidationPolicy) -> Acceptance:
    return determine_acceptance(result.findings,result.performed_checks,policy)
