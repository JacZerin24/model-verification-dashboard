import unittest
from datetime import datetime,timezone
from forecast_explorer import build

class ForecastExplorerTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,24,18,tzinfo=timezone.utc)
        self.row={"station":"KBTR","model":"HRRR","init":"2026-12-24T12:00:00Z","valid":"2026-12-25T00:00:00Z","lead":12,"tmp":68,"dpt":60,"received_at":"2026-12-24T14:00:00Z","source_reference":"https://example.invalid/native"}
    def test_original_vintage_and_no_invention(self):
        older=dict(self.row,init="2026-12-24T06:00:00Z",lead=18,tmp=66)
        missing=dict(self.row,tmp=99,dpt=None)
        future=dict(self.row,init="2026-12-25T00:00:00Z",lead=0)
        obs=[{"station":"KBTR","valid":"2026-12-24T17:50:00Z","tmp":65,"dpt":80},{"station":"KBTR","valid":"2026-12-24T19:00:00Z","tmp":70}]
        idx,stations=build([older,self.row,missing,future],[],obs,self.now)
        s=stations["KBTR"]
        self.assertEqual(len(idx["stations"]),7)
        self.assertEqual(len(s["forecasts"]),2)
        self.assertEqual(s["forecasts"][-1]["values"],{"tmp":68,"dpt":60})
        self.assertEqual(s["observations"][0]["values"],{"tmp":65})
        self.assertEqual(len(s["observations"]),1)
        self.assertEqual(s["latestCycles"]["HRRR"],self.row["init"])
    def test_mos_distinct_unknown_receipt_and_gust_period(self):
        mos=dict(self.row,model="GFS");mos.pop("received_at")
        period=dict(self.row,model="IFS",gstmax=31,gustPeriodStart="2026-12-24T18:00:00Z",gustPeriodEnd=self.row["valid"])
        idx,stations=build([period],[mos],[],self.now)
        rows=stations["KBTR"]["forecasts"]
        self.assertEqual({r["product"] for r in rows},{"GFS","IFS"})
        self.assertIsNone(rows[0]["receivedAt"])
        self.assertEqual(rows[1]["gustPeriodStart"],period["gustPeriodStart"])
        self.assertNotIn("gst",rows[1]["values"])
        self.assertEqual(stations["KGPT"]["forecasts"],[])
    def test_invalid_lead_and_future_receipt(self):
        _,s=build([dict(self.row,lead=6),dict(self.row,received_at="2026-12-25T01:00:00Z")],[],[],self.now)
        self.assertEqual(s["KBTR"]["forecasts"],[])

if __name__=="__main__": unittest.main()
