from __future__ import annotations
from typing import Any
from ..exceptions import PolicyDenied

def validate_arguments(schema:dict[str,Any]|None, arguments:dict[str,Any])->None:
    if not isinstance(arguments,dict): raise PolicyDenied("Tool arguments must be an object.")
    if schema is None: return
    props=schema.get("properties",{})
    for name in schema.get("required",[]):
        if name not in arguments: raise PolicyDenied(f"Missing required argument: {name}")
    if schema.get("additionalProperties") is False:
        extras=set(arguments)-set(props)
        if extras: raise PolicyDenied(f"Unknown tool argument: {sorted(extras)[0]}")
    mapping={"string":str,"integer":int,"number":(int,float),"boolean":bool,"array":list,"object":dict}
    for name,value in arguments.items():
        spec=props.get(name,{})
        expected=spec.get("type")
        if expected:
            pytype=mapping.get(expected)
            if pytype is None: raise PolicyDenied("Tool schema uses an unsupported argument type.")
            valid=isinstance(value,pytype)
            if expected in {"integer","number"}: valid=isinstance(value,(int,float)) and not isinstance(value,bool) if expected=="number" else isinstance(value,int) and not isinstance(value,bool)
            if not valid: raise PolicyDenied(f"Invalid type for tool argument: {name}")
        if isinstance(value,(int,float)) and not isinstance(value,bool):
            if "minimum" in spec and value<spec["minimum"]: raise PolicyDenied(f"Tool argument is below minimum: {name}")
            if "maximum" in spec and value>spec["maximum"]: raise PolicyDenied(f"Tool argument is above maximum: {name}")
