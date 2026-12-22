from __future__ import annotations
from ..core.contracts import *

class BaseEngine:
    version='0.1.0'
    disciplines=()
    def result(self, findings, elements=(), metrics=None):
        errors=any(f.severity=='error' for f in findings)
        warnings=any(f.severity in ('warning','review') for f in findings)
        status=Acceptance.REJECTED if errors else Acceptance.REVIEW_REQUIRED if warnings else Acceptance.STRUCTURE_VALID
        return EngineResult(self.name,self.version,list(elements),list(findings),metrics or {},status)
