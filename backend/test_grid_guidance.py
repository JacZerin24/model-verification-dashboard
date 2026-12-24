import json
import unittest
from datetime import datetime,timezone
from grid_sources import PRODUCTS,urls,eligible_cycles,supported_leads,is_ecmwf_url
from grid_guidance import noaa_inventory,ecmwf_inventory,pair_cases,scores,prefer_forecast
from durable import normalize

class GridTests(unittest.TestCase):
    def setUp(self):
        self.cycle=datetime(2026,12,24,0,tzinfo=timezone.utc)
        self.now=datetime(2026,12,25,12,tzinfo=timezone.utc)
    def test_source_distinction(self):
        self.assertIn("core",urls("NBM_CORE",self.cycle,24)[0])
        self.assertIn("noaa-rrfs-ops",urls("RRFS",self.cycle,24)[0])
        self.assertIn("refs.",urls("REFS_MEAN",self.cycle,24)[0])
        self.assertIn("aifs-single",urls("AIFS",self.cycle,24)[0])
        self.assertIn("aifs-ens",urls("AIFS_ENS50",self.cycle,24)[0])
        self.assertNotEqual(urls("GFS_RAW",self.cycle,24),urls("GEFS_MEAN",self.cycle,24))
        self.assertEqual(len(PRODUCTS),14)
        self.assertIn('/model/atmos/grib2/',urls('AIGFS',self.cycle,24)[0])
        self.assertIn('/ensstat/products/atmos/grib2/',urls('AIGEFS_MEAN',self.cycle,24)[0])
        self.assertIn('/ensstat/products/atmos/grib2/',urls('HGEFS_MEAN',self.cycle,24)[0])
    def test_ecmwf_replica_identity(self):
        paths=urls("IFS",self.cycle,24)
        self.assertTrue(all(is_ecmwf_url(p) for p in paths))
        self.assertTrue(any("cloudfront.net" in p for p in paths))
        self.assertEqual(len({p.split("/20261224/")[1] for p in paths}),1)
        self.assertFalse(is_ecmwf_url(urls("HRRR",self.cycle,24)[0]))
    def test_incomplete_repeat_preserves_prior_fields(self):
        old={"tmp":70,"dpt":62,"wsp":10,"received_at":"earlier"}
        new={"tmp":71,"received_at":"later"}
        self.assertIs(prefer_forecast(old,new),old)
        self.assertIs(prefer_forecast(new,old),old)
        self.assertIs(prefer_forecast(None,new),new)
        complete=dict(old,tmp=72,received_at="later")
        self.assertIs(prefer_forecast(old,complete),complete)
    def test_cycle_eligibility(self):
        for model in PRODUCTS:
            self.assertLess(eligible_cycles(self.now,model)[0],self.now)
        self.assertTrue(all(c.hour in (3,9,15,21) for c in eligible_cycles(self.now,"RAP",4)))
    def test_noaa_inventory_last_record_and_exclusions(self):
        idx="1:0:d=2026122400:TMP:2 m above ground:24 hour fcst:\n2:80:d=2026122400:TMP:2 m above ground:18-24 hour max fcst:\n3:150:d=2026122400:UGRD:10 m above ground:24 hour fcst:\n4:200:d=2026122400:DPT:2 m above ground:24 hour fcst:"
        selected=noaa_inventory(idx,280,"deterministic",24)
        self.assertEqual(set(selected),{"tmp","u","dpt"})
        self.assertEqual(selected["dpt"][:2],(200,279))
        self.assertNotIn("u",noaa_inventory(idx,280,"mean",24))
        with self.assertRaises(ValueError): noaa_inventory(idx,100,"deterministic",24)
    def test_rap_multifield_offsets(self):
        idx="1:0:d=2026122409:TMP:2 m above ground:24 hour fcst:\n2.1:80:d=2026122409:UGRD:10 m above ground:24 hour fcst:\n2.2:80:d=2026122409:VGRD:10 m above ground:24 hour fcst:\n3:200:d=2026122409:DPT:2 m above ground:24 hour fcst:"
        selected=noaa_inventory(idx,280,"deterministic",24)
        self.assertEqual(selected["u"][:2],(80,199))
        self.assertEqual(selected["v"][:2],(80,199))
        self.assertEqual(selected["v"][2]["submessage"],2)
    def test_non_synoptic_nbm_lead_plan(self):
        c=self.cycle.replace(hour=9)
        self.assertIn(48,supported_leads("NBM_CORE",c))
        self.assertNotIn(240,supported_leads("NBM_CORE",c))
        self.assertIn(240,supported_leads("NBM_CORE",self.cycle))
    def test_nbm_std_dev_not_selected(self):
        idx="1:0:d=2026122400:DPT:2 m above ground:24 hour fcst:\n2:100:d=2026122400:DPT:2 m above ground:24 hour fcst:ens std dev:\n3:200:d=2026122400:TMP:2 m above ground:24 hour fcst:"
        self.assertEqual(noaa_inventory(idx,300,"deterministic",24)["dpt"][:2],(0,99))
    def test_ecmwf_members_require_all(self):
        rows=[{"param":"2t","levtype":"sfc","step":"24","type":"pf","number":i,"_offset":i*100,"_length":100} for i in range(1,51)]
        txt="\n".join(map(json.dumps,rows))
        self.assertEqual(len(ecmwf_inventory(txt,"members",24,50)),50)
        extended=rows+[dict(row,param="2d",_offset=row["_offset"]+10000) for row in rows]
        self.assertEqual(len(ecmwf_inventory("\n".join(map(json.dumps,extended)),"members",24,50)),100)
        with self.assertRaises(ValueError): ecmwf_inventory("\n".join(map(json.dumps,rows[:-1])),"members",24,50)
    def test_pairwise_exact_vintage_and_observation_qc(self):
        base={"station":"KBTR","init":"2026-12-24T00:00:00Z","valid":"2026-12-25T00:00:00Z","lead":24,"tmp":70}
        rows=[dict(base,model="NBM_CORE"),dict(base,model="GFS_RAW",tmp=72),
              dict(base,model="HRRR",init="2026-12-24T06:00:00Z",lead=18,tmp=68)]
        obs=[{"station":"KBTR","valid":base["valid"],"tmp":69}]
        cases=pair_cases(rows,obs,self.now)
        self.assertEqual(len(cases),1)
        self.assertEqual(cases[0]["model"],"GFS_RAW")
        score=next(s for s in scores(cases,self.now) if s["station"]=="ALL" and s["days"]==30)
        self.assertEqual(score["mae"],3)
        self.assertEqual(score["nbmMAE"],1)
    def test_period_gust_is_not_instantaneous(self):
        row={"station":"KBTR","init":"2026-12-24T00:00:00Z","valid":"2026-12-25T00:00:00Z","lead":24,
             "model":"IFS","source":"ECMWF","source_reference":"https://example.invalid/grid","guidance_kind":"deterministic",
             "tmp":70,"gstmax":32,"gustPeriodStart":"2026-12-24T18:00:00Z","gustPeriodEnd":"2026-12-25T00:00:00Z"}
        gust=next(x for x in normalize("grid_forecasts",row) if x["element"]=="gstmax")
        self.assertEqual(gust["statistic"],"period_maximum")
        self.assertNotEqual(gust["valid_start"],gust["valid_end"])
        self.assertEqual(gust["unit"],"kt")
    def test_native_normalization_no_mos_substitution(self):
        row={"station":"KBTR","init":"2026-12-24T00:00:00Z","valid":"2026-12-25T00:00:00Z","lead":24,"tmp":70,
             "model":"GEFS_MEAN","source":"NOAA GEFS","source_reference":"https://example.invalid/grid","guidance_kind":"mean"}
        result=list(normalize("grid_forecasts",row))[0]
        self.assertEqual(result["source"],"NOAA GEFS")
        self.assertEqual(result["statistic"],"ensemble_mean")
        self.assertEqual(result["product"],"GEFS_MEAN")
        self.assertEqual(result["source_reference"],row["source_reference"])

if __name__=="__main__": unittest.main()
