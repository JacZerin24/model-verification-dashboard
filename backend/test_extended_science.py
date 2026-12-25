import unittest
from datetime import datetime,timezone
from extended_science import minimum_f,ceiling,precipitation,inventory,create_cases
from durable import normalize
class ExtendedTests(unittest.TestCase):
    def test_minimum_and_ceiling(self):
        self.assertEqual(minimum_f("METAR KABC RMK AO2 11001 21005"),31.1)
        self.assertEqual(ceiling("METAR KABC 10SM SCT008 BKN020 OVC040 RMK AO2"),2000)
        self.assertEqual(ceiling("METAR KABC CLR RMK AO2"),5000)
        self.assertIsNone(ceiling("METAR KABC BKN/// RMK AO2"))
        self.assertIsNone(ceiling("METAR KABC RMK AO2"))
    def test_precip_and_missing(self):
        valid="2026-12-24T11:53:00Z"
        self.assertEqual(precipitation("METAR KABC RMK AO2 10010 20000 60025",valid)[0],.25)
        self.assertEqual(precipitation("METAR KABC RMK AO2 10010 20000",valid)[0],0)
        self.assertIsNone(precipitation("METAR KABC RMK AO2 10010 20000 PNO",valid))
        self.assertIsNone(precipitation("METAR KABC RMK AO2 10010 20000 6////",valid))
        self.assertIsNone(precipitation("SPECI KABC RMK AO2 10010 20000",valid))
    def test_inventory_only_exact_period_and_no_quantile_substitution(self):
        idx="1:0:d=2026122400:APCP:surface:0-6 hour acc fcst:\n2:50:d=2026122400:APCP:surface:3-6 hour acc fcst:\n3:100:d=2026122400:VIS:surface:6 hour fcst:\n4:150:d=2026122400:APCP:surface:0-6 hour acc fcst:prob >0.254"
        self.assertEqual(set(inventory(idx,200,6)),{("qpf6",None),("vis",None),("pop6",None)})
        self.assertEqual(inventory(idx,200,6)[("qpf6",None)][:2],(0,49))
    def test_nbm_minimum_and_ceiling_inventory(self):
        idx="1:0:d=2026122318:TMP:2 m above ground:6-24 hour min fcst:50% level:\n2:100:d=2026122318:TMP:2 m above ground:24 hour fcst:50% level:"
        self.assertEqual(set(inventory(idx,200,24,True)),{("tmin18",50)})
        idx="1:0:d=2026122400:CEIL:cloud ceiling:6 hour fcst:\n2:80:d=2026122400:APCP:surface:0-6 hour acc fcst:\n3:100:d=2026122400:APCP:surface:0-6 hour acc fcst:"
        self.assertEqual(set(inventory(idx,200,6)),{("cig",None)})
    def test_native_pop_inventory_suffix_and_support(self):
        idx="1:0:d=2026122400:APCP:surface:0-6 hour acc fcst:prob >0.254:prob fcst 255/255:\n2:80:d=2026122400:APCP:surface:5-6 hour acc fcst:prob >0.254:prob fcst 255/255:\n3:100:d=2026122400:APCP:surface:0-6 hour acc fcst:prob >2.54:prob fcst 255/255:"
        selected=inventory(idx,200,6)
        self.assertEqual(set(selected),{("pop6",None)})
        self.assertEqual(selected[("pop6",None)][:2],(0,79))
    def test_archive_temporal_support(self):
        row={"station":"KBTR","product":"NBM_CORE","element":"qpf6","value":.2,"init":"2026-12-24T00:00:00Z","valid":"2026-12-24T12:00:00Z","start":"2026-12-24T06:00:00Z","lead":12,"statistic":"accumulation_6h","source":"NOAA","source_reference":"https://example.invalid"}
        r=next(normalize("extended_forecasts",row))
        self.assertEqual(r["unit"],"in");self.assertNotEqual(r["valid_start"],r["valid_end"])
        self.assertEqual(r["product"],"NBM_CORE")
if __name__=="__main__":unittest.main()
