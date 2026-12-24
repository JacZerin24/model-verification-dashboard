"""Bounded read-only export of real station guidance and ASOS observations.

No network requests, interpolation, bias adjustment or retrospective availability claims.
The durable archive remains authoritative; this is a small operational read model.
"""
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
import math
from pipeline import ROOT, STATIONS, MODELS, read_archive, write_json, iso, dt, utcnow
from grid_sources import PRODUCTS
from durable import qc_flags, sha_file, ARCHIVE

OUT=ROOT/"public"/"data"/"explorer"
ELEMENTS=("tmp","dpt","wsp","gst","gstmax")
CYCLE_DAYS=7
OBS_HOURS=72
HORIZON_HOURS=240

def finite(x):
    return isinstance(x,(float,int)) and not isinstance(x,bool) and math.isfinite(x)

def values(row,observation=False):
    out={}
    for e in ELEMENTS:
        v=row.get(e)
        if not finite(v) or qc_flags(row,e,v): continue
        if e=="gstmax":
            if observation: continue
            try:
                if not dt(row["gustPeriodStart"])<dt(row["gustPeriodEnd"])==dt(row["valid"]): continue
            except (KeyError,ValueError,TypeError): continue
        out[e]=round(v,3)
    return out

def build(grid,mos,obs,now):
    products={p:{"id":p,"label":c.label,"family":c.family,"kind":c.kind,"source":c.source} for p,c in PRODUCTS.items()}
    products.update({p:{"id":p,"label":c["label"],"family":c["family"],"kind":"statistical","source":"IEM station MOS"} for p,c in MODELS.items()})
    forecasts=defaultdict(dict)
    observations=defaultdict(dict)
    for rows,allowed in ((grid,set(PRODUCTS)),(mos,set(MODELS))):
        for row in rows:
            station,model=row.get("station"),row.get("model")
            if station not in STATIONS or model not in allowed: continue
            try:
                init,valid=dt(row["init"]),dt(row["valid"])
                lead=(valid-init).total_seconds()/3600
                if not now-timedelta(days=CYCLE_DAYS)<=init<=now or not 0<=lead<=300 or not now-timedelta(hours=OBS_HOURS)<=valid<=now+timedelta(hours=HORIZON_HOURS): continue
                if abs(float(row["lead"])-lead)>0.01: continue
                received=dt(row["received_at"]) if row.get("received_at") else None
                if received and not init<=received<=now: continue
            except (KeyError,ValueError,TypeError): continue
            v=values(row)
            if not v: continue
            item={"product":model,"init":iso(init),"valid":iso(valid),"lead":round(lead,3),"values":v,
                  "receivedAt":iso(received) if received else None,
                  "sourceRef":row.get("source_reference")}
            if "gstmax" in v:
                item["gustPeriodStart"]=iso(dt(row["gustPeriodStart"]))
                item["gustPeriodEnd"]=iso(dt(row["gustPeriodEnd"]))
            if finite(row.get("gridDistanceKm")): item["gridDistanceKm"]=row["gridDistanceKm"]
            if row.get("ensemble_members"):
                item["memberCount"]=row["ensemble_members"]
                item["spread"]={e:x for e,x in row.get("ensemble_spread_fields",{}).items() if e in v and finite(x) and x>=0}
            key=(model,item["init"],item["valid"])
            prev=forecasts[station].get(key)
            # Never silently splice fields or replace a complete record with an incomplete one.
            if not prev or set(prev["values"])<=set(v):
                forecasts[station][key]=item
    for row in obs:
        station=row.get("station")
        if station not in STATIONS: continue
        try: valid=dt(row["valid"])
        except (KeyError,TypeError,ValueError): continue
        if not now-timedelta(hours=OBS_HOURS)<=valid<=now: continue
        v=values(row,True)
        if v: observations[station][iso(valid)]={"valid":iso(valid),"values":v}
    result={}
    for station,meta in STATIONS.items():
        fs=sorted(forecasts[station].values(),key=lambda r:(r["product"],r["init"],r["valid"]))
        os=sorted(observations[station].values(),key=lambda r:r["valid"])
        latest={}
        for f in fs: latest[f["product"]]=max(latest.get(f["product"],""),f["init"])
        result[station]={"schemaVersion":1,"station":station,"generatedAt":iso(now),"forecasts":fs,"observations":os,
                         "latestCycles":latest}
    index={"schemaVersion":1,"generatedAt":iso(now),"cycleDays":CYCLE_DAYS,"observationHours":OBS_HOURS,
           "horizonHours":HORIZON_HOURS,"products":list(products.values()),
           "stations":[{"id":s,"name":m["name"],"lat":m["lat"],"lon":m["lon"],
                        "forecastCount":len(result[s]["forecasts"]),"observationCount":len(result[s]["observations"]),
                        "lastObservation":result[s]["observations"][-1]["valid"] if result[s]["observations"] else None} for s,m in STATIONS.items()]}
    return index,result

def publish():
    now=utcnow()
    index,stations=build(read_archive("grid_forecasts.json"),read_archive("forecasts.json"),read_archive("observations.json"),now)
    index["inputs"]={name:sha_file(ARCHIVE/name) for name in ("grid_forecasts.json","forecasts.json","observations.json") if (ARCHIVE/name).exists()}
    for s,data in stations.items():
        write_json(OUT/(s+".json"),data)
    write_json(OUT/"index.json",index)
    print(f"Forecast explorer: {sum(x['forecastCount'] for x in index['stations'])} forecast rows, {sum(x['observationCount'] for x in index['stations'])} observation rows, {len(stations)} stations")

if __name__=="__main__": publish()
