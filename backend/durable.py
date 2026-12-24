"""Versioned, non-expiring station research archive. Standard library only."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "data" / "archive"
DURABLE = ROOT / "data" / "durable"
SCHEMA_VERSION = 1
VERSION_REGISTRY = json.loads(Path(__file__).with_name("model_versions.json").read_text())
DATASETS = ("forecasts", "observations", "qmd_forecasts", "tmax_forecasts",
            "metar_max6h", "retired_nam_mos", "grid_forecasts", "extended_forecasts", "extended_observations")
UNITS = {"tmp": "degF", "dpt": "degF", "wsp": "kt", "gst": "kt",
         "tmax18": "degF", "max6h": "degF", "gstmax":"kt", "tmin18":"degF", "min6h":"degF", "vis":"mi", "cig":"ft", "qpf6":"in", "pop6":"fraction"}
BOUNDS = {"tmp": (-80,145), "dpt": (-100,115), "wsp": (0,160),
          "gst": (0,180), "tmax18": (-80,145), "max6h": (-80,145), "gstmax":(0,180), "tmin18":(-100,145), "min6h":(-100,145), "vis":(0,10), "cig":(0,5000), "qpf6":(0,40), "pop6":(0,1)}

def stamp(value=None):
    if value is None:
        value = datetime.now(timezone.utc)
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z","+00:00"))
    if value.tzinfo is None:
        raise ValueError("UTC offset required")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00","Z")

def time_value(value):
    return datetime.fromisoformat(value.replace("Z","+00:00"))

def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",",":"), ensure_ascii=False, allow_nan=False)

def digest(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()

def sha_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def atomic(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name+".tmp")
    temp.write_bytes(content)
    temp.replace(path)

def write_json(path, obj):
    atomic(path, (canonical(obj)+"\n").encode())

def write_rows(path, rows):
    data = "".join(canonical(r)+"\n" for r in rows).encode()
    atomic(path, gzip.compress(data, compresslevel=6, mtime=0))

def read_rows(path):
    if not path.exists():
        return []
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]

def qc_flags(row, element, value):
    flags = []
    lo, hi = BOUNDS[element]
    if not isinstance(value, (int,float)) or not math.isfinite(value) or not lo <= value <= hi:
        flags.append("out_of_range")
    if element == "dpt" and isinstance(row.get("tmp"), (int,float)) and isinstance(value,(int,float)):
        # Allow rounding and small sensor differences. Do not alter temperature.
        if value > row["tmp"] + 2:
            flags.append("dewpoint_above_temperature")
    if element == "gst" and isinstance(row.get("wsp"), (int,float)) and isinstance(value,(int,float)):
        if value + 2 < row["wsp"]:
            flags.append("gust_below_sustained")
    return flags

def observation_usable(row, element):
    value = row.get(element)
    return value is not None and not qc_flags(row, element, value)

def version_metadata(product, init, reported=None):
    """Registry attribution is not a per-message version measurement."""
    entries = [x for x in VERSION_REGISTRY["entries"] if product in x["products"]
               and init and time_value(x["effective_from"]) <= time_value(init)]
    entry = max(entries,key=lambda x:x["effective_from"]) if entries else None
    return {"model_version":reported or (entry["model_version"] if entry else None),
            "model_version_status":"reported" if reported else "notice_attributed" if entry else "unknown" if init else "not_applicable",
            "configuration_epoch":entry["configuration_epoch"] if entry else None,
            "model_version_reference":entry["version_notice"] if entry else None,
            "configuration_reference":entry.get("configuration_notice") if entry else None,
            "registry_reviewed_on":VERSION_REGISTRY["reviewed_on"] if entry else None}

def logical_key(dataset,station,product,element,statistic,percentile,init,start,end):
    return digest([dataset,station,product,element,statistic,percentile,
                   stamp(init) if init else None,stamp(start),stamp(end)])

def normalize(dataset, row):
    """Yield a common long-format payload per reported variable/quantile."""
    if dataset not in DATASETS:
        raise ValueError("Unknown dataset: "+dataset)
    forecast = dataset in ("forecasts","retired_nam_mos","qmd_forecasts","tmax_forecasts","grid_forecasts","extended_forecasts")
    quantile = dataset in ("qmd_forecasts","tmax_forecasts")
    end = stamp(row["valid"])
    init = stamp(row["init"]) if forecast else None
    start = end
    statistic = "instantaneous"
    product = row.get("model") if forecast else "ASOS"
    source = "IEM station MOS" if forecast else "IEM ASOS/METAR"
    if dataset in ("extended_forecasts","extended_observations"):
        product,source=row["product"],row["source"]
        start=stamp(row.get("start",row["valid"]))
        statistic=row["statistic"]
        fields=[(row["element"],row["value"])]
    elif quantile:
        product, source = "NBM_QMD", "NOAA NBM QMD CONUS GRIB2"
        if dataset == "tmax_forecasts":
            start = stamp(row["periodStart"])
            statistic = "maximum_18h"
        fields = [("tmax18" if dataset == "tmax_forecasts" else row["element"], row["value"])]
    elif dataset == "metar_max6h":
        product, statistic = "ASOS_METAR_MAX6H", "maximum_6h_report"
        # Six-hour remark ends near, not necessarily at, the synoptic boundary.
        start = stamp(time_value(end)-timedelta(hours=6))
        fields = [("max6h",row.get("max6h"))]
    else:
        fields = [(e,row.get(e)) for e in ("tmp","dpt","wsp","gst","gstmax")]
    source_ref = None
    if dataset in ("extended_forecasts","extended_observations"):
        source_ref=row["source_reference"]
    elif quantile:
        cycle = time_value(init)
        date, hour = cycle.strftime("%Y%m%d"), cycle.strftime("%H")
        source_ref = f"https://noaa-nbm-grib2-pds.s3.amazonaws.com/blend.{date}/{hour}/qmd/blend.t{hour}z.qmd.f{int(row['lead']):03d}.co.grib2"
    elif dataset == "grid_forecasts":
        source = row["source"]
        source_ref = row["source_reference"]
        statistic = "ensemble_mean" if row["guidance_kind"] in ("mean","members") else "instantaneous"
    elif forecast:
        source_ref = "https://mesonet.agron.iastate.edu/api/1/mos.json"
    else:
        source_ref = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
    version = row.get("model_version")
    for element, value in fields:
        if value is None:
            continue
        if not isinstance(value,(int,float)) or not math.isfinite(value):
            raise ValueError(f"Nonfinite/non-numeric {dataset} {element}")
        field_start=stamp(row["gustPeriodStart"]) if element=="gstmax" else start
        field_statistic=("ensemble_mean_of_period_maximum" if row.get("guidance_kind")=="mean" else "period_maximum") if element=="gstmax" else statistic
        if element=="gstmax" and (field_start>=end or stamp(row["gustPeriodEnd"])!=end):
            raise ValueError("Invalid gust period")
        payload = {
            "schema_version": SCHEMA_VERSION, "dataset":dataset,
            "kind":"forecast" if forecast else "observation",
            "station":row["station"], "product":product, "source":source,
            "source_reference":source_ref, "element":element, "unit":UNITS[element],
            "statistic":field_statistic, "percentile":int(row["percentile"]) if quantile or dataset=="extended_forecasts" and row.get("percentile") is not None else None,
            "value":float(value), "init_time":init, "issued_at":row.get("issued_at"),
            "valid_start":field_start, "valid_end":end,
            "lead_hours":float(row["lead"]) if forecast else None,
            **version_metadata(product,init,version),
            "qc_flags":qc_flags(row,element,value),
            "source_metadata":{k:row[k] for k in ("gridDistanceKm","verificationKind","periodStart","periodEnd","gribMetadata","fieldMetadata","guidance_kind","ensemble_members","ensemble_member_values","ensemble_spread","ensemble_member_fields","ensemble_spread_fields","gustPeriodStart","gustPeriodEnd","source_reports","inventory","gribMetadata","observationBasis","eventThreshold","eventOperator") if k in row},
        }
        if forecast and (time_value(end)-time_value(init)).total_seconds()/3600 != payload["lead_hours"]:
            raise ValueError("Initialization/valid/lead mismatch")
        payload["logical_key"] = logical_key(dataset,row["station"],product,element,field_statistic,payload["percentile"],init,field_start,end)
        payload["content_id"] = digest(payload)
        yield payload

def catalog(root):
    path = root / "catalog.json"
    return json.loads(path.read_text()) if path.exists() else {"schema_version":SCHEMA_VERSION,"seeded":False,"partitions":{}}

def preserve(dataset, rows, captured_at=None, mode="legacy", root=DURABLE, recorded_at=None):
    """Persist distinct revisions before rolling retention; repeated identical retrievals are idempotent."""
    root = Path(root)
    if mode not in ("legacy","live","backfill"):
        raise ValueError("Invalid capture mode")
    if mode != "legacy" and captured_at is None:
        raise ValueError("Receipt timestamp required for acquired data")
    receipt = stamp(captured_at) if captured_at is not None else None
    recorded = stamp(recorded_at)
    c = catalog(root)
    grouped = defaultdict(list)
    for row in rows:
        for item in normalize(dataset,row):
            grouped[item["valid_end"][:10]].append(item)
    added = 0
    for day, items in sorted(grouped.items()):
        rel = f"{dataset}/{day[:4]}/{day[5:7]}/{day}.jsonl.gz"
        path = root / rel
        if rel in c["partitions"] and (not path.exists() or sha_file(path) != c["partitions"][rel]["sha256"]):
            raise ValueError("Existing partition integrity failure: "+rel)
        old = read_rows(path)
        latest = {x["logical_key"]:x for x in old}
        changed = False
        for item in items:
            prev = latest.get(item["logical_key"])
            if prev and prev["content_id"] == item["content_id"] and (prev["first_seen_at"] or not receipt):
                continue
            record = {**item, "first_seen_at":receipt,
                      "acquisition_reference":("https://mesonet.agron.iastate.edu/cgi-bin/request/mos.py" if mode=="backfill" and dataset=="forecasts" else item["source_reference"] if receipt else None),
                      "availability_basis":"collector_receipt_upper_bound" if receipt else "unknown_legacy",
                      "capture_mode":mode, "archive_recorded_at":recorded,
                      "previous_record_id":prev["record_id"] if prev else None}
            record["record_id"] = digest(record)
            old.append(record)
            latest[item["logical_key"]] = record
            added += 1
            changed = True
        if changed:
            write_rows(path,old)
            c["partitions"][rel] = {"dataset":dataset,"valid_date":day,"records":len(old),
                                   "sha256":sha_file(path),"bytes":path.stat().st_size}
    write_json(root / "catalog.json",c)
    print(f"Durable {dataset}: {added} new revision records ({mode})",flush=True)
    return added

def seed_existing(archive=ARCHIVE, root=DURABLE):
    """Initial migration only. Legacy availability is deliberately unknown."""
    root = Path(root)
    if catalog(root)["seeded"]:
        return
    for name in DATASETS:
        path = Path(archive) / (name+".json")
        if path.exists():
            preserve(name,json.loads(path.read_text()),root=root)
    c = catalog(root)
    c["seeded"] = True
    write_json(root / "catalog.json",c)

def records(dataset, start=None, end=None, root=DURABLE):
    """Inclusive UTC valid-date query over the indexed immutable history."""
    for rel, meta in sorted(catalog(Path(root))["partitions"].items()):
        if meta["dataset"] != dataset or (start and meta["valid_date"] < start) or (end and meta["valid_date"] > end):
            continue
        yield from read_rows(Path(root)/rel)

def forecasts_as_of(dataset, deadline, start=None, end=None, root=DURABLE):
    """Latest captured eligible forecast revision; unknown historical availability is excluded."""
    cutoff = stamp(deadline)
    selected = {}
    for row in records(dataset,start,end,root):
        seen = row["first_seen_at"]
        if row["kind"] != "forecast" or not seen or seen > cutoff or row["init_time"] > cutoff:
            continue
        key = row["logical_key"]
        if key not in selected or (seen,row["archive_recorded_at"]) >= (selected[key]["first_seen_at"],selected[key]["archive_recorded_at"]):
            selected[key] = row
    return list(selected.values())

def audit(root=DURABLE):
    root = Path(root)
    c = catalog(root)
    if not c["seeded"] or not c["partitions"]:
        raise ValueError("Durable archive not initialized")
    actual = {str(p.relative_to(root)) for p in root.rglob("*.jsonl.gz")}
    if actual != set(c["partitions"]):
        raise ValueError("Catalog/partition mismatch")
    counts = defaultdict(int)
    known = defaultdict(int)
    for rel, meta in c["partitions"].items():
        path = root/rel
        rows = read_rows(path)
        if len(rows) != meta["records"] or sha_file(path) != meta["sha256"]:
            raise ValueError("Partition integrity failure: "+rel)
        ids = set()
        latest = {}
        for row in rows:
            rid = row["record_id"]
            if rid in ids or digest({k:v for k,v in row.items() if k!="record_id"}) != rid:
                raise ValueError("Revision integrity failure: "+rel)
            if row["schema_version"] != SCHEMA_VERSION or row["valid_end"][:10] != meta["valid_date"] or row["dataset"] != meta["dataset"]:
                raise ValueError("Partition schema mismatch: "+rel)
            if row["previous_record_id"] != latest.get(row["logical_key"]):
                raise ValueError("Revision chain mismatch: "+rel)
            latest[row["logical_key"]] = rid
            ids.add(rid)
            counts[row["dataset"]] += 1
            known[row["dataset"]] += int(row["first_seen_at"] is not None)
    print("Durable audit passed:",canonical({"records":dict(counts),"receipt_known":dict(known),"partitions":len(actual)}))
    return dict(counts)

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--seed",action="store_true")
    p.add_argument("--audit",action="store_true")
    args = p.parse_args()
    if args.seed: seed_existing()
    if args.audit: audit()
