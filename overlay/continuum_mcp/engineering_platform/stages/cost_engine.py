"""Evidence-bound 5D cost extension: explicit rates, units, currency and validity windows."""
from dataclasses import dataclass
from datetime import date
from math import isfinite
from ..core.contracts import canonical_digest

@dataclass(frozen=True)
class UnitRate:
    id:str
    quantity_name:str
    unit:str
    currency:str
    rate:float
    valid_from:date
    valid_to:date|None=None
    source_ref:str=''
    def __post_init__(self):
        if not all((self.id,self.quantity_name,self.unit,self.currency,self.source_ref)): raise ValueError('rate requires IDs, dimensions, currency and source evidence')
        if not isfinite(self.rate) or self.rate<0: raise ValueError('rate must be finite and non-negative')
        if self.valid_to and self.valid_to<self.valid_from: raise ValueError('rate validity window is inverted')

def price_quantity_records(records,rates,*,as_of,currency=None):
    rates=list(rates); index={}
    for r in rates:
        key=(r.quantity_name,r.unit,r.currency)
        if key in index: raise ValueError(f'ambiguous duplicate unit rate for {key}')
        index[key]=r
    priced=[]; findings=[]
    for q in records:
        candidates=[r for r in rates if r.quantity_name==q.quantity_name and r.unit==q.unit and (currency is None or r.currency==currency)]
        valid=[r for r in candidates if r.valid_from<=as_of and (r.valid_to is None or as_of<=r.valid_to)]
        if len(valid)!=1:
            findings.append({'element_id':q.element_id,'rule_id':q.rule_id,'code':'NO_UNIQUE_VALID_RATE','candidate_rate_ids':[r.id for r in candidates]}); continue
        rate=valid[0]; amount=q.value*rate.rate
        payload={'element_id':q.element_id,'quantity_digest':q.derivation_digest,'rate_id':rate.id,'rate_source':rate.source_ref,'as_of':as_of.isoformat(),'amount':amount,'currency':rate.currency}
        priced.append({**payload,'quantity':q.quantity_name,'value':q.value,'unit':q.unit,'unit_rate':rate.rate,'derivation_digest':canonical_digest(payload)})
    totals={}
    for item in priced: totals[item['currency']]=totals.get(item['currency'],0.0)+item['amount']
    return {'items':tuple(priced),'totals_by_currency':dict(sorted(totals.items())),'findings':tuple(findings),'as_of':as_of.isoformat()}
