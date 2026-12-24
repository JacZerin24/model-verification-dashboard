"""Reproducible Phase 5 diagnostics, from full archived cases rather than UI previews."""
import json
from collections import defaultdict
from datetime import timedelta
from pipeline import ROOT, ARCHIVE, STATIONS, dt, iso, utcnow, read_archive, closest_observation, write_json
from durable import sha_file, read_rows, write_rows, observation_usable
from verification_store import STORE
from science_metrics import deterministic,quantile_metrics,ensemble_metrics,probability_metrics,categorical

OUT=ROOT/"public"/"data"/"science.json"
ELEMENT_UNITS={"tmp":"°F","dpt":"°F","tmax18":"°F","tmin18":"°F","wsp":"kt","gst":"kt","gstmax":"kt","vis":"mi","cig":"ft","qpf6":"in"}
EVENTS={"tmp":[("freeze",32,"le"),("heat95",95,"ge")],"dpt":[("humid60",60,"ge")],"wsp":[("wind20",20,"ge")],"gst":[("gust35",35,"ge")],
        "tmin18":[("freeze",32,"le")],"tmax18":[("heat95",95,"ge")],"vis":[("IFR visibility",3,"lt"),("LIFR visibility",1,"lt")],
        "cig":[("IFR ceiling",1000,"lt"),("LIFR ceiling",500,"lt")],"qpf6":[("measurable precip",.01,"ge"),("heavy 6h precip",1,"ge")]}

def load_cases(name,inputs):
    path=STORE/name/"latest.jsonl.gz"
    manifest=STORE/name/"manifest.json"
    if not path.exists() or not manifest.exists():return []
    m=json.loads(manifest.read_text())
    rows=read_rows(path)
    if len(rows)!=m["case_count"] or sha_file(path)!=m["sha256"]:raise ValueError("Science input integrity failure "+name)
    inputs[name]={"sha256":m["sha256"],"caseCount":len(rows),"generatedAt":m.get("generated_at")}
    return rows

def regime_lookup(obs):
    return {(r["station"],r["valid"]):r for r in obs}

def regimes(row,lookup):
    obs=lookup.get((row["station"],iso(dt(row["observed_at"]))))
    if not obs:return []
    tags=[]
    if observation_usable(obs,"tmp"):
        tags.append("cold <=40F" if obs["tmp"]<=40 else "hot >=90F" if obs["tmp"]>=90 else "moderate temperature")
    if observation_usable(obs,"tmp") and observation_usable(obs,"dpt"):
        tags.append("near saturated T-Td <=3F" if obs["tmp"]-obs["dpt"]<=3 else "T-Td >3F")
    if observation_usable(obs,"wsp"):
        tags.append("light wind <=5kt" if obs["wsp"]<=5 else "wind >=15kt" if obs["wsp"]>=15 else "wind 5-15kt")
    tags.append("daytime UTC 12-23" if 12<=dt(row["observed_at"]).hour<24 else "nighttime UTC 00-11")
    return tags

def normalized_det(cases,grid,extended):
    out=[]
    for c in cases:
        # NBS and NBE are distinct; a shared baseline exists only in each actual cohort.
        fs=c["forecasts"];baseline=next((f for f in fs if f["product"]=="NBS"),None) or next((f for f in fs if f["product"]=="NBE"),None)
        cohort="+".join(sorted(f["product"] for f in fs))
        for f in fs:
            reference=baseline if baseline and f["product"]!=baseline["product"] else None
            out.append({"dataset":"MOS common cohort","station":c["station"],"product":f["product"],"element":c["element"],"valid":c["valid_end"],"start":c["valid_start"],"observed_at":c["observed_at"],"lead":c["lead_bin"],
                        "forecast":f["value"],"observed":c["observed"],"baseline":reference["value"] if reference else None,"baselineProduct":reference["product"] if reference else None,"cohort":cohort})
    for c in grid:
        out.append({"dataset":"Native exact NBM pair","station":c["station"],"product":c["model"],"element":c["element"],"valid":c["valid"],"observed_at":c["observed_at"],"lead":str(c["lead"])+"h",
                    "forecast":c["forecast"],"observed":c["observed"],"baseline":c["nbm_core"],"baselineProduct":"NBM_CORE","cohort":c["model"]+"+NBM_CORE"})
    out.extend(extended)
    return out

def group_det(rows,lookup):
    groups=defaultdict(list)
    for r in rows:
        key=(r["dataset"],r["product"],r["element"],r["lead"],r.get("baselineProduct"),r.get("cohort"))
        for station in ("ALL",r["station"]):groups[(*key,station,"all")].append(r)
        for tag in regimes(r,lookup):groups[(*key,"ALL",tag)].append(r)
    results=[]
    for key,rs in sorted(groups.items(),key=lambda item:str(item[0])):
        dataset,product,element,lead,base,cohort,station,regime=key
        results.append(dict(dataset=dataset,product=product,element=element,lead=lead,baselineProduct=base,cohort=cohort,station=station,regime=regime,
                            **deterministic(rs,str(key)),events=[dict(event=label,threshold=t,op=op,**categorical(rs,t,op)) for label,t,op in EVENTS.get(element,[])]))
    return results

def quantile_groups(datasets):
    groups=defaultdict(list)
    for dataset,cs in datasets.items():
        for c in cs:
            for f in c["forecasts"]:
                q=f["percentiles"]
                if not q or set(map(int,q))!={10,25,50,75,90}:continue
                vs=[q[str(p)] for p in (10,25,50,75,90)]
                if vs!=sorted(vs):continue
                r={"station":c["station"],"start":c["valid_start"],"valid":c["valid_end"],"quantiles":q,"observed":c["observed"]}
                for s in ("ALL",c["station"]):groups[(dataset,c["element"],f"{float(f['lead_hours']):g}h",s)].append(r)
    return [dict(dataset=k[0],element=k[1],lead=k[2],station=k[3],**quantile_metrics(v)) for k,v in sorted(groups.items())]

def member_cases(rows,obs,now):
    by=defaultdict(list)
    for o in obs:by[o["station"]].append(o)
    for v in by.values():v.sort(key=lambda r:r["valid"])
    cases=[]
    for r in rows:
        if r["model"] not in ("IFS_ENS50","AIFS_ENS50") or not now-timedelta(days=30)<=dt(r["valid"])<=now-timedelta(minutes=10):continue
        fields=r.get("ensemble_member_fields") or {"tmp":r.get("ensemble_member_values",[])}
        for e,values in fields.items():
            if e not in ("tmp","dpt","wsp") or len(values)!=50:continue
            if any(not observation_usable({e:x},e) for x in values):continue
            o=closest_observation(by[r["station"]],r["valid"],e)
            if o is None:continue
            cases.append({"station":r["station"],"product":r["model"],"element":e,"init":r["init"],"valid":r["valid"],"lead":str(r["lead"])+"h",
                          "observed_at":o["valid"],"observed":o[e],"members":values,"received_at":r.get("received_at"),
                          "availability":"prospective_receipt_before_valid" if r.get("received_at") and dt(r["received_at"])<=dt(r["valid"]) else "retrospective_or_unknown"})
    return cases

def ensemble_groups(cases,prob_cases):
    groups=defaultdict(list);events=defaultdict(list)
    for r in cases:
        for s in ("ALL",r["station"]):
            key=(r["product"],r["element"],r["lead"],s)
            groups[key].append(r)
            for label,t,op in EVENTS.get(r["element"],[]):
                pred=lambda x:x<=t if op=="le" else x<t if op=="lt" else x>=t
                events[(*key,label,t,op)].append({**r,"probability":sum(pred(x) for x in r["members"])/50,"event":int(pred(r["observed"]))})
    for r in prob_cases:
        for s in ("ALL",r["station"]):events[(r["product"],r["element"],r["lead"],s,r["eventLabel"],r["threshold"],r["op"])].append(r)
    ens=[dict(product=k[0],element=k[1],lead=k[2],station=k[3],**ensemble_metrics(v)) for k,v in sorted(groups.items())]
    rel=[dict(product=k[0],element=k[1],lead=k[2],station=k[3],event=k[4],threshold=k[5],op=k[6],**probability_metrics(v)) for k,v in sorted(events.items())]
    return ens,rel

def run():
    now=utcnow();inputs={}
    det=load_cases("deterministic",inputs);grid=load_cases("grid_pairs",inputs)
    qs={k:load_cases(k,inputs) for k in ("qmd","tmax","tmin")}
    extended=load_cases("extended_deterministic",inputs)
    prob=load_cases("extended_probability",inputs)
    obs=read_archive("observations.json")
    raw=read_archive("grid_forecasts.json")
    for n in ("observations.json","grid_forecasts.json"):
        if (ARCHIVE/n).exists():inputs[n]={"sha256":sha_file(ARCHIVE/n)}
    members=member_cases(raw,obs,now)
    path=STORE/"member_probability"/"latest.jsonl.gz";write_rows(path,members)
    write_json(path.parent/"manifest.json",{"case_count":len(members),"sha256":sha_file(path),"generated_at":iso(now),"method":"50-perturbed-member exact-vintage nearest QC ASOS; retrospective unless receipt before valid","inputs":{n:inputs[n] for n in ("observations.json","grid_forecasts.json") if n in inputs}})
    d=group_det(normalized_det(det,grid,extended),regime_lookup(obs))
    q=quantile_groups(qs)
    en,reliability=ensemble_groups(members,prob)
    health_path=ROOT/"public"/"data"/"extended-health.json"
    health=json.loads(health_path.read_text()) if health_path.exists() else {"forecastRows":0,"observationRows":0,"warnings":[],"sourceCounts":{}}
    write_json(OUT,{"extendedHealth":health,"schemaVersion":1,"generatedAt":iso(now),"inputs":inputs,"units":ELEMENT_UNITS,"deterministic":d,"quantile":q,"ensemble":en,"reliability":reliability,
                    "coverage":{"deterministicCases":len(det),"nativePairs":len(grid),"memberCases":len(members),"qmdCases":len(qs["qmd"]),"tmaxCases":len(qs["tmax"]),"tminCases":len(qs["tmin"]),"extendedDeterministicCases":len(extended),"extendedProbabilityCases":len(prob)},
                    "methodNotes":["Different products and cohorts are not interchangeable rankings.","Three-day UTC calendar block bootstrap, 400 replicates; interval withheld below 30 cases, 21 observed days or 8 blocks. Exploratory, not a significance test.","Regimes are observed-condition stratifications, not predictors or diagnosed synoptic regimes.","Five-quantile calibration uses empirical strict/inclusive coverage and WIS; no invented tail probabilities.","ECMWF ensemble probabilities use 50 perturbed members, not the control. Sample climatology Brier skill is descriptive, not out-of-sample.","Retrospective original-vintage scores are not certified as operational as-of predictions."]})
    print("SCIENCE",json.dumps({"deterministicGroups":len(d),"quantileGroups":len(q),"ensembleGroups":len(en),"reliabilityGroups":len(reliability),"memberCases":len(members),"extendedCases":len(extended),"tminCases":len(qs["tmin"])}))

if __name__=="__main__":run()
