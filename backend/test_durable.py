import json
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone
from durable import normalize, preserve, records, forecasts_as_of, catalog, audit, write_json, qc_flags, observation_usable
from verification_store import write_cases, audit_cases

class DurableTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.row = {"station":"KBTR","model":"GFS","init":"2026-10-01T00:00:00Z",
                    "valid":"2026-10-02T00:00:00Z","lead":24,"tmp":72}
    def tearDown(self):
        self.temp.cleanup()
    def test_schema_and_legacy_unknown(self):
        row = list(normalize("forecasts",self.row))[0]
        self.assertEqual(row["unit"],"degF")
        self.assertIsNone(row["issued_at"])
        self.assertIsNone(row["model_version"])
        preserve("forecasts",[self.row],root=self.root)
        self.assertIsNone(list(records("forecasts",root=self.root))[0]["first_seen_at"])
        self.assertEqual(forecasts_as_of("forecasts","2026-10-01T06:00:00Z",root=self.root),[])
    def test_dedup_revision_revert_and_deadline(self):
        preserve("forecasts",[self.row],root=self.root)
        self.assertEqual(preserve("forecasts",[self.row],"2026-10-01T03:00:00Z","live",self.root),1)
        self.assertEqual(preserve("forecasts",[self.row],"2026-10-01T04:00:00Z","live",self.root),0)
        revised = dict(self.row,tmp=75)
        preserve("forecasts",[revised],"2026-10-01T05:00:00Z","live",self.root)
        preserve("forecasts",[self.row],"2026-10-01T07:00:00Z","live",self.root)
        self.assertEqual(len(list(records("forecasts",root=self.root))),4)
        self.assertEqual(forecasts_as_of("forecasts","2026-10-01T06:00:00Z",root=self.root)[0]["value"],75)
        self.assertEqual(forecasts_as_of("forecasts","2026-10-01T08:00:00Z",root=self.root)[0]["value"],72)
        c=catalog(self.root);c["seeded"]=True;write_json(self.root/"catalog.json",c)
        self.assertEqual(audit(self.root)["forecasts"],4)
    def test_old_partition_preserved_and_late_backfill_excluded(self):
        preserve("forecasts",[self.row],"2026-12-01T00:00:00Z","backfill",self.root)
        newer=dict(self.row,init="2026-12-01T00:00:00Z",valid="2026-12-02T00:00:00Z")
        preserve("forecasts",[newer],"2026-12-01T03:00:00Z","live",self.root)
        self.assertEqual(len(list(records("forecasts",root=self.root))),2)
        self.assertEqual(len(list(records("forecasts","2026-10-01","2026-10-31",self.root))),1)
        self.assertEqual(forecasts_as_of("forecasts","2026-10-01T12:00:00Z",root=self.root),[])
    def test_partition_tampering_detected(self):
        preserve("forecasts",[self.row],root=self.root)
        c=catalog(self.root);c["seeded"]=True;write_json(self.root/"catalog.json",c)
        p=self.root/next(iter(c["partitions"]))
        p.write_bytes(p.read_bytes()+b"changed")
        with self.assertRaises(Exception):
            audit(self.root)
    def test_distinct_temporal_support_and_qc(self):
        x={"station":"KBTR","element":"tmp","percentile":50,"value":70,
           "init":"2026-10-01T06:00:00Z","valid":"2026-10-02T06:00:00Z","lead":24,
           "periodStart":"2026-10-01T12:00:00Z","periodEnd":"2026-10-02T06:00:00Z"}
        y=list(normalize("tmax_forecasts",x))[0]
        self.assertEqual(y["element"],"tmax18")
        self.assertEqual(y["statistic"],"maximum_18h")
        self.assertNotEqual(y["valid_start"],y["valid_end"])
        self.assertFalse(observation_usable({"tmp":70,"dpt":75},"dpt"))
        self.assertTrue(observation_usable({"tmp":70,"dpt":71},"dpt"))
        self.assertFalse(observation_usable({"wsp":20,"gst":10},"gst"))
    def test_notice_version_and_configuration_epoch(self):
        from durable import version_metadata
        a=version_metadata("NBS","2026-11-03T11:00:00Z")
        b=version_metadata("NBM_QMD","2026-11-03T12:00:00Z")
        self.assertEqual(a["model_version"],"5.0.15")
        self.assertEqual(b["model_version_status"],"notice_attributed")
        self.assertNotEqual(a["configuration_epoch"],b["configuration_epoch"])
        self.assertIsNone(version_metadata("GFS","2026-12-24T12:00:00Z")["model_version"])
        self.assertEqual(version_metadata("NBS","2026-12-24T12:00:00Z","6.0")["model_version_status"],"reported")

    def test_case_manifest_and_no_silent_truncation(self):
        case={"station":"KBTR","element":"tmp","valid_start":self.row["valid"],"valid_end":self.row["valid"],
              "lead_bin":"24-48","observed":70,"observed_at":self.row["valid"],"observation_source":"ASOS",
              "source_reports":[self.row["valid"]],"forecasts":[{"product":"GFS","init_time":self.row["init"],"lead_hours":24,"value":72,"percentiles":None}]}
        p=self.root/"input.json";p.write_text("[]")
        now=datetime(2026,10,3,tzinfo=timezone.utc)
        m=write_cases("deterministic",[case],now,[p],1,self.root)
        self.assertEqual(m["case_count"],1)
        self.assertEqual(audit_cases("deterministic",self.root),1)
        with self.assertRaises(ValueError):
            write_cases("deterministic",[case],now,[p],2,self.root)

if __name__=="__main__":
    unittest.main()
