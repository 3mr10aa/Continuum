"""Stage 7: asset identity, telemetry quality and lifecycle state validation."""
from dataclasses import dataclass
from datetime import datetime, timezone
@dataclass(frozen=True)
class TelemetryPoint:
    asset_id: str; metric: str; value: float; unit: str; timestamp: datetime; quality: str='good'
def validate_telemetry(points, asset_ids, allowed_metrics=None):
    known=set(asset_ids); allowed=set(allowed_metrics or ()); findings=[]; seen=set()
    for p in points:
        if p.asset_id not in known: findings.append((p.asset_id,'UNKNOWN_ASSET')); continue
        if not p.metric or not p.unit: findings.append((p.asset_id,'METRIC_OR_UNIT_MISSING'))
        if allowed and p.metric not in allowed: findings.append((p.asset_id,'METRIC_NOT_REGISTERED'))
        if p.quality not in {'good','uncertain','bad'}: findings.append((p.asset_id,'INVALID_QUALITY_FLAG'))
        if p.timestamp.tzinfo is None: findings.append((p.asset_id,'TIMEZONE_MISSING'))
        key=(p.asset_id,p.metric,p.timestamp.isoformat())
        if key in seen: findings.append((p.asset_id,'DUPLICATE_TELEMETRY_SAMPLE'))
        seen.add(key)
    return tuple(findings)
def lifecycle_transition(current, target, evidence_ids=()):
    allowed={'planned':{'procured'},'procured':{'installed'},'installed':{'commissioned'},'commissioned':{'in_service'},'in_service':{'maintenance','retired'},'maintenance':{'in_service','retired'},'retired':set()}
    if target not in allowed.get(current,set()): raise ValueError(f'illegal asset lifecycle transition: {current} -> {target}')
    if target in {'installed','commissioned','in_service','retired'} and not evidence_ids:
        raise ValueError(f'{target} transition requires evidence')
    return {'from':current,'to':target,'evidence_ids':tuple(evidence_ids)}


def summarize_telemetry_window(points, *, asset_id, metric, start, end, max_gap_seconds=None):
    """Deterministic time-window summary; reports gaps/staleness without imputing samples."""
    from math import isfinite
    selected=sorted((p for p in points if p.asset_id==asset_id and p.metric==metric and start<=p.timestamp<=end),key=lambda p:p.timestamp)
    if not selected: return {'asset_id':asset_id,'metric':metric,'sample_count':0,'status':'NO_DATA','mean':None,'min':None,'max':None,'gaps':()}
    values=[float(p.value) for p in selected]
    if not all(isfinite(v) for v in values): raise ValueError('telemetry window contains non-finite samples')
    gaps=[]
    if max_gap_seconds is not None:
        if max_gap_seconds<=0: raise ValueError('max_gap_seconds must be positive')
        for a,b in zip(selected,selected[1:]):
            delta=(b.timestamp-a.timestamp).total_seconds()
            if delta>max_gap_seconds: gaps.append({'from':a.timestamp.isoformat(),'to':b.timestamp.isoformat(),'gap_seconds':delta})
    return {'asset_id':asset_id,'metric':metric,'sample_count':len(values),'status':'GAPS_DETECTED' if gaps else 'COMPLETE_WITHIN_WINDOW',
            'mean':sum(values)/len(values),'min':min(values),'max':max(values),'first_sample':selected[0].timestamp.isoformat(),
            'last_sample':selected[-1].timestamp.isoformat(),'gaps':tuple(gaps),'imputed_samples':0}
