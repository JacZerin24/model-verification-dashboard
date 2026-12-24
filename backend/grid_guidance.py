"""Native GRIB2 station sampling and exact-vintage comparison to NBM Core."""
from __future__ import annotations
import argparse
import json
import math
import re
import statistics
import urllib.request
import urllib.error
import http.client
import threading
import time
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

from grid_sources import PRODUCTS, eligible_cycles, supported_leads, urls, is_ecmwf_url
from pipeline import STATIONS, ARCHIVE, ROOT, utcnow, iso, dt, read_archive, closest_observation, write_json
from durable import preserve, seed_existing, qc_flags, audit
from verification_store import STORE
from durable import write_rows, sha_file, digest, logical_key

FIELDS={"TMP":"tmp","DPT":"dpt","UGRD":"u","VGRD":"v","WIND":"wsp","GUST":"gst"}
EC_FIELDS={"2t":"tmp","2d":"dpt","10u":"u","10v":"v","10si":"wsp","10fg":"gst"}
SHORT_NAMES={"tmp":{"2t","t","tmp"},"dpt":{"2d","dpt","d"},"u":{"10u","u"},"v":{"10v","v"},"wsp":{"10si","si10","ws","wind"},"gst":{"gust","10fg","fg10"}}
MAX_RANGE=32*1024*1024
OUT=ROOT/"public"/"data"/"grid-guidance.json"
GRID_FILE=ARCHIVE/"grid_forecasts.json"

_NOMADS_LOCK=threading.Lock()
_NOMADS_NEXT=0.0

def request(url,start=None,end=None,head=False):
    # NOMADS is a shared operational service. Pace requests across worker threads;
    # respect transient redirects/throttling rather than repeatedly hammering it.
    global _NOMADS_NEXT
    if is_ecmwf_url(url):
        # Bounded retry of transient connection/range errors; 404s immediately
        # try another replica at the caller rather than retrying missing objects.
        for attempt in range(2):
            try:
                return _request(url,start,end,head)
            except urllib.error.HTTPError as exc:
                if exc.code not in (408,429,500,502,503,504) or attempt==1: raise
                retry=exc.headers.get('Retry-After','') if exc.headers else ''
                delay=int(retry) if retry.isdigit() else 3
                if delay>15: raise  # caller tries another replica
                time.sleep(max(3,delay))
            except (OSError,http.client.HTTPException):
                if attempt==1: raise
                time.sleep(3)
    if 'nomads.ncep.noaa.gov' not in url:
        return _request(url,start,end,head)
    with _NOMADS_LOCK:
        for attempt in range(3):
            time.sleep(max(0,_NOMADS_NEXT-time.monotonic()))
            try:
                return _request(url,start,end,head)
            except urllib.error.HTTPError as exc:
                if exc.code not in (302,429,500,502,503,504) or attempt==2:
                    raise
                retry=exc.headers.get('Retry-After','') if exc.headers else ''
                delay=max(60*(2**attempt),int(retry) if retry.isdigit() else 0)
                if delay>180: raise
                _NOMADS_NEXT=time.monotonic()+delay
            finally:
                _NOMADS_NEXT=max(_NOMADS_NEXT,time.monotonic()+1.5)

def _request(url,start=None,end=None,head=False):
    headers={"User-Agent":"model-verification-dashboard/0.3 (+github.com/JacZerin24/model-verification-dashboard)"}
    if start is not None:
        if end<start or end-start+1>MAX_RANGE: raise ValueError("Unsafe byte range")
        headers["Range"]=f"bytes={start}-{end}"
    with urllib.request.urlopen(urllib.request.Request(url,headers=headers,method="HEAD" if head else "GET"),timeout=20) as response:
        if head: return int(response.headers["Content-Length"])
        if start is not None:
            if response.status!=206 or not response.headers.get("Content-Range","").startswith(f"bytes {start}-{end}/"):
                raise ValueError("Server did not honor exact byte range")
            data=response.read(end-start+2)
            if len(data)!=end-start+1: raise ValueError("Truncated or oversized byte range")
            return data
        data=response.read(8*1024*1024+1)
        if len(data)>8*1024*1024: raise ValueError("Inventory exceeds limit")
        return data

def noaa_inventory(text,total,kind,lead):
    # Inventory may end with our desired field, so use Content-Length for last offset.
    entries=[]
    for line in text.splitlines():
        m=re.match(r"^\d+(?:\.(\d+))?:(\d+):(.+)$",line.strip())
        if m: entries.append((int(m[2]),m[3],int(m[1] or 1)))
    if not entries or any(b<a for (a,_,_),(b,_,_) in zip(entries,entries[1:])) or entries[-1][0]>=total:
        raise ValueError("Invalid inventory offsets")
    offsets=sorted({a for a,_,_ in entries})
    ends=dict(zip(offsets,offsets[1:]+[total]))
    if len({(a,n) for a,_,n in entries})!=len(entries):
        raise ValueError("Duplicate inventory submessage")
    selected={}
    for start,desc,submessage in entries:
        end=ends[start]
        parts=desc.split(":")
        if len(parts)<4: continue
        # d=...:TMP:2 m above ground:24 hour fcst[:ens mean]
        field=FIELDS.get(parts[1])
        if field is None: continue
        level=parts[2]
        if field in ("tmp","dpt") and level!="2 m above ground": continue
        if field in ("u","v","wsp") and level!="10 m above ground": continue
        if field=="gst" and level not in ("surface","10 m above ground"): continue
        tail=":".join(parts[3:]).lower()
        if field=="gst" and re.search(r"\bmax\b",tail):
            field="gstmax"
        if re.search(r"\b(?:acc|ave|min|prob|spread|sprd|percentile|std\s+dev|standard\s+deviation|variance)\b|% level|probability",tail) or (field!="gstmax" and re.search(r"\bmax\b",tail)): continue
        if kind=="mean" and field in ("u","v"): continue  # magnitude of mean vector != ensemble-mean speed
        # Products must not silently substitute a member or percentile.
        if re.search(r"\b(?:ens|ensemble)\s*(?:member|spread)|ens=|\b(?:p|c)\d{2}\b",tail): continue
        if field in selected: raise ValueError("Ambiguous native field "+field)
        selected[field]=(start,end-1,{"description":desc,"submessage":submessage})
    return selected

def ecmwf_inventory(text,kind,lead,members=0):
    selected={}
    for line in text.splitlines():
        if not line.strip(): continue
        row=json.loads(line)
        field=EC_FIELDS.get(row.get("param"))
        if not field or row.get("levtype")!="sfc" or int(row.get("step",-1))!=lead: continue
        if kind=="members":
            # 50 perturbed members, not an unverified mixture with control.
            if field not in ("tmp","dpt","u","v") or row.get("type")!="pf": continue
            number=int(row.get("number",-1))
            if not 1<=number<=members: continue
            key=(field,number)
        else:
            if row.get("type") not in ("fc","cf"): continue
            key="gstmax" if field=="gst" else field
        start=int(row["_offset"]); end=start+int(row["_length"])-1
        if key in selected: raise ValueError("Ambiguous ECMWF field")
        selected[key]=(start,end,row)
    if kind=="members":
        complete={field for field in ("tmp","dpt","u","v") if all((field,i) in selected for i in range(1,members+1))}
        if "tmp" not in complete: raise ValueError(f"Expected {members} perturbed temperature members")
        if not {"u","v"}<=complete: complete-= {"u","v"}
        selected={key:value for key,value in selected.items() if key[0] in complete}
    return selected

_GRIB_MULTI_LOCK=threading.Lock()

def extract_submessage(message,number):
    """Extract an indexed GRIB2 submessage without assuming all messages are single-field."""
    if number==1:
        return message
    import eccodes as ec
    with _GRIB_MULTI_LOCK, tempfile.TemporaryFile() as fp:
        fp.write(message);fp.seek(0)
        ec.codes_grib_multi_support_on()
        try:
            for index in range(1,number+1):
                gid=ec.codes_grib_new_from_file(fp)
                if gid is None:
                    raise ValueError("Missing indexed GRIB submessage")
                try:
                    if index==number: return ec.codes_get_message(gid)
                finally:
                    ec.codes_release(gid)
        finally:
            if hasattr(ec,"codes_grib_multi_support_reset_file"):
                ec.codes_grib_multi_support_reset_file(fp)
            ec.codes_grib_multi_support_off()

def decode(message,field,cycle,lead,kind,member=None,submessage=1):
    import eccodes as ec
    if not message.startswith(b"GRIB") or not message.endswith(b"7777"):
        raise ValueError("Invalid GRIB framing")
    message=extract_submessage(message,submessage)
    with _GRIB_MULTI_LOCK:
        gid=ec.codes_new_from_message(message)
    try:
        def g(k): return ec.codes_get(gid,k)
        # WMO discipline/category/number identifies gust independent of short-name aliases.
        if field in ("gst","gstmax"):
            if tuple(int(g(k)) for k in ("discipline","parameterCategory","parameterNumber"))!=(0,2,22):
                raise ValueError("Wrong WMO gust parameter")
            if str(g("typeOfLevel")) not in ("surface","heightAboveGround") or (str(g("typeOfLevel"))=="heightAboveGround" and int(g("level"))!=10):
                raise ValueError("Wrong gust level")
        elif str(g("shortName")).lower() not in SHORT_NAMES[field]:
            raise ValueError("Wrong GRIB parameter: "+str(g("shortName")))
        if int(g("dataDate"))!=int(cycle.strftime("%Y%m%d")) or int(g("dataTime"))!=cycle.hour*100:
            raise ValueError("Wrong GRIB initialization")
        if int(g("validityDate"))!=int((cycle+timedelta(hours=lead)).strftime("%Y%m%d")) or int(g("validityTime"))!=(cycle+timedelta(hours=lead)).hour*100:
            raise ValueError("Wrong GRIB valid time")
        step_type=str(g("stepType"))
        if field=="gstmax":
            if step_type!="max" or int(g("endStep"))!=lead or not 0<=int(g("startStep"))<lead or int(g("stepUnits"))!=1:
                raise ValueError("Invalid maximum gust interval")
        elif step_type!="instant": raise ValueError("Not instantaneous field")
        if field in ("tmp","dpt","u","v","wsp") and (str(g("typeOfLevel"))!="heightAboveGround" or int(g("level"))!=(2 if field in ("tmp","dpt") else 10)):
            raise ValueError("Wrong vertical level")
        if kind=="members" and int(g("perturbationNumber"))!=member: raise ValueError("Wrong ensemble member")
        if kind=="mean":
            if not ec.codes_is_defined(gid,"derivedForecast") or int(g("derivedForecast")) not in (0,1):
                raise ValueError("Not an ensemble mean")
        units=str(g("units"))
        if field in ("tmp","dpt") and units not in ("K","kelvin"): raise ValueError("Wrong temperature unit "+units)
        if field not in ("tmp","dpt") and units not in ("m s**-1","m s-1","m/s"): raise ValueError("Wrong wind unit "+units)
        metadata={k:str(g(k)) for k in ("centre","generatingProcessIdentifier","gridType","numberOfPoints","productDefinitionTemplateNumber") if ec.codes_is_defined(gid,k)}
        if field=="gstmax":
            metadata.update(periodStart=iso(cycle+timedelta(hours=int(g("startStep")))),periodEnd=iso(cycle+timedelta(hours=lead)))
        values={}
        for station,loc in STATIONS.items():
            point=ec.codes_grib_find_nearest(gid,loc["lat"],loc["lon"])[0]
            if not isinstance(point,dict):
                raise ValueError("Unsupported nearest-point response")
            distance=float(point["distance"]);value=float(point["value"])
            if not math.isfinite(value) or distance>80 or abs(value)>1e6: raise ValueError("Missing or distant gridpoint")
            values[station]=(value,round(distance,2))
        return values,metadata
    finally:
        ec.codes_release(gid)

def sample_file(model,cycle,lead,url):
    cfg=PRODUCTS[model];ecmwf=is_ecmwf_url(url)
    if ecmwf:
        inv=ecmwf_inventory(request(url.removesuffix(".grib2")+".index").decode(),cfg.kind,lead,cfg.members)
    else:
        raw=request(url+".idx").decode()
        inv=noaa_inventory(raw,request(url,head=True),cfg.kind,lead)
    if cfg.kind!="members" and "tmp" not in inv: raise ValueError("No 2m instantaneous temperature field")
    fields={};details={};errors=[]
    for key,(start,end,desc) in inv.items():
        field=key[0] if isinstance(key,tuple) else key
        try:
            v,meta=decode(request(url,start,end),field,cycle,lead,cfg.kind,key[1] if isinstance(key,tuple) else None,desc.get("submessage",1))
            fields[key]=v;details[str(key)]={"offset":start,"length":end-start+1,"grib":meta,"inventory":desc}
        except Exception as exc:
            if field=="tmp": raise
            errors.append(f"{field}: {type(exc).__name__}: {str(exc)[:150]}")
    rows=[]
    for station in STATIONS:
        row={"model":model,"station":station,"init":iso(cycle),"valid":iso(cycle+timedelta(hours=lead)),"lead":lead,
             "source":cfg.source,"source_reference":url,"guidance_kind":cfg.kind}
        if cfg.kind=="members":
            member_fields={}
            for e in ("tmp","dpt"):
                if all((e,i) in fields for i in range(1,cfg.members+1)):
                    member_fields[e]=[(fields[(e,i)][station][0]-273.15)*1.8+32 for i in range(1,cfg.members+1)]
            if all((e,i) in fields for e in ("u","v") for i in range(1,cfg.members+1)):
                member_fields["wsp"]=[math.hypot(fields[("u",i)][station][0],fields[("v",i)][station][0])*1.94384449 for i in range(1,cfg.members+1)]
            row["ensemble_members"]=cfg.members
            row["ensemble_member_fields"]={}
            row["ensemble_spread_fields"]={}
            for e,values in member_fields.items():
                row[e]=round(statistics.mean(values),3)
                row["ensemble_member_fields"][e]=[round(v,3) for v in values]
                row["ensemble_spread_fields"][e]=round(statistics.pstdev(values),3)
            row["ensemble_member_values"]=row["ensemble_member_fields"]["tmp"]
            row["ensemble_spread"]=row["ensemble_spread_fields"]["tmp"]
        else:
            for field in ("tmp","dpt","wsp","gst"):
                if field in fields:
                    raw=fields[field][station][0]
                    row[field]=round((raw-273.15)*1.8+32 if field in ("tmp","dpt") else raw*1.94384449,3)
            if "gstmax" in fields:
                row["gstmax"]=round(fields["gstmax"][station][0]*1.94384449,3)
                row["gustPeriodStart"]=details["gstmax"]["grib"]["periodStart"]
                row["gustPeriodEnd"]=details["gstmax"]["grib"]["periodEnd"]
            if "wsp" not in row and "u" in fields and "v" in fields and cfg.kind=="deterministic":
                row["wsp"]=round(math.hypot(fields["u"][station][0],fields["v"][station][0])*1.94384449,3)
        if qc_flags(row,"tmp",row["tmp"]): raise ValueError("Temperature failed physical range check")
        for e in ("dpt","wsp","gst","gstmax"):
            if e in row and qc_flags(row,e,row[e]):
                del row[e]
                row.get("ensemble_member_fields",{}).pop(e,None)
                row.get("ensemble_spread_fields",{}).pop(e,None)
        row["gridDistanceKm"]=max(v[station][1] for v in fields.values())
        # Compact provenance: message offsets and exact product identity; per-message metadata retained.
        row["fieldMetadata"]=details
        rows.append(row)
    return rows,errors

def collect_one(model,now,leads,existing,cycles):
    warnings=[];out=[]
    planned=eligible_cycles(now,model,cycles)
    if model=="NBM_CORE":
        # Match baseline vintages to every source, including RAP extended cycles.
        planned=sorted(set(planned+[c for m in PRODUCTS for c in eligible_cycles(now,m,cycles)]),reverse=True)
    for cycle in planned:
        for lead in leads:
            if lead not in supported_leads(model,cycle): continue
            key=(model,iso(cycle),lead)
            if key in existing: continue
            last=None
            for url in urls(model,cycle,lead):
                try:
                    rows,errs=sample_file(model,cycle,lead,url)
                    received=iso(utcnow())
                    for row in rows: row["received_at"]=received
                    out.extend(rows)
                    warnings.extend(f"{model} {iso(cycle)} f{lead}: {e}" for e in errs)
                    print(f"GRID {model} {iso(cycle)} f{lead}: {len(rows)} stations; {url}",flush=True)
                    break
                except Exception as exc:
                    last=f"{type(exc).__name__}: {str(exc)[:180]}"
            else:
                warnings.append(f"{model} {iso(cycle)} f{lead}: {last}")
                print("GRID WARNING "+warnings[-1],flush=True)
    return out,warnings

def pair_cases(rows,obs,now):
    by=defaultdict(list)
    for x in obs: by[x["station"]].append(x)
    for xs in by.values(): xs.sort(key=lambda x:x["valid"])
    core={(r["station"],r["init"],r["valid"],r["lead"]):r for r in rows if r["model"]=="NBM_CORE"}
    cases=[]
    for r in rows:
        if r["model"]=="NBM_CORE" or not now-timedelta(days=30)<=dt(r["valid"])<=now-timedelta(minutes=10): continue
        b=core.get((r["station"],r["init"],r["valid"],r["lead"]))
        if b is None: continue
        for element in ("tmp","dpt","wsp","gst"):
            if r.get(element) is None or b.get(element) is None: continue
            o=closest_observation(by[r["station"]],r["valid"],element)
            if o is None: continue
            cases.append({"station":r["station"],"model":r["model"],"element":element,"init":r["init"],"valid":r["valid"],"lead":r["lead"],
                          "observed_at":o["valid"],"observed":o[element],"forecast":r[element],"nbm_core":b[element],
                          "forecast_received_at":r.get("received_at"),"nbm_received_at":b.get("received_at"),
                          "forecast_key":logical_key("grid_forecasts",r["station"],r["model"],element,"ensemble_mean" if PRODUCTS[r["model"]].kind!="deterministic" else "instantaneous",None,r["init"],r["valid"],r["valid"]),
                          "nbm_key":logical_key("grid_forecasts",b["station"],b["model"],element,"instantaneous",None,b["init"],b["valid"],b["valid"]),
                          "availability_policy":"retrospective_exact_cycle_not_as_of_certified"})
    return cases

def scores(cases,now):
    groups=defaultdict(list)
    for c in cases:
        for station in (c["station"],"ALL"):
            for days in (7,30):
                if dt(c["valid"])>=now-timedelta(days=days): groups[(station,c["model"],c["element"],c["lead"],days)].append(c)
    result=[]
    for (station,model,element,lead,days),xs in sorted(groups.items()):
        e=[c["forecast"]-c["observed"] for c in xs];b=[c["nbm_core"]-c["observed"] for c in xs]
        result.append(dict(station=station,model=model,element=element,lead=lead,days=days,n=len(xs),
                           mae=round(statistics.mean(map(abs,e)),3),nbmMAE=round(statistics.mean(map(abs,b)),3),
                           bias=round(statistics.mean(e),3),nbmBias=round(statistics.mean(b),3)))
    return result

def publish(rows,warnings,now,requested_leads=None):
    cases=pair_cases(rows,read_archive("observations.json"),now)
    root=STORE/"grid_pairs";root.mkdir(parents=True,exist_ok=True)
    path=root/"latest.jsonl.gz"
    write_rows(path,cases)
    write_json(root/"manifest.json",{"schema_version":1,"method":"pairwise-nbm-core-exact-station-cycle-valid-lead-v1","case_count":len(cases),
              "sha256":sha_file(path),"inputs":{"grid_forecasts.json":sha_file(GRID_FILE),"observations.json":sha_file(ARCHIVE/"observations.json")},"generated_at":iso(now)})
    feeds=[]
    for model,cfg in PRODUCTS.items():
        subset=[r for r in rows if r["model"]==model]
        latest=max((r["init"] for r in subset),default=None)
        expected=iso(eligible_cycles(now,model,1)[0])
        current=[r for r in subset if r["init"]==latest]
        coverage=sorted({r["lead"] for r in current if sum(x["lead"]==r["lead"] for x in current)==len(STATIONS)})
        target=sorted(set(requested_leads or cfg.leads)&set(supported_leads(model,dt(latest) if latest else dt(expected))))
        cycle_count=len({r["init"] for r in subset})
        status="missing" if not latest else "stale" if latest<expected else "partial" if not set(target)<=set(coverage) else "available"
        feeds.append({"id":model,"label":cfg.label,"family":cfg.family,"kind":cfg.kind,"source":cfg.source,"latestCycle":latest,
                      "expectedCycle":expected,"status":status,"requestedLeads":target,"cycleCount":cycle_count,
                      "stationCount":len({r["station"] for r in current}),"leads":coverage,"records":len(subset),
                      "elements":sorted({e for r in current for e in ("tmp","dpt","wsp","gst","gstmax") if e in r}),
                      "warnings":[w for w in warnings if w.startswith(model+" ")]})
    latest_rows=[]
    for feed in feeds:
        for r in rows:
            if r["model"]==feed["id"] and r["init"]==feed["latestCycle"]:
                latest_rows.append({k:v for k,v in r.items() if k not in ("fieldMetadata","ensemble_member_values","ensemble_member_fields")})
    write_json(OUT,{"generatedAt":iso(utcnow()),"collectionStartedAt":iso(now),"dataStatus":"collecting" if rows else "unavailable","feeds":feeds,"latestForecasts":latest_rows,
                    "scores":scores(cases,now),"quality":{"archiveRows":len(rows),"pairedCases":len(cases),"warnings":warnings,
                    "comparisonMethod":"Pairwise against NBM Core on exact initialization, valid time and lead. Cohorts vary by model; do not rank across pairs."}})
    if len({(c["model"],c["station"],c["init"],c["lead"],c["element"]) for c in cases})!=len(cases):
        raise ValueError("Duplicate native verification cases")
    print(f"GRID publication: {sum(f['records']>0 for f in feeds)}/{len(feeds)} feeds with data; {len(rows)} station forecasts; {len(cases)} NBM common pairs",flush=True)

def field_set(row):
    return {e for e in ("tmp","dpt","wsp","gst","gstmax") if row.get(e) is not None}

def prefer_forecast(old,new):
    """Preserve a complete original-vintage row if a repeat loses fields.
    Do not splice values from different receipts into one source record."""
    if old is None or field_set(old)<=field_set(new):
        return new
    return old

def run(models,leads,cycles,offline=False,historical_hours=0):
    now=utcnow();seed_existing()
    collection_time=now-timedelta(hours=historical_hours)
    old=read_archive("grid_forecasts.json")
    data={(r["model"],r["station"],r["init"],r["lead"]):r for r in old}
    groups=defaultdict(set)
    for r in old: groups[(r["model"],r["init"],r["lead"])].add(r["station"])
    existing={k for k,s in groups.items() if s==set(STATIONS)}
    # Retry recovered incomplete wind/gust fields rather than declaring them complete.
    for r in old:
        if (r["model"]=="NBM_CORE" and "gst" not in r and "gstmax" not in r) or (r["model"]=="RAP" and "wsp" not in r) or (r["model"] in ("IFS","AIFS","IFS_ENS50","AIFS_ENS50") and not {"tmp","dpt","wsp"}<=field_set(r)):
            existing.discard((r["model"],r["init"],r["lead"]))
    # NBM needs only the overlap with a non-synoptic product at that cycle.
    # Avoid fetching unsupported extended files for RAP-only cycles.
    warnings=[]
    if not offline:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures={m:pool.submit(collect_one,m,collection_time,leads,existing,cycles) for m in models}
            for m,job in futures.items():
                rows,errs=job.result();warnings.extend(errs)
                batches=defaultdict(list)
                for row in rows: batches[row["received_at"]].append(row)
                for received,batch in batches.items():
                    preserve("grid_forecasts",batch,received,"backfill" if dt(batch[0]["valid"])<=dt(received) else "live")
                    for row in batch:
                        key=(row["model"],row["station"],row["init"],row["lead"])
                        data[key]=prefer_forecast(data.get(key),row)
    archive=sorted((r for r in data.values() if dt(r["valid"])>=now-timedelta(days=35)),key=lambda r:(r["model"],r["init"],r["lead"],r["station"]))
    write_json(GRID_FILE,archive)
    publish(archive,warnings,now,leads)
    if not offline:
        audit()
        if not archive: raise RuntimeError("No actual native-grid forecasts collected")

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--models",nargs="+",choices=PRODUCTS,default=list(PRODUCTS))
    p.add_argument("--leads",nargs="+",type=int,default=[12,24])
    p.add_argument("--cycles",type=int,choices=(1,2,3,4,5,6,7,8),default=1)
    p.add_argument("--offline",action="store_true")
    p.add_argument("--historical-hours",type=int,choices=(0,36,48),default=0)
    p.add_argument("--require-pairs",action="store_true")
    p.add_argument("--require",nargs="*",choices=PRODUCTS,default=[])
    args=p.parse_args()
    run(args.models,args.leads,args.cycles,args.offline,args.historical_hours)
    if args.require_pairs and not json.loads(OUT.read_text())["quality"]["pairedCases"]:
        raise SystemExit("No actual common verification cases")
    if args.require:
        data=json.loads(OUT.read_text())
        absent=[f["id"] for f in data["feeds"] if f["id"] in args.require and (not f["records"] or (not args.historical_hours and f["status"]=="stale"))]
        if absent: raise SystemExit("Required sources unavailable/stale: "+", ".join(absent))
