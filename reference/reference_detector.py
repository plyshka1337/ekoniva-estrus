"""Локальная эталонная реализация правила; не заменяет MQTT/детектор Владислава."""
import argparse
import math
from collections import defaultdict, deque
from statistics import mean
from datetime import timedelta
from pathlib import Path
if __package__:
    from .evaluate import read, write, dt, iso, H
else:
    from evaluate import read, write, dt, iso, H

STEP=2*H; HISTORY=timedelta(days=7); MIN_VALID=60
WINDOW_MIN_H=4; WINDOW_MAX_H=12; FALLBACK_MAX_H=16
ALERT_FIELDS=['cow_id','alert_ts','estrus_start_est','window_start','window_end']
STATUS_FIELDS=['cow_id','ts','status','baseline_activity','baseline_rumination','alert']

def recommendation(alert_time, estimated_start=None):
    # Границы вынесены в константы конфигурации в соответствии с §7 ТЗ.
    origin = estimated_start if estimated_start is not None else alert_time
    return origin+WINDOW_MIN_H*H, origin+(WINDOW_MAX_H if estimated_start is not None else FALLBACK_MAX_H)*H

def priority_key(alert, now):
    # Сортировка исполнимых рекомендаций: открытые раньше будущих,
    # внутри группы — ближайшее окончание; истёкшие и пустые в конце.
    if not alert.get('window_start') or not alert.get('window_end'):
        return (3, now, alert['cow_id'])
    lo, hi = dt(alert['window_start']), dt(alert['window_end'])
    state = 2 if now>hi else (0 if lo<=now else 1)
    return state, hi, alert['cow_id']

def detect(rows, exposure):
    by_cow=defaultdict(dict)
    for r in rows:
        c=r['cow_id']; t=dt(r['ts'])
        if t in by_cow[c] and by_cow[c][t] != r:
            raise ValueError('Конфликтующие пакеты: '+c+' '+iso(t))
        by_cow[c][t]=r
    alerts=[]; statuses=[]
    for span in exposure:
        c=span['cow_id']; start=dt(span['start']); end=dt(span['end'])
        if (end-start)%STEP:
            raise ValueError('Экспозиция должна быть кратна шагу')
        packets=by_cow[c]; t=start-HISTORY+STEP
        if any((ts-start)%STEP for ts in packets):
            raise ValueError('Пакет вне двухчасовой сетки')
        hist=deque(); last=None; active=False; recovery=0
        while t<=end:
            while hist and hist[0][0]<t-HISTORY:
                hist.popleft()
            # История содержит только прошлые валидные фоновые измерения.
            a0=mean(x[1] for x in hist) if len(hist)>=MIN_VALID and t>start else None
            r0=mean(x[2] for x in hist) if a0 is not None else None
            valid=False; r=packets.get(t); fired=False
            if r is not None and r['quality_flag'].strip().lower()=='ok':
                try:
                    a=float(r['activity']); rum=float(r['rumination'])
                    valid=math.isfinite(a) and math.isfinite(rum) and a>=0 and 0<=rum<=120
                except (ValueError,TypeError): pass
            if not valid:
                recovery=0
                status='no_data' if last is None or t-last>12*H else 'missing'
                # После длительной паузы старое событие больше не считается непрерывным.
                if last is None or t-last>12*H: active=False
            else:
                last=t
                if a0 is None or a0<=0 or r0 is None or r0<=0:
                    status='insufficient_history'; hist.append((t,a,rum))
                else:
                    candidate=a>=1.3*a0 and rum<=0.9*r0
                    if candidate:
                        status='estrus_signal'; recovery=0
                        if not active and t>start:
                            est=t-STEP
                            lo, hi = recommendation(t, est)
                            alerts.append(dict(cow_id=c,alert_ts=iso(t),estrus_start_est=iso(est),window_start=iso(lo),window_end=iso(hi)))
                            fired=True
                        active=True
                    elif active:
                        status='recovery'; recovery+=1
                        if recovery>=2: active=False; recovery=0
                    else:
                        status='normal'; hist.append((t,a,rum))
            if t>start:
                statuses.append(dict(cow_id=c,ts=iso(t),status=status,baseline_activity=round(a0,4) if a0 is not None else '',baseline_rumination=round(r0,4) if r0 is not None else '',alert=int(fired)))
            t+=STEP
    return alerts,statuses

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--measurements',required=True); p.add_argument('--exposure',required=True); p.add_argument('--out',required=True)
    a=p.parse_args(); out=Path(a.out); out.mkdir(parents=True,exist_ok=True)
    alerts,statuses=detect(read(a.measurements),read(a.exposure))
    write(out/'alerts.csv',ALERT_FIELDS,alerts); write(out/'statuses.csv',STATUS_FIELDS,statuses)
    print('Алертов:',len(alerts))
if __name__=='__main__': main()
