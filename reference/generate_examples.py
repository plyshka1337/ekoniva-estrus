"""Синтетические контрольные данные, не данные хозяйства. Два независимых набора."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from random import Random
if __package__:
    from .evaluate import write, iso, H
else:
    from evaluate import write, iso, H

ROOT=Path(__file__).parent
START=datetime(2026,12,1,tzinfo=timezone.utc)

def make(name, specs, seed, root=ROOT):
    rng=Random(seed); measurements=[]; truth=[]; exposure=[]
    for c,base_a,base_r,events,outages,spikes,noise in specs:
        start=START; end=start+timedelta(days=21)
        exposure.append(dict(cow_id=c,start=iso(start),end=iso(end)))
        for sh,dur,da,dr in events:
            truth.append(dict(cow_id=c,estrus_start_true=iso(start+sh*H),estrus_end_true=iso(start+(sh+dur)*H),ovulation_true=iso(start+(sh+28)*H)))
        for h in range(-166,505,2):
            if any(lo<=h<=hi for lo,hi in outages): continue
            a=base_a; r=base_r
            for sh,dur,da,dr in events+spikes:
                frac=max(0,min(h,sh+dur)-max(h-2,sh))/2
                a+=base_a*da*frac; r+=base_r*dr*frac
            if noise:
                a+=rng.uniform(-8,8); r+=rng.uniform(-4,4)
            measurements.append(dict(cow_id=c,ts=iso(start+h*H),activity=round(max(0,a),4),rumination=round(min(120,max(0,r)),4),quality_flag='ok'))
    d=root/name; d.mkdir(parents=True, exist_ok=True)
    write(d/'measurements.csv',['cow_id','ts','activity','rumination','quality_flag'],measurements)
    write(d/'truth.csv',['cow_id','estrus_start_true','estrus_end_true','ovulation_true'],truth)
    write(d/'exposure.csv',['cow_id','start','end'],exposure)

SCENARIOS = {
    'demo': (20261201, [
        ('C-001',100,40,[(8,10,.6,-.25)],[],[],False),
        ('C-002',100,40,[(8,10,.08,-.05)],[],[],False),
        ('C-003',100,40,[],[(2,14)],[],False),
        ('C-004',100,40,[],[],[],True),
        ('C-005',100,40,[],[],[(8,4,.6,0)],False),
    ]),
    'stress': (20261202, [
        ('S-001',110,45,[(9,9,.55,-.22)],[],[],True),
        ('S-002',85,36,[(31,11,.35,-.12)],[],[],True),
        ('S-003',120,50,[(65,10,.08,-.05)],[],[],True),
        ('S-004',100,40,[(81,10,.6,-.25)],[(78,96)],[],True),
        ('S-005',95,42,[],[],[(109,6,.6,-.25)],True),
        ('S-006',105,38,[],[],[(121,6,.6,0)],True),
        ('S-007',130,55,[(139,12,.65,-.3)],[(142,144)],[],True),
        ('S-008',75,30,[],[],[],True),
    ]),
}

if __name__=='__main__':
    for name, (seed, specs) in SCENARIOS.items():
        make(name, specs, seed)
