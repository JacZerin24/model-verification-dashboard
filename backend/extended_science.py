"""Phase 5 additional native forecast/observation adapters.

All new products remain in a separate archive; exact GRIB parameter, level,
statistical period, units, cycle and valid time are checked before admission.
"""
import argparse
import csv
import io
import json
import math
import re
import urllib.parse
import urllib.request
import urllib.error
import time
from collections import defaultdict
from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
from pipeline import ROOT, ARCHIVE, STATIONS, dt, iso, utcnow, get_text, read_archive, write_json
from grid_sources import urls, eligible_cycles, supported_leads
from grid_guidance import request
from nbm_qmd import source_url, PERCENTILES
from durable import preserve, seed_existing, sha_file, write_rows, qc_flags, logical_key
from verification_store import STORE

FORECAST=ARCHIVE/"extended_forecasts.json"
OBS=ARCHIVE/"extended_observations.json"
HEALTH=ROOT/"public"/"data"/"extended-health.json"
MODELS=("NBM_CORE","HRRR","RRFS","GFS_RAW")
LEADS=(6,12,24,36,48)
BASE="https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
PARAMS={"vis":(0,19,0),"cig":(0,3,5),"qpf6":(0,1,8),"pop6":(0,1,8),"tmin18":(0,0,0)}
UNITS={"vis":"mi","cig":"ft","qpf6":"in","pop6":"fraction","tmin18":"degF"}
MIN_GROUP=re.compile(r"(?<![A-Z0-9])2([01])(\d{3})(?!\d)")
MAX_GROUP=re.compile(r"(?<![A-Z0-9])1[01]\d{3}(?!\d)")
PRECIP_GROUP=re.compile(r"(?<![A-Z0-9])6(\d{4}|////)(?!\d)")
def safe_float(x):
    try:
        v=float(x)
        return v if math.isfinite(v) else None
    except (ValueError,TypeError):return None

def minimum_f(raw):
    rm=raw.split(" RMK ",1)[1] if " RMK " in raw else ""
    m=MIN_GROUP.search(rm)
    if not m:return None
    return round((int(m[2])/10)*(-1 if m[1]=="1" else 1)*1.8+32,2)

def synoptic_near(valid):
    t=dt(valid)
    h=t.replace(minute=0,second=0,microsecond=0)
    options=[h+timedelta(hours=i) for i in range(-6,7) if (h.hour+i)%6==0]
    closest=min(options,key=lambda x:abs((x-t).total_seconds()))
    return closest if abs((closest-t).total_seconds())<=20*60 else None

def precipitation(raw,valid):
    # ASOS automated six-hour reports: omission denotes no measurable
    # accumulation only when the report carries synoptic extrema and no
    # precipitation sensor/missing-data indicators. Trace is below .01 in.
    end=synoptic_near(valid)
    if not end or " RMK " not in raw or re.search(r"\bSPECI\b",raw):return None
    rm=raw.split(" RMK ",1)[1]
    if re.search(r"\b(?:PNO|PWINO)\b|(?:^|\s)(?:P////|6////)(?:\s|$)",rm) or "$" in rm:return None
    m=PRECIP_GROUP.search(rm)
    if m:
        return (int(m[1])/100,"explicit_6h_amount_or_trace") if m[1]!="////" else None
    if re.search(r"\bAO2\b",rm) and MIN_GROUP.search(rm) and MAX_GROUP.search(rm):
        return (0.,"routine_AO2_synoptic_dry_omission_assumption")
    return None

def ceiling(raw):
    if re.search(r"\b(?:CHINO|CLDNO)\b",raw):return None
    body=raw.split(" RMK ",1)[0]
    if re.search(r"\b(?:BKN|OVC|VV)///",body):return None
    layers=[int(x)*100 for x in re.findall(r"\b(?:BKN|OVC|VV)(\d{3})(?:CB|TCU)?\b",body)]
    if layers:return min(5000,min(layers))
    # Explicit reported clear or non-ceiling sky coverage; censor at 5000 ft.
    if re.search(r"\b(?:CLR|SKC|NSC|NCD|FEW\d{3}|SCT\d{3})(?:CB|TCU)?\b",body):
        return 5000.
    return None

def parse_observations(csv_text,station):
    out=[]
    for row in csv.DictReader(io.StringIO("\n".join(x for x in csv_text.splitlines() if x.strip() and not x.startswith("#")))):
        try: valid=iso(dt(row.get("valid")))
        except (ValueError,TypeError):continue
        raw=row.get("metar") or ""
        if not raw or raw=="M":continue
        def add(e,value,start,stat,basis):
            if value is None or qc_flags({},e,value):return
            out.append({"station":station,"product":"ASOS_EXTENDED","element":e,"value":value,"start":start,"valid":valid,"statistic":stat,
                        "source":"IEM ASOS METAR","source_reference":BASE,"source_reports":[valid],"observationBasis":basis})
        vis=safe_float(row.get("vsby"))
        if vis is not None and vis>=0 and not re.search(r"\bVISNO\b",raw):add("vis",min(10,vis),valid,"instantaneous_capped_10mi","reported_visibility_capped_10mi")
        add("cig",ceiling(raw),valid,"instantaneous_capped_5000ft","METAR_ceiling_capped_5000ft")
        if synoptic_near(valid) and not re.search(r"\bSPECI\b",raw):
            add("min6h",minimum_f(raw),iso(dt(valid)-timedelta(hours=6)),"minimum_6h_report","explicit_6h_minimum")
            precip=precipitation(raw,valid)
            if precip:add("qpf6",precip[0],iso(dt(valid)-timedelta(hours=6)),"accumulation_6h_report",precip[1])
    return out

def fetch_obs(station,now,days):
    m=STATIONS[station];s=now-timedelta(days=days);e=now+timedelta(days=1)
    params=[("station",m["iem"]),("network",m["network"]),("data","metar"),("data","vsby"),("year1",s.year),("month1",s.month),("day1",s.day),("year2",e.year),("month2",e.month),("day2",e.day),("tz","Etc/UTC"),("format","onlycomma"),("missing","M"),("trace","T"),("direct","no"),("report_type","3"),("report_type","4")]
    url=BASE+"?"+urllib.parse.urlencode(params)
    for attempt in range(3):
        try:
            req=urllib.request.Request(url,headers={"User-Agent":"model-verification-dashboard/0.5 (+github.com/JacZerin24/model-verification-dashboard)"})
            with urllib.request.urlopen(req,timeout=45) as response:
                content=response.read().decode("utf-8-sig")
            if content.lstrip().startswith("<"):raise ValueError("Expected CSV, received HTML")
            return parse_observations(content,station)
        except urllib.error.HTTPError as exc:
            if exc.code not in (429,500,502,503,504) or attempt==2:raise
            raw=exc.headers.get("Retry-After","")
            delay=max(60*(attempt+1),int(raw) if raw.isdigit() else 0)
            if delay>180:raise
            print("EXTENDED OBS RETRY",station,exc.code,delay,flush=True)
            time.sleep(delay)
        except OSError:
            if attempt==2:raise
            time.sleep(15*(attempt+1))

def inventory(text,total,lead,minimum=False):
    # Skip multi-field messages; selected NBM scalar fields must be standalone.
    rows=[]
    for line in text.splitlines():
        m=re.match(r"^\d+(?:\.\d+)?:([0-9]+):(.+)$",line.strip())
        if m:rows.append((int(m[1]),m[2]))
    offsets=sorted({x[0] for x in rows});ends=dict(zip(offsets,offsets[1:]+[total]))
    counts=defaultdict(int)
    for off,_ in rows:counts[off]+=1
    found={};ambiguous=set()
    for off,desc in rows:
        if counts[off]!=1:continue
        parts=desc.split(":")
        if len(parts)<4:continue
        field,level,temporal=parts[1:4];suffix=":".join(parts[4:]).strip(": ")
        if off<0 or ends[off]<=off:continue
        if minimum:
            m=re.fullmatch(r"(\d+)-(\d+) hour min fcst",temporal)
            p=re.fullmatch(r"(10|25|50|75|90)% level",suffix)
            if field!="TMP" or level!="2 m above ground" or not m or not p or int(m[2])!=lead or int(m[2])-int(m[1])!=18:continue
            key=("tmin18",int(p[1]))
        elif field=="VIS" and level=="surface" and temporal==f"{lead} hour fcst" and not suffix:key=("vis",None)
        elif field in ("HGT","CEIL") and level in ("cloud ceiling","cloud ceiling height") and temporal==f"{lead} hour fcst" and not suffix:key=("cig",None)
        elif field=="APCP" and level=="surface" and temporal==f"{lead-6}-{lead} hour acc fcst" and not suffix:key=("qpf6",None)
        elif field=="APCP" and level=="surface" and temporal==f"{lead-6}-{lead} hour acc fcst" and re.fullmatch(r"prob\s*>\s*0\.254(?:0*)?(?::prob fcst \d+/\d+)?",suffix):key=("pop6",None)
        else:continue
        if key in found:ambiguous.add(key)
        found[key]=(off,ends[off]-1,desc)
    for key in ambiguous:found.pop(key,None)
    return found

def decode(message,element,p,cycle,lead,product,url,description):
    import eccodes as ec
    if not message.startswith(b"GRIB") or not message.endswith(b"7777"):raise ValueError("Invalid GRIB framing")
    g=ec.codes_new_from_message(message)
    try:
        def v(k):return ec.codes_get(g,k)
        param=tuple(int(v(k)) for k in ("discipline","parameterCategory","parameterNumber"))
        if param!=PARAMS[element] and not (element=="cig" and param==(0,6,13)):raise ValueError("Unexpected GRIB parameter "+str(param))
        if int(v("dataDate"))!=int(cycle.strftime("%Y%m%d")) or int(v("dataTime"))!=cycle.hour*100:raise ValueError("Wrong initialization")
        end=cycle+timedelta(hours=lead)
        if int(v("validityDate"))!=int(end.strftime("%Y%m%d")) or int(v("validityTime"))!=end.hour*100:raise ValueError("Wrong valid time")
        step=str(v("stepType"));level=str(v("typeOfLevel"));unit=str(v("units"))
        if element=="tmin18":
            if step!="min" or int(v("startStep"))!=lead-18 or int(v("endStep"))!=lead or int(v("stepUnits"))!=1 or int(v("typeOfStatisticalProcessing"))!=3 or level!="heightAboveGround" or int(v("level"))!=2 or unit!="K" or int(v("percentileValue"))!=p:raise ValueError("Invalid 18h Tmin quantile metadata")
            start=end-timedelta(hours=18);stat="minimum_18h";convert=lambda x:(x-273.15)*1.8+32
        elif element=="pop6":
            if int(v("productDefinitionTemplateNumber"))!=9 or int(v("probabilityType"))!=1 or abs(int(v("scaledValueOfUpperLimit"))*10**(-int(v("scaleFactorOfUpperLimit")))-.254)>1e-6 or int(v("startStep"))!=lead-6 or int(v("endStep"))!=lead or int(v("stepUnits"))!=1 or level!="surface":raise ValueError("Invalid precipitation probability metadata")
            # ecCodes may expose the underlying APCP parameter unit instead of
            # percent; template 4.9 encodes probability values as percentages.
            if unit not in ("%","percent","Numeric","kg m**-2","kg m-2"):raise ValueError("Unexpected probability unit "+unit)
            start=end-timedelta(hours=6);stat="probability_gt_0.254mm_6h";convert=lambda x:x/100
        elif element=="qpf6":
            if step!="accum" or int(v("startStep"))!=lead-6 or int(v("endStep"))!=lead or int(v("stepUnits"))!=1 or level!="surface" or unit not in ("kg m**-2","kg m-2"):raise ValueError("Invalid six-hour QPF metadata")
            start=end-timedelta(hours=6);stat="accumulation_6h";convert=lambda x:x/25.4
        elif element=="vis":
            if step!="instant" or level!="surface" or unit!="m":raise ValueError("Invalid visibility metadata")
            start=end;stat="instantaneous_capped_10mi";convert=lambda x:min(10,x/1609.344)
        else:
            if step!="instant" or level!="cloudCeiling" or unit not in ("m","gpm"):raise ValueError("Invalid ceiling metadata "+level+" "+unit)
            start=end;stat="instantaneous_capped_5000ft";convert=lambda x:min(5000,x/0.3048)
        meta={k:str(v(k)) for k in ("centre","generatingProcessIdentifier","productDefinitionTemplateNumber","gridType") if ec.codes_is_defined(g,k)}
        result=[]
        for s,loc in STATIONS.items():
            pt=ec.codes_grib_find_nearest(g,loc["lat"],loc["lon"])[0]
            x=float(pt["value"]);distance=float(pt["distance"])
            if not math.isfinite(x) or abs(x)>1e7 or distance>80:continue
            if element in ("vis","cig","qpf6","pop6") and x<0:continue
            value=round(convert(x),4)
            if qc_flags({},element,value):continue
            result.append({"station":s,"product":product,"element":element,"value":value,"percentile":p,"init":iso(cycle),"valid":iso(end),"start":iso(start),"lead":lead,
                           "statistic":stat,"source":"NOAA native GRIB2","source_reference":url,"inventory":description,"gribMetadata":meta,"gridDistanceKm":round(distance,2)})
        return result
    finally:ec.codes_release(g)

def collect_file(model,cycle,lead,minimum=False):
    candidates=[source_url(cycle,lead)] if minimum else urls(model,cycle,lead)
    last=None
    for url in candidates:
        try:
            idx=request(url+".idx").decode()
            fields=inventory(idx,request(url,head=True),lead,minimum)
            if model=="NBM_CORE" and not minimum and ("pop6",None) not in fields:
                print("POP INVENTORY",iso(cycle),lead,[line for line in idx.splitlines() if ":APCP:" in line and "prob" in line.lower()][:10],flush=True)
            if not fields:
                if minimum:print("TMIN INVENTORY",iso(cycle),lead,[line for line in idx.splitlines() if ":TMP:" in line and "min" in line.lower()][:12],flush=True)
                raise ValueError("No qualifying inventory fields")
            rows=[];warnings=[]
            for (e,p),(a,b,desc) in fields.items():
                try:rows.extend(decode(request(url,a,b),e,p,cycle,lead,"NBM_QMD" if minimum else model,url,desc))
                except Exception as exc:warnings.append(f"{model} {iso(cycle)} f{lead} {e}: {type(exc).__name__}: {str(exc)[:100]}")
            if not rows:raise ValueError("; ".join(warnings) or "No valid gridpoints")
            receipt=iso(utcnow())
            for row in rows:row["received_at"]=receipt
            return rows,warnings
        except Exception as exc:last=f"{type(exc).__name__}: {str(exc)[:140]}"
    return [],[f"{model} {iso(cycle)} f{lead}: {last}"]

def identity(r):
    return tuple(r.get(k) for k in ("station","product","element","init","valid","start","percentile"))

def matches(obs,forecast):
    e=forecast["element"];end=dt(forecast["valid"])
    candidates=obs.get((forecast["station"],"min6h" if e=="tmin18" else "qpf6" if e=="pop6" else e),[])
    if e=="tmin18":
        found=[]
        for hour in (12,6,0):
            target=end-timedelta(hours=hour)
            pool=[r for r in candidates if abs((dt(r["valid"])-target).total_seconds())<=1200]
            if not pool:return None
            found.append(min(pool,key=lambda r:(abs((dt(r["valid"])-target).total_seconds()),r["valid"])))
        if len({r["valid"] for r in found})!=3:return None
        return min(r["value"] for r in found),forecast["valid"],[r["valid"] for r in found],"three near-synoptic six-hour minimum remarks"
    tolerance=1200 if e in ("qpf6","pop6") else 2400
    pool=[r for r in candidates if abs((dt(r["valid"])-end).total_seconds())<=tolerance]
    if e in ("qpf6","pop6") and (end.hour%6 or end.minute):return None
    if not pool:return None
    r=min(pool,key=lambda r:(abs((dt(r["valid"])-end).total_seconds()),r["valid"]))
    return r["value"],r["valid"],[r["valid"]],r["observationBasis"]

def create_cases(forecasts,observations,now):
    obs=defaultdict(list)
    for r in observations:obs[(r["station"],r["element"])].append(r)
    eligible=[r for r in forecasts if now-timedelta(days=30)<=dt(r["valid"])<=now-timedelta(minutes=20)]
    det=[];quant=[];prob=[];groups=defaultdict(list)
    base={(r["station"],r["element"],r["init"],r["valid"],r["start"]):r for r in eligible if r["product"]=="NBM_CORE"}
    for r in eligible:
        if r["element"]=="tmin18":
            groups[(r["station"],r["init"],r["start"],r["valid"])].append(r);continue
        found=matches(obs,r)
        if not found:continue
        observed,at,reports,basis=found
        if r["element"]=="pop6":
            prob.append({"station":r["station"],"product":r["product"],"element":"qpf6","lead":str(r["lead"])+"h","init":r["init"],"valid":r["valid"],"start":r["start"],"observed_at":at,"observed":observed,"source_reports":reports,"observationBasis":basis,"eventLabel":"6h precipitation >0.01 in (encoded threshold)","threshold":.01,"op":"gt","event":int(observed>.01),"probability":r["value"],"received_at":r.get("received_at")})
            continue
        b=base.get((r["station"],r["element"],r["init"],r["valid"],r["start"]))
        if r["product"]=="NBM_CORE":b=None
        det.append({"dataset":"Extended NBM exact pair" if b else "Extended standalone","station":r["station"],"product":r["product"],"element":r["element"],"init":r["init"],"valid":r["valid"],"start":r["start"],"lead":str(r["lead"])+"h",
                    "forecast":r["value"],"observed":observed,"observed_at":at,"source_reports":reports,"observationBasis":basis,"baseline":b["value"] if b else None,"baselineProduct":"NBM_CORE" if b else None,"cohort":r["product"]+"+NBM_CORE" if b else r["product"],"received_at":r.get("received_at"),
                    "forecast_key":logical_key("extended_forecasts",r["station"],r["product"],r["element"],r["statistic"],None,r["init"],r["start"],r["valid"])})
    for k,rows in groups.items():
        q={str(r["percentile"]):r["value"] for r in rows}
        if set(q)!={"10","25","50","75","90"} or [q[str(p)] for p in PERCENTILES]!=sorted(q.values()):continue
        r=rows[0];found=matches(obs,r)
        if not found:continue
        observed,at,reports,basis=found
        quant.append({"station":r["station"],"element":"tmin18","valid_start":r["start"],"valid_end":r["valid"],"observed":observed,"observed_at":at,"source_reports":reports,"observationBasis":basis,
                      "forecasts":[{"product":"NBM_QMD","init_time":r["init"],"lead_hours":r["lead"],"percentiles":q,"value":None}]})
    return det,quant,prob

def save_cases(name,rows,now):
    path=STORE/name/"latest.jsonl.gz";write_rows(path,rows)
    write_json(path.parent/"manifest.json",{"case_count":len(rows),"sha256":sha_file(path),"generated_at":iso(now),"inputs":{p.name:sha_file(p) for p in (FORECAST,OBS)},"method":"exact GRIB support; capped aviation values and near-synoptic reported six-hour groups; retrospective"})

def run(offline=False,days=2):
    now=utcnow();seed_existing();warnings=[]
    forecasts={identity(r):r for r in read_archive(FORECAST.name)};observations={identity(r):r for r in read_archive(OBS.name)}
    if not offline:
        # Sequential station requests, with a shorter incremental lookback
        # after initial backfill, avoid overloading the IEM shared service.
        for s in STATIONS:
            try:
                days_back=3 if any(r["station"]==s and dt(r["valid"])>=now-timedelta(days=2) for r in observations.values()) else 35
                rows=fetch_obs(s,now,days_back);preserve("extended_observations",rows,utcnow(),"live")
                for row in rows:observations[identity(row)]=row
                print("EXTENDED OBS",s,len(rows),flush=True)
            except Exception as exc:warnings.append(f"OBS {s}: {type(exc).__name__}: {str(exc)[:160]}")
            time.sleep(2)
        tasks=[]
        for m in MODELS:
            for cycle in eligible_cycles(now,m,max(1,days*4)):
                for lead in LEADS:
                    if lead not in supported_leads(m,cycle):continue
                    existing=[r for r in forecasts.values() if r["product"]==m and r.get("init")==iso(cycle) and r["lead"]==lead]
                    required=("vis","cig","qpf6","pop6") if m=="NBM_CORE" else ("vis","cig","qpf6")
                    if all(sum(r["element"]==e for r in existing)==len(STATIONS) for e in required):continue
                    tasks.append((m,cycle,lead,False))
        # NBM Tmin is 00-18Z support (nominally labeled 12Z in text).
        # Match actual GRIB end at 18Z, not the text display time.
        ready=now-timedelta(hours=9)
        day=ready.replace(hour=18,minute=0,second=0,microsecond=0)
        if day>ready:day-=timedelta(days=1)
        for age in range(max(2,days)):
            cycle=day-timedelta(days=age)
            for lead in (24,48,72):
                if sum(r["element"]=="tmin18" and r.get("init")==iso(cycle) and r["lead"]==lead for r in forecasts.values())>=35:continue
                tasks.append(("NBM_QMD",cycle,lead,True))
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs=[pool.submit(collect_file,*task) for task in tasks]
            for task,job in zip(tasks,jobs):
                rows,err=job.result();warnings.extend(err)
                if rows:
                    receipt=rows[0]["received_at"];preserve("extended_forecasts",rows,receipt,"backfill" if dt(rows[0]["valid"])<=dt(receipt) else "live")
                    for r in rows:forecasts[identity(r)]=r
                    print("EXTENDED GRID",task[0],iso(task[1]),task[2],len(rows),sorted({r["element"] for r in rows}),flush=True)
    cutoff=now-timedelta(days=35)
    fs=sorted((r for r in forecasts.values() if dt(r["valid"])>=cutoff),key=lambda r:str(identity(r)))
    os=sorted((r for r in observations.values() if dt(r["valid"])>=cutoff),key=lambda r:str(identity(r)))
    write_json(FORECAST,fs);write_json(OBS,os)
    det,quant,prob=create_cases(fs,os,now)
    save_cases("extended_deterministic",det,now);save_cases("tmin",quant,now);save_cases("extended_probability",prob,now)
    counts={}
    for r in fs:counts[r["product"]+"/"+r["element"]]=counts.get(r["product"]+"/"+r["element"],0)+1
    write_json(HEALTH,{"generatedAt":iso(now),"forecastRows":len(fs),"observationRows":len(os),"deterministicCases":len(det),"tminCases":len(quant),"probabilityCases":len(prob),"sourceCounts":counts,"warnings":warnings})
    print("EXTENDED RESULTS",json.dumps({"forecastRows":len(fs),"observations":len(os),"deterministicCases":len(det),"tminCases":len(quant),"probabilityCases":len(prob),"sources":counts,"warnings":len(warnings)}),flush=True)
    for w in warnings:print("EXTENDED WARNING",w,flush=True)
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--offline",action="store_true");p.add_argument("--days",type=int,choices=(1,2,3,5),default=1);a=p.parse_args();run(a.offline,a.days)
