import unittest
from pathlib import Path
from evaluate import read, evaluate, dt, iso, H
from reference_detector import detect
ROOT=Path(__file__).parent

class Tests(unittest.TestCase):
    def test_demo(self):
        d=ROOT/'demo'; a,s=detect(read(d/'measurements.csv'),read(d/'exposure.csv'))
        self.assertEqual(len(a),1); self.assertEqual(a[0]['cow_id'],'C-001')
        self.assertEqual(a[0]['alert_ts'],'2026-12-01T10:00:00Z')
        self.assertEqual(a[0]['estrus_start_est'],'2026-12-01T08:00:00Z')
        self.assertEqual(a[0]['window_start'],'2026-12-01T12:00:00Z')
        self.assertEqual(a[0]['window_end'],'2026-12-01T20:00:00Z')
        status={x['ts']:x['status'] for x in s if x['cow_id']=='C-003'}
        self.assertEqual(status['2026-12-01T12:00:00Z'],'missing')
        self.assertEqual(status['2026-12-01T14:00:00Z'],'no_data')
        self.assertEqual(status['2026-12-01T16:00:00Z'],'normal')
        m,_=evaluate(read(d/'truth.csv'),a,read(d/'exposure.csv'))
        self.assertEqual((m['TP'],m['FP'],m['FN']),(1,0,1))
        self.assertEqual(m['window_hits'],1); self.assertEqual(m['delay_mean_h'],2)
    def test_missing_history(self):
        d=ROOT/'demo'; rows=[r for r in read(d/'measurements.csv') if r['cow_id']=='C-001' and dt(r['ts'])>=dt('2026-12-01T00:00:00Z')]
        a,s=detect(rows,[read(d/'exposure.csv')[0]])
        self.assertEqual(s[0]['status'],'insufficient_history')
        self.assertFalse(any(x['alert'] for x in s[:9]))
    def test_duplicate_and_expired(self):
        d=ROOT/'demo'; a=read(d/'alerts.csv'); dup=dict(a[0]); dup['alert_ts']='2026-12-01T12:00:00Z'; dup['window_end']='2026-12-01T12:00:00Z'
        a[0]['window_start']='2026-12-01T08:00:00Z'; a[0]['window_end']='2026-12-01T09:00:00Z'
        m,_=evaluate(read(d/'truth.csv'),a+[dup],read(d/'exposure.csv'))
        self.assertEqual((m['TP'],m['FP'],m['FN']),(1,1,1)); self.assertEqual(m['expired_recommendations'],1)
        self.assertEqual(m['window_hits'],0)
    def test_empty(self):
        d=ROOT/'demo'; m,_=evaluate(read(d/'truth.csv'),[],read(d/'exposure.csv'))
        self.assertIsNone(m['precision']); self.assertIsNone(m['window_precision']); self.assertEqual(m['FN'],2)
    def test_end_boundary_and_missing_start(self):
        d=ROOT/'demo'; a=read(d/'alerts.csv'); a[0].update(alert_ts='2026-12-01T18:00:00Z',estrus_start_est='',window_start='2026-12-01T22:00:00Z',window_end='2026-12-02T10:00:00Z')
        m,_=evaluate(read(d/'truth.csv'),a,read(d/'exposure.csv'))
        self.assertEqual(m['TP'],0); self.assertEqual(m['FP'],1)
        loose=m['within_event_diagnostics']; self.assertEqual(loose['TP'],1); self.assertEqual(loose['start_estimate_missing'],1); self.assertEqual(loose['delay_mean_h'],10)
        self.assertEqual(m['window_hits'],0)
    def test_stress(self):
        d=ROOT/'stress'; a,s=detect(read(d/'measurements.csv'),read(d/'exposure.csv'))
        m,_=evaluate(read(d/'truth.csv'),a,read(d/'exposure.csv'))
        self.assertEqual((m['TP'],m['FP'],m['FN']),(2,2,3))
        loose=m['within_event_diagnostics']; self.assertEqual((loose['TP'],loose['FP'],loose['FN']),(3,1,2))
    def test_tolerance_boundary(self):
        d=ROOT/'demo'; a=read(d/'alerts.csv'); a[0].update(alert_ts='2026-12-01T14:00:00Z',estrus_start_est='2026-12-01T12:00:00Z')
        m,_=evaluate(read(d/'truth.csv'),a,read(d/'exposure.csv')); self.assertEqual(m['TP'],1)
        a[0]['estrus_start_est']='2026-12-01T12:01:00Z'
        m,_=evaluate(read(d/'truth.csv'),a,read(d/'exposure.csv')); self.assertEqual(m['TP'],0)
        self.assertEqual(m['within_event_diagnostics']['TP'],1)
if __name__=='__main__': unittest.main()
