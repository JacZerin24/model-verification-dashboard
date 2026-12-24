"""Full uncapped, versioned case datasets, separate from compact Pages JSON."""
from __future__ import annotations

from durable import ROOT, UNITS, stamp, time_value, digest, sha_file, write_json, write_rows, read_rows, logical_key, version_metadata
import subprocess
from datetime import timedelta
from pathlib import Path

STORE = ROOT / "data" / "verification"
METHODS = {
    "deterministic": "fixed-active-cohort-nearest-lead-midpoint-v3",
    "qmd": "complete-monotone-quantiles-nearest-qc-observation-v2",
    "tmax": "complete-monotone-quantiles-exact-18h-synoptic-window-v2",
}

def deterministic_case(station, element, valid, lead_bin, selected, obs, expected):
    return {"station":station,"element":element,"valid_start":valid,"valid_end":valid,
            "lead_bin":lead_bin,"observed":obs[element],"observed_at":obs["valid"],
            "observation_source":"IEM ASOS/METAR","source_reports":[obs["valid"]],
            "forecasts":[{"product":m,"init_time":selected[m]["init"],
                          "lead_hours":selected[m]["lead"],"value":selected[m][element],
                          "percentiles":None} for m in expected]}

def quantile_case(case, dataset, period=None):
    is_max = dataset == "tmax"
    valid = case["valid"]
    return {"station":case["station"],"element":"tmax18" if is_max else case["element"],
            "valid_start":period["periodStart"] if period else valid,"valid_end":valid,
            "lead_bin":None,"observed":case["observed"],"observed_at":case["observedAt"],
            "observation_source":period["source"] if period else "IEM ASOS/METAR",
            "source_reports":period["synopticReports"] if period else [case["observedAt"]],
            "forecasts":[{"product":"NBM_QMD","init_time":case["init"],
                          "lead_hours":case["lead"],"value":None,
                          "percentiles":case["forecast"]}]}

def write_cases(dataset, cases, now, inputs, expected_count, root=STORE):
    root = Path(root)
    rows = []
    seen = set()
    for case in cases:
        case = dict(case)
        for k in ("valid_start","valid_end","observed_at"):
            case[k] = stamp(case[k])
        case["source_reports"] = [stamp(t) for t in case["source_reports"]]
        case["forecasts"] = [{**f,"init_time":stamp(f["init_time"])} for f in case["forecasts"]]
        for f in case["forecasts"]:
            f.update(version_metadata(f["product"],f["init_time"]))
            ds = {"deterministic":"forecasts","qmd":"qmd_forecasts","tmax":"tmax_forecasts"}[dataset]
            statistic = "maximum_18h" if dataset=="tmax" else "instantaneous"
            f["archive_logical_keys"] = [logical_key(ds,case["station"],f["product"],case["element"],statistic,p,
                                          f["init_time"],case["valid_start"],case["valid_end"])
                                         for p in ([int(x) for x in f["percentiles"]] if f["percentiles"] else [None])]
        case["observation_archive_logical_keys"] = [
            logical_key("metar_max6h",case["station"],"ASOS_METAR_MAX6H","max6h","maximum_6h_report",None,None,
                        time_value(t)-timedelta(hours=6),t) if dataset=="tmax" else
            logical_key("observations",case["station"],"ASOS",case["element"],"instantaneous",None,None,t,t)
            for t in case["source_reports"]]
        case.update(schema_version=1,dataset=dataset,unit=UNITS[case["element"]],
                    method=METHODS[dataset],
                    observation_offset_seconds=(time_value(case["observed_at"])-time_value(case["valid_end"])).total_seconds(),
                    availability_policy="retrospective_original_vintage_not_as_of_certified")
        # Distinct forecast vintages remain distinct; repeated station windows do not imply independence.
        key = [dataset,case["station"],case["element"],case["valid_start"],case["valid_end"],case["lead_bin"],
               [(f["product"],f["init_time"],f["lead_hours"]) for f in case["forecasts"]]]
        case["case_id"] = digest(key)
        if case["case_id"] in seen:
            raise ValueError("Duplicate verification case")
        seen.add(case["case_id"])
        rows.append(case)
    if len(rows) != expected_count:
        raise ValueError(f"{dataset} full case count mismatch: {len(rows)} != {expected_count}")
    rows.sort(key=lambda x:(x["valid_end"],x["station"],x["element"],x["case_id"]))
    path = root / dataset / "latest.jsonl.gz"
    write_rows(path, rows)
    try:
        code_revision = subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True,stderr=subprocess.DEVNULL).strip()
    except (OSError,subprocess.CalledProcessError):
        code_revision = None
    manifest = {"schema_version":1,"dataset":dataset,"method":METHODS[dataset], "code_revision":code_revision,
                "generated_at":stamp(now),"case_count":len(rows),
                "unique_observed_windows":len({(x["station"],x["element"],x["valid_start"],x["valid_end"]) for x in rows}),
                "sha256":sha_file(path),"inputs":{str(Path(p).name):sha_file(Path(p)) for p in inputs},
                "scope":"rolling 30-day retrospective verification; archived original cycles; not prospective",
                "temporal_note":"18h maxima use three near-synoptic METAR reports, not CLI daily highs" if dataset=="tmax" else "instantaneous observation within 40 minutes"}
    write_json(root/dataset/"manifest.json",manifest)
    print(f"Verification dataset {dataset}: {len(rows)} complete cases",flush=True)
    return manifest

def audit_cases(dataset, root=STORE):
    import json
    root = Path(root)
    manifest = json.loads((root/dataset/"manifest.json").read_text())
    path = root/dataset/"latest.jsonl.gz"
    rows = read_rows(path)
    if len(rows) != manifest["case_count"] or sha_file(path) != manifest["sha256"]:
        raise ValueError("Verification dataset integrity failure: "+dataset)
    if len({x["case_id"] for x in rows}) != len(rows):
        raise ValueError("Duplicate verification case IDs")
    if any(x["dataset"] != dataset or x["method"] != METHODS[dataset] for x in rows):
        raise ValueError("Verification case method mismatch")
    return len(rows)
