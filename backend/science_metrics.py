"""Verification statistics on paired original-vintage cases.

Three-day UTC calendar blocks retain all stations and repeated forecast vintages
in each block. Intervals are exploratory, not independence-adjusted hypothesis tests.
"""
import math
import random
import hashlib
from collections import defaultdict
from datetime import date
from statistics import mean

def average(xs):
    return mean(xs) if xs else None

def quantile(xs,p):
    xs=sorted(xs)
    if not xs:return None
    k=(len(xs)-1)*p
    lo=int(k);hi=min(lo+1,len(xs)-1)
    return xs[lo]+(xs[hi]-xs[lo])*(k-lo)

def block_ci(rows,metric,key="",replicates=400):
    # metric is a per-case paired contribution; sample entire calendar blocks,
    # not stations or multiple vintages independently.
    by=defaultdict(lambda:[0.,0])
    for row in rows:
        block=date.fromisoformat(row["valid"][:10]).toordinal()//3
        b=by[block];b[0]+=metric(row);b[1]+=1
    blocks=list(by.values())
    days=len({r["valid"][:10] for r in rows})
    result={"blocks":len(blocks),"days":days,"low":None,"high":None}
    if len(rows)<30 or len(blocks)<8 or days<21:return result
    rng=random.Random(int(hashlib.sha256(key.encode()).hexdigest()[:16],16))
    estimates=[]
    for _ in range(replicates):
        sample=rng.choices(blocks,k=len(blocks))
        estimates.append(sum(x[0] for x in sample)/sum(x[1] for x in sample))
    result.update(low=quantile(estimates,.025),high=quantile(estimates,.975))
    return result

def deterministic(rows,key=""):
    if not rows:return {}
    errors=[r["forecast"]-r["observed"] for r in rows]
    base=[r["baseline"]-r["observed"] for r in rows if r.get("baseline") is not None]
    mae=mean(map(abs,errors))
    result={"n":len(rows),"windows":len({(r["station"],r.get("start",r["valid"]),r["valid"]) for r in rows}),
            "mae":mae,"bias":mean(errors),"rmse":math.sqrt(mean([e*e for e in errors])),
            "medianError":quantile(errors,.5),"p90AbsError":quantile(list(map(abs,errors)),.9),
            "maeCI":block_ci(rows,lambda r:abs(r["forecast"]-r["observed"]),key+"mae"),
            "biasCI":block_ci(rows,lambda r:r["forecast"]-r["observed"],key+"bias")}
    if len(base)==len(rows):
        b=mean(map(abs,base))
        result.update(baselineMAE=b,baselineBias=mean(base),maeDifference=mae-b,
                      skill=1-mae/b if b>0 else None,
                      deltaCI=block_ci(rows,lambda r:abs(r["forecast"]-r["observed"])-abs(r["baseline"]-r["observed"]),key+"delta"))
    return result

def pinball(q,y,p):
    return (p if y>=q else 1-p)*abs(y-q)

def interval_score(lo,hi,y,alpha):
    return hi-lo+2/alpha*(max(lo-y,0)+max(y-hi,0))

def wis(q,y):
    return (.5*abs(q[50]-y)+.25*interval_score(q[25],q[75],y,.5)+.1*interval_score(q[10],q[90],y,.2))/2.5

def quantile_metrics(rows):
    qs=[{int(p):v for p,v in r["quantiles"].items()} for r in rows]
    y=[r["observed"] for r in rows]
    return {"n":len(rows),"windows":len({(r["station"],r.get("start",r["valid"]),r["valid"]) for r in rows}),
            "wis":mean(wis(q,o) for q,o in zip(qs,y)),
            "medianMAE":mean(abs(q[50]-o) for q,o in zip(qs,y)),
            "coverage50":mean(q[25]<=o<=q[75] for q,o in zip(qs,y)),
            "coverage80":mean(q[10]<=o<=q[90] for q,o in zip(qs,y)),
            "width50":mean(q[75]-q[25] for q in qs),"width80":mean(q[90]-q[10] for q in qs),
            "quantiles":[{"p":p/100,"below":mean(o<q[p] for q,o in zip(qs,y)),"atOrBelow":mean(o<=q[p] for q,o in zip(qs,y)),
                          "pinball":mean(pinball(q[p],o,p/100) for q,o in zip(qs,y))} for p in (10,25,50,75,90)]}

def crps(members,observed):
    xs=sorted(members);n=len(xs)
    return mean(abs(x-observed) for x in xs)-sum((2*i-n+1)*x for i,x in enumerate(xs))/(n*n)

def ensemble_metrics(rows):
    rank=[0.]*51
    for r in rows:
        xs=r["members"];y=r["observed"]
        less=sum(x<y for x in xs);equal=sum(x==y for x in xs)
        for i in range(less,less+equal+1):rank[i]+=1/(equal+1)
    spread=[mean((x-mean(r["members"]))**2 for x in r["members"]) for r in rows]
    mse=mean((mean(r["members"])-r["observed"])**2 for r in rows)
    return {"n":len(rows),"windows":len({(r["station"],r["valid"]) for r in rows}),
            "crps":mean(crps(r["members"],r["observed"]) for r in rows),
            "ensembleMeanRMSE":math.sqrt(mse),"rmsSpread":math.sqrt(mean(spread)),
            "rankHistogram":rank,"memberCount":50}

def probability_metrics(rows):
    # Rows contain probabilities from actual members or explicit GRIB probability,
    # never inferred tails from five quantiles.
    n=len(rows);rate=mean(r["event"] for r in rows)
    bs=mean((r["probability"]-r["event"])**2 for r in rows)
    bins=[]
    for i in range(10):
        group=[r for r in rows if min(9,int(r["probability"]*10))==i]
        if group:bins.append({"bin":i,"n":len(group),"forecastProbability":mean(r["probability"] for r in group),
                              "observedFrequency":mean(r["event"] for r in group)})
    # Sample climatology is descriptive (not an independent forecast).
    ref=rate*(1-rate)
    return {"n":n,"events":sum(r["event"] for r in rows),"eventRate":rate,"brier":bs,
            "sampleClimatologyBrier":ref,"descriptiveBSS":1-bs/ref if ref>0 else None,"reliability":bins}

def categorical(rows,threshold,op):
    test=(lambda x:x<=threshold) if op=="le" else (lambda x:x<threshold) if op=="lt" else (lambda x:x>=threshold)
    h=m=f=c=0
    for r in rows:
        p,o=test(r["forecast"]),test(r["observed"])
        if p and o:h+=1
        elif o:m+=1
        elif p:f+=1
        else:c+=1
    div=lambda a,b:a/b if b else None
    return {"n":len(rows),"hits":h,"misses":m,"falseAlarms":f,"correctNegatives":c,
            "pod":div(h,h+m),"far":div(f,h+f),"csi":div(h,h+m+f),"frequencyBias":div(h+f,h+m)}
