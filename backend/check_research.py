"""CI acceptance checks for durable data and case/score consistency."""
import argparse
import json
from collections import defaultdict
from durable import ROOT, DURABLE, ARCHIVE, audit, read_rows, sha_file
from verification_store import STORE, audit_cases

def check(dataset):
    n = audit_cases(dataset)
    rows = read_rows(STORE/dataset/"latest.jsonl.gz")
    manifest = json.loads((STORE/dataset/"manifest.json").read_text())
    for name, expected_hash in manifest["inputs"].items():
        if sha_file(ARCHIVE/name) != expected_hash:
            raise ValueError(f"{dataset}: input hash mismatch {name}")
    dashboard = json.loads((ROOT/"public"/"data"/({"deterministic":"dashboard","qmd":"qmd","tmax":"tmax"}[dataset]+".json")).read_text())
    expected = dashboard["quality"]["fairCaseKeys30d" if dataset=="deterministic" else "completeVerifyingCases"]
    if n != expected or n != dashboard["researchDataset"]["caseCount"]:
        raise ValueError(f"{dataset}: case/score count mismatch")
    if not n:
        raise ValueError(f"{dataset}: no verification cases")
    groups = defaultdict(list)
    for row in rows:
        if dataset == "deterministic":
            expected_models = dashboard["comparisonProducts"][row["element"]][row["lead_bin"]]
            if [x["product"] for x in row["forecasts"]] != expected_models:
                raise ValueError("Incorrect deterministic comparison cohort")
            for fcst in row["forecasts"]:
                groups[(row["element"],row["lead_bin"],fcst["product"])].append(fcst["value"]-row["observed"])
        else:
            f = row["forecasts"][0]
            q = f["percentiles"]
            if set(q) != {"10","25","50","75","90"} or sorted(q.values()) != [q[str(p)] for p in (10,25,50,75,90)]:
                raise ValueError("Incomplete/crossed quantile distribution")
            groups[(row["element"],f["lead_hours"])].append(q["50"]-row["observed"])
        if dataset == "tmax":
            from durable import time_value
            if (time_value(row["valid_end"])-time_value(row["valid_start"])).total_seconds()!=64800 or len(set(row["source_reports"]))!=3 or row["observation_offset_seconds"]!=0:
                raise ValueError("Invalid Tmax temporal match")
        elif abs(row["observation_offset_seconds"])>2400:
            raise ValueError("Observation outside matching tolerance")
    score_rows = dashboard["fairScores"] if dataset=="deterministic" else dashboard["scores"]
    regional = [s for s in score_rows if s["station"]=="ALL" and s["days"]==30]
    for score in regional:
        key = (score["element"],score["lead"],score["model"]) if dataset=="deterministic" else (score["element"],score["lead"])
        errors = groups[key]
        if len(errors)!=score["n"] or abs(sum(map(abs,errors))/len(errors)-score["mae" if dataset=="deterministic" else "p50MAE"])>0.011:
            raise ValueError(f"{dataset}: regional score does not reproduce from cases {key}")
    print(f"Research acceptance passed: {dataset}, {n} complete cases, {len(regional)} reproduced regional score rows, {manifest['unique_observed_windows']} distinct station/element/windows")

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--dataset",action="append",choices=["deterministic","qmd","tmax"],required=True)
    args=parser.parse_args()
    counts=audit(DURABLE)
    for dataset in ("forecasts","observations","qmd_forecasts","tmax_forecasts","metar_max6h","retired_nam_mos"):
        if not counts.get(dataset):
            raise ValueError("Missing seeded data: "+dataset)
    for dataset in args.dataset:
        check(dataset)
