"""Оценка событий детекции охоты. Python 3.9+, только стандартная библиотека."""
import argparse
import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean, median

H = timedelta(hours=1)

def dt(value):
    t = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if t.tzinfo is None:
        raise ValueError(f'Время без часового пояса: {value}')
    return t.astimezone(timezone.utc)

def iso(t):
    return t.isoformat().replace('+00:00', 'Z')

def read(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))

def write(path, fields, rows):
    with open(path, 'w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader(); w.writerows(rows)

def ratio(n, d):
    return n / d if d else None

def _evaluate(truth, alerts, exposure, strict):
    # Один интервал наблюдения на корову, без предыстории.
    spans = {}
    for r in exposure:
        c = r['cow_id']; s = dt(r['start']); e = dt(r['end'])
        if c in spans or not c or s >= e:
            raise ValueError('Некорректная или повторная экспозиция: ' + c)
        spans[c] = (s, e)
    if not spans:
        raise ValueError('Нет экспозиции')
    events = []
    for r in truth:
        c = r['cow_id']; s = dt(r['estrus_start_true']); e = dt(r['estrus_end_true'])
        lo, hi = spans[c]
        if not lo <= s < e <= hi:
            raise ValueError('Неполное/некорректное истинное событие: ' + str(r))
        events.append((c, s, e))
    events.sort()
    for prev, cur in zip(events, events[1:]):
        if prev[0] == cur[0] and prev[2] >= cur[1]:
            raise ValueError('Истинные события пересекаются или имеют общую границу')
    parsed = []
    for r in alerts:
        c = r['cow_id']; t = dt(r['alert_ts']); lo, hi = spans[c]
        if not lo <= t <= hi:
            raise ValueError('Алерт вне экспозиции: ' + str(r))
        est = dt(r['estrus_start_est']) if r.get('estrus_start_est') else None
        if est is not None and est > t:
            raise ValueError('Оценка начала позже алерта')
        ws = dt(r['window_start']) if r.get('window_start') else None
        we = dt(r['window_end']) if r.get('window_end') else None
        if (ws is None) != (we is None) or (ws is not None and ws > we):
            raise ValueError('Некорректные границы окна: ' + str(r))
        parsed.append((c, t, est, ws, we))
    parsed.sort(key=lambda a: (a[0], a[1]))
    used = set(); detail = []; delays = []; errors = []
    hits = ampm_hits = kpi = kpi_den = recs = expired = missing = 0
    for c, t, est, ws, we in parsed:
        candidates = [i for i, (cow, s, e) in enumerate(events) if cow == c and s <= t <= e]
        eligible = [i for i in candidates if not strict or (est is not None and abs(est-events[i][1]) <= 4*H)]
        match = next((i for i in eligible if i not in used), None)
        kind = 'TP' if match is not None else ('FP_duplicate' if eligible else ('FP_start_tolerance' if candidates else 'FP_unmatched'))
        recommend = ws is not None
        recs += recommend
        moment = None
        if recommend:
            if t > we:
                expired += 1
            else:
                left = max(t, ws); moment = left + (we-left)/2
        hit = False; ampm = False; delay = None; err = None; start = None
        if match is not None:
            used.add(match); _, start, _ = events[match]
            delay = (t-start)/H; delays.append(delay)
            if est is not None:
                err = (est-start)/H; errors.append(err); kpi_den += 1; kpi += abs(err) <= 4
            else:
                missing += 1
            hit = moment is not None and start+4*H <= moment <= start+16*H
            ampm = start+4*H <= t+12*H <= start+16*H
            hits += hit; ampm_hits += ampm
        detail.append(dict(cow_id=c, outcome=kind, alert_ts=iso(t), true_start=iso(start) if start else '',
                           delay_h=delay, start_error_h=err, recommendation_ts=iso(moment) if moment else '',
                           window_hit=int(hit), ampm_hit=int(ampm)))
    for i, (c,s,e) in enumerate(events):
        if i not in used:
            detail.append(dict(cow_id=c, outcome='FN', alert_ts='', true_start=iso(s), delay_h=None,
                               start_error_h=None, recommendation_ts='', window_hit='', ampm_hit=''))
    tp=len(used); fp=len(parsed)-tp; fn=len(events)-tp
    days=sum((e-s).total_seconds()/86400 for s,e in spans.values())
    metrics=dict(cows=len(spans), cow_days=days, true_events=len(events), alerts=len(parsed), TP=tp, FP=fp, FN=fn,
                 sensitivity=ratio(tp,tp+fn), precision=ratio(tp,tp+fp), F1=ratio(2*tp,2*tp+fp+fn),
                 false_alerts_per_21_cow_days=ratio(fp,days/21), delay_hours=delays,
                 delay_mean_h=mean(delays) if delays else None, delay_median_h=median(delays) if delays else None,
                 start_estimate_missing=missing, start_estimate_within_4h=kpi,
                 start_estimate_available=kpi_den, start_accuracy_among_estimates=ratio(kpi,kpi_den),
                 start_accuracy_among_all_events=ratio(kpi,len(events)),
                 start_MAE_h=mean(map(abs,errors)) if errors else None,
                 recommendations=recs, expired_recommendations=expired, window_hits=hits,
                 window_precision=ratio(hits,recs), window_coverage=ratio(hits,len(events)),
                 ampm_hits=ampm_hits, ampm_precision=ratio(ampm_hits,len(parsed)),
                 ampm_coverage=ratio(ampm_hits,len(events)))
    return metrics, detail

def evaluate(truth, alerts, exposure):
    # Основной KPI: совпадение коровы, алерт внутри события и ошибка начала ≤ 4 ч.
    # Диагностика по биологическому протоколу: сам факт обнаружения внутри события.
    strict, detail = _evaluate(truth, alerts, exposure, True)
    overlap, overlap_detail = _evaluate(truth, alerts, exposure, False)
    strict['matching'] = 'same cow, alert inside event, estimated onset within ±4h'
    strict['within_event_diagnostics'] = overlap
    strict['false_alerts_without_estrus_per_21_cow_days'] = ratio(
        sum(x['outcome']=='FP_unmatched' for x in overlap_detail), strict['cow_days']/21)
    # Оценка тайминга — отдельно от требования точности начала, на обнаруженных событиях.
    strict['window_timing_diagnostics'] = {k: overlap[k] for k in (
        'recommendations','expired_recommendations','window_hits','window_precision',
        'window_coverage','ampm_hits','ampm_precision','ampm_coverage')}
    return strict, detail

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--truth',required=True); p.add_argument('--alerts',required=True)
    p.add_argument('--exposure',required=True); p.add_argument('--out',required=True)
    a=p.parse_args(); out=Path(a.out); out.mkdir(parents=True,exist_ok=True)
    metrics, detail=evaluate(read(a.truth),read(a.alerts),read(a.exposure))
    result=json.dumps(metrics,ensure_ascii=False,indent=2)
    (out/'metrics.json').write_text(result+'\n',encoding='utf-8')
    write(out/'matches.csv',['cow_id','outcome','alert_ts','true_start','delay_h','start_error_h','recommendation_ts','window_hit','ampm_hit'],detail)
    _, diagnostic = _evaluate(read(a.truth),read(a.alerts),read(a.exposure),False)
    write(out/'matches_within_event.csv',['cow_id','outcome','alert_ts','true_start','delay_h','start_error_h','recommendation_ts','window_hit','ampm_hit'],diagnostic)
    print(result)

if __name__=='__main__': main()
