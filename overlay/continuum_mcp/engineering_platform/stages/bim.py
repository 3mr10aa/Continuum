"""Stage 5: dependency-free IDS-like requirement validation and exchange capability gates."""
from dataclasses import dataclass
@dataclass(frozen=True)
class Requirement:
    name: str; property_name: str; required: bool=True; allowed_values: tuple[str,...]=()
@dataclass(frozen=True)
class RequirementFinding:
    element_id: str; requirement: str; code: str; actual: object=None
def validate_requirements(elements, requirements):
    findings=[]
    for e in elements:
        for r in requirements:
            value=e.get('properties',{}).get(r.property_name)
            if r.required and value is None: findings.append(RequirementFinding(str(e.get('id','')),r.name,'REQUIRED_PROPERTY_MISSING'))
            elif value is not None and r.allowed_values and str(value) not in r.allowed_values:
                findings.append(RequirementFinding(str(e.get('id','')),r.name,'VALUE_OUTSIDE_ALLOWED_SET',value))
    return tuple(findings)

def exchange_gate(format_name, operation, capability_registry):
    """Fail closed: a format/operation is available only when explicitly registered."""
    entry=capability_registry.get(format_name,{})
    if operation not in entry.get('operations',()):
        raise NotImplementedError(f'{format_name} {operation} adapter is not implemented and verified')
    return True
