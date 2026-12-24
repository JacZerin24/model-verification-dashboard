import unittest
from datetime import date,timedelta
from science_metrics import deterministic,block_ci,quantile_metrics,crps,ensemble_metrics,probability_metrics,categorical

class ScienceTests(unittest.TestCase):
    def test_deterministic_same_cases(self):
        rows=[dict(station="A",valid="2026-12-01T00:00:00Z",forecast=4,observed=2,baseline=5),dict(station="B",valid="2026-12-01T00:00:00Z",forecast=1,observed=2,baseline=4)]
        m=deterministic(rows)
        self.assertEqual(m["mae"],1.5);self.assertEqual(m["bias"],.5)
        self.assertEqual(m["maeDifference"],-1)
        self.assertIsNone(m["deltaCI"]["low"])
    def test_blocks_not_independent_station_samples(self):
        rows=[dict(station=s,valid=str(date(2026,11,1)+timedelta(days=i)),forecast=2,observed=1,baseline=4) for i in range(30) for s in ("A","B")]
        ci=block_ci(rows,lambda r:abs(r["forecast"]-r["observed"]),"x")
        self.assertEqual((ci["low"],ci["high"]),(1,1));self.assertGreaterEqual(ci["blocks"],8)
    def test_quantiles_ties_and_interval(self):
        q={"10":0,"25":1,"50":2,"75":3,"90":4}
        m=quantile_metrics([dict(station="A",valid="2026-12-01",quantiles=q,observed=2)])
        self.assertEqual(m["coverage50"],1);self.assertEqual(m["quantiles"][2]["below"],0);self.assertEqual(m["quantiles"][2]["atOrBelow"],1)
    def test_crps_and_rank_ties(self):
        self.assertEqual(crps([0,2],1),.5)
        m=ensemble_metrics([dict(station="A",valid="2026-12-01",members=[2]*50,observed=2)])
        self.assertEqual(m["crps"],0);self.assertAlmostEqual(sum(m["rankHistogram"]),1)
        self.assertEqual(m["rmsSpread"],0)
    def test_reliability_and_no_skill_zero_reference(self):
        m=probability_metrics([dict(probability=0,event=0),dict(probability=1,event=1)])
        self.assertEqual(m["brier"],0);self.assertEqual(m["descriptiveBSS"],1)
        self.assertIsNone(probability_metrics([dict(probability=1,event=1)])["descriptiveBSS"])
    def test_categorical_boundary(self):
        rows=[dict(forecast=3,observed=2),dict(forecast=1,observed=3)]
        m=categorical(rows,3,"lt")
        self.assertEqual(m["misses"],1);self.assertEqual(m["falseAlarms"],1);self.assertEqual(m["csi"],0)

if __name__=="__main__":unittest.main()
