"""Documented native-grid product adapters; not MOS or synthetic forecasts."""
from datetime import timedelta
from dataclasses import dataclass

@dataclass(frozen=True)
class Product:
    label: str
    family: str
    leads: tuple
    latency: int
    source: str
    kind: str = "deterministic"
    members: int = 0

SHORT=(6,12,18,24)
LONG=(6,12,18,24,36,48,60,72,84,96,120,144,168,192,216,240)
PRODUCTS={
    "NBM_CORE":Product("NBM Core","NOAA blend",LONG,4,"NOAA NBM"),
    "HRRR":Product("HRRR","Regional",SHORT+(36,48),4,"NOAA HRRR"),
    "RRFS":Product("RRFS","Regional",SHORT+(36,48,60,72,84),5,"NOAA RRFS operational"),
    "REFS_MEAN":Product("REFS mean","Regional ensemble",SHORT+(36,48,60),7,"NOAA REFS operational","mean"),
    "RAP":Product("RAP","Regional",SHORT+(36,48),4,"NOAA RAP"),
    "GFS_RAW":Product("GFS (raw)","Global",LONG,6,"NOAA GFS"),
    "GEFS_MEAN":Product("GEFS mean","Global ensemble",LONG,8,"NOAA GEFS","mean"),
    "IFS":Product("ECMWF IFS","Global",LONG,9,"ECMWF open data"),
    "IFS_ENS50":Product("IFS ENS · 50 perturbed-member mean","Global ensemble",(24,48,72,120),10,"ECMWF open data","members",50),
    "AIFS":Product("ECMWF AIFS Single","AI deterministic",LONG,8,"ECMWF open data"),
    "AIFS_ENS50":Product("AIFS ENS · 50 perturbed-member mean","AI ensemble",(24,48,72,120),10,"ECMWF open data","members",50),
    "AIGFS":Product("NOAA AIGFS","AI deterministic",LONG,7,"NOAA NOMADS AIGFS"),
    "AIGEFS_MEAN":Product("NOAA AIGEFS mean","AI ensemble",LONG,9,"NOAA NOMADS AIGEFS","mean"),
    "HGEFS_MEAN":Product("NOAA HGEFS mean","Hybrid ensemble",LONG,9,"NOAA NOMADS HGEFS","mean"),
}
def eligible_cycles(now, model, count=2):
    # Pilot collects major synoptic cycles; no assumption of exact publication time.
    t=now-timedelta(hours=PRODUCTS[model].latency)
    t=t.replace(minute=0,second=0,microsecond=0)
    if model=="RAP":
        # Extended RAP cycles go to 51h. Standard synoptic cycles stop at 21h.
        t-=timedelta(hours=(t.hour-3)%6)
    else:
        t-=timedelta(hours=t.hour%6)
    return [t-timedelta(hours=6*i) for i in range(count)]

def supported_leads(model,cycle):
    # IFS 06/18Z runs are shorter than the 00/12Z runs.
    return tuple(h for h in PRODUCTS[model].leads if not
                 ((model.startswith("IFS") and cycle.hour in (6,18) and h>144) or
                  (model=="NBM_CORE" and cycle.hour%6!=0 and h>120)))

ECMWF_ROOTS=("https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com",
             "https://d2zvc0wgha4k2l.cloudfront.net",
             "https://data.ecmwf.int/forecasts")

def is_ecmwf_url(url):
    return any(url.startswith(root+"/") for root in ECMWF_ROOTS)

def urls(model,cycle,lead):
    d,h=cycle.strftime("%Y%m%d"),cycle.strftime("%H")
    f=f"{lead:03d}"
    nom="https://nomads.ncep.noaa.gov/pub/data/nccf/com"
    if model=="NBM_CORE":
        return [f"https://noaa-nbm-grib2-pds.s3.amazonaws.com/blend.{d}/{h}/core/blend.t{h}z.core.f{f}.co.grib2",
                f"{nom}/blend/prod/blend.{d}/{h}/core/blend.t{h}z.core.f{f}.co.grib2"]
    if model=="HRRR":
        return [f"https://noaa-hrrr-bdp-pds.s3.amazonaws.com/hrrr.{d}/conus/hrrr.t{h}z.wrfsfcf{lead:02d}.grib2"]
    if model=="RAP":
        return [f"https://noaa-rap-pds.s3.amazonaws.com/rap.{d}/rap.t{h}z.awp130pgrbf{lead:02d}.grib2",f"{nom}/rap/prod/rap.{d}/rap.t{h}z.awp130pgrbf{lead:02d}.grib2"]
    if model in ("RRFS","REFS_MEAN"):
        s3="https://noaa-rrfs-ops-pds.s3.amazonaws.com"
        if model=="RRFS":
            path=f"rrfs.{d}/{h}/rrfs.t{h}z.2dfld.3km.f{f}.conus.grib2"
            return [f"{s3}/{path}",f"{s3}/rrfs/v1.0/{path}",f"{nom}/rrfs/prod/{path}",f"{nom}/rrfs/v1.0/{path}"]
        path=f"refs.{d}/{h}/ensprod/refs.t{h}z.mean.f{lead:02d}.conus.grib2"
        return [f"{s3}/{path}",f"{s3}/refs/v1.0/{path}",f"{nom}/refs/prod/{path}",f"{nom}/refs/v1.0/{path}"]
    if model=="GFS_RAW":
        return [f"https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.{d}/{h}/atmos/gfs.t{h}z.pgrb2.0p25.f{f}"]
    if model=="GEFS_MEAN":
        return [f"https://noaa-gefs-pds.s3.amazonaws.com/gefs.{d}/{h}/atmos/pgrb2ap5/geavg.t{h}z.pgrb2a.0p50.f{f}"]
    if model in ("AIGFS","AIGEFS_MEAN","HGEFS_MEAN"):
        stem={"AIGFS":"aigfs","AIGEFS_MEAN":"aigefs","HGEFS_MEAN":"hgefs"}[model]
        filename=f"{stem}.t{h}z.sfc."+("avg." if model!="AIGFS" else "")+f"f{f}.grib2"
        subdir="model/atmos/grib2" if model=="AIGFS" else "ensstat/products/atmos/grib2"
        return [f"{nom}/{stem}/prod/{stem}.{d}/{h}/{subdir}/{filename}"]
    modelpath="ifs" if model.startswith("IFS") else ("aifs-ens" if model=="AIFS_ENS50" else "aifs-single")
    stream="enfo" if PRODUCTS[model].kind=="members" else "oper"
    types=["ef","pf"] if model=="IFS_ENS50" else ["pf","ef"] if model=="AIFS_ENS50" else ["fc"]
    return [f"{root}/{d}/{h}z/{modelpath}/0p25/{stream}/{d}{h}0000-{lead}h-{stream}-{typ}.grib2" for typ in types for root in ECMWF_ROOTS]
