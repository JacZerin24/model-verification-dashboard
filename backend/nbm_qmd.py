#!/usr/bin/env python3
"""Archive and verify actual NBM QMD percentile GRIB2 point forecasts.

Uses anonymous NOAA AWS .idx inventories + HTTP GRIB2 byte ranges. No synthetic
percentiles and no distribution approximations from text-card standard deviations.
Requires pip package eccodes. Initial scope: CONUS 00/06/12/18Z, f012/f024/f036/f048,
2-m temperature and dewpoint, P10/P25/P50/P75/P90, seven LIX stations.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pipeline import ARCHIVE, ROOT, STATIONS, closest_observation, dt, iso, read_archive, utcnow, write_json
from durable import seed_existing, preserve
from verification_store import quantile_case, write_cases

AWS = "https://noaa-nbm-grib2-pds.s3.amazonaws.com"
OUTPUT = ROOT / "public" / "data" / "qmd.json"
ARCHIVE_FILE = ARCHIVE / "qmd_forecasts.json"
PERCENTILES = (10, 25, 50, 75, 90)
LEADS = (12, 24, 36, 48)
VARIABLES = {"tmp": "TMP", "dpt": "DPT"}
LABELS = {"tmp": "Temperature", "dpt": "Dew point"}
UTC = timezone.utc
_NEAREST_CACHE = {}  # grid fingerprint, station -> index, point lat/lon, distance


def source_url(cycle: datetime, lead: int):
    date = cycle.strftime("%Y%m%d")
    hour = cycle.strftime("%H")
    return f"{AWS}/blend.{date}/{hour}/qmd/blend.t{hour}z.qmd.f{lead:03d}.co.grib2"


def get(url, start=None, stop=None, tries=3):
    last = None
    for attempt in range(tries):
        headers = {"User-Agent": "model-verification-dashboard/0.2 (+github.com/JacZerin24/model-verification-dashboard)"}
        if start is not None:
            headers["Range"] = f"bytes={start}-{stop}"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=55) as res:
                if start is not None and res.status != 206:
                    raise ValueError(f"Expected HTTP 206 for byte range, received {res.status}")
                data = res.read()
            if start is not None and len(data) != stop - start + 1:
                raise ValueError(f"Unexpected GRIB byte range size: {len(data)}")
            return data
        except (OSError, ValueError) as exc:
            last = exc
            if isinstance(exc, urllib.error.HTTPError) and exc.code in (403, 404):
                break
            if attempt < tries - 1:
                time.sleep(2 ** attempt)
    raise RuntimeError(f"{url}: {last}")


def parse_index(text):
    """Parse wgrib2 .idx inventory; uses adjacent byte offsets for exact ranges."""
    entries = []
    for line in text.splitlines():
        match = re.match(r"^\d+:(\d+):(.+)$", line.strip())
        if match:
            entries.append((int(match.group(1)), match.group(2)))
    if any(b <= a for (a, _), (b, _) in zip(entries, entries[1:])):
        raise ValueError("GRIB index offsets not strictly increasing")
    return [(description, start, next_start - 1)
            for (start, description), (next_start, _) in zip(entries, entries[1:])]


def select_index(index):
    selected = {}
    for description, start, end in index:
        # Ignore max/min temperature percentile accumulation fields.
        if re.search(r"\b(?:max|min)(?:-|(?:imum)?\b)", description.lower()):
            continue
        for element, grib_name in VARIABLES.items():
            if not re.search(rf":{grib_name}:2 m above ground:", ":" + description):
                continue
            for percentile in PERCENTILES:
                if re.search(rf"(?<!\d){percentile}% level(?!\d)", description):
                    key = (element, percentile)
                    if key in selected:
                        raise ValueError(f"Duplicate GRIB percentile field {key}")
                    selected[key] = (start, end, description)
    return selected


def decode_points(message, element, percentile, cycle, lead, stations, temporal_max=False):
    import eccodes

    if not message.startswith(b"GRIB"):
        raise ValueError("Selected message doesn't start with GRIB")
    gid = eccodes.codes_new_from_message(message)
    try:
        short_name = str(eccodes.codes_get(gid, "shortName")).upper()
        # ecCodes normalizes GRIB2 2-m dewpoint as '2d'/'2D', whereas
        # the NBM wgrib2 inventory labels the same physical field 'DPT'.
        permitted = ({"TMP", "2T", "MX2T", "MAX_2T", "TMAX"} if temporal_max else {"TMP", "2T"}) if element == "tmp" else {"DPT", "2D"}
        if short_name not in permitted:
            raise ValueError(f"Expected {sorted(permitted)}, got {short_name}")
        if temporal_max:
            # A Tmax percentile must encode an 18-hour statistical MAX interval.
            # Reject ordinary 2-m temperatures and all other accumulation periods.
            start = int(eccodes.codes_get_long(gid, "startStep"))
            end = int(eccodes.codes_get_long(gid, "endStep"))
            if end - start != 18 or end != lead:
                raise ValueError(f"Expected 18h maximum ending f{lead}, got {start}-{end}")
            statistical_type = int(eccodes.codes_get_long(gid, "typeOfStatisticalProcessing"))
            if statistical_type != 2:
                raise ValueError(f"Not a maximum statistical field: type {statistical_type}")
        # Validate GRIB product template percentile metadata rather than relying on
        # inventory text alone. Some encodings provide scaled value in 'percentileValue'.
        try:
            encoded_percentile = int(eccodes.codes_get_long(gid, "percentileValue"))
        except (ValueError, RuntimeError) as exc:
            raise ValueError("Percentile metadata is absent from GRIB") from exc
        if encoded_percentile != percentile:
            raise ValueError(f"Expected P{percentile}, decoded P{encoded_percentile}")
        try:
            level = int(eccodes.codes_get_long(gid, "level"))
            if level != 2:
                raise ValueError(f"Unexpected height above ground: {level}")
        except KeyError:
            raise ValueError("GRIB height metadata unavailable")
        out = []
        # All CONUS QMD quantile messages use the same grid. ecCodes nearest
        # searches are expensive; cache grid cell indexes and use constant-time
        # element reads for subsequent percentiles, cycles and lead times.
        grid_key = (
            eccodes.codes_get_long(gid, "numberOfPoints"),
            eccodes.codes_get_long(gid, "gridDefinitionTemplateNumber"),
            eccodes.codes_get_long(gid, "Ni") if eccodes.codes_is_defined(gid, "Ni") else -1,
            eccodes.codes_get_long(gid, "Nj") if eccodes.codes_is_defined(gid, "Nj") else -1,
        )
        grib_metadata = {}
        for key in ("centre","subCentre","generatingProcessIdentifier","productionStatusOfProcessedData","tablesVersion","localTablesVersion"):
            try:
                if eccodes.codes_is_defined(gid,key):
                    grib_metadata[key] = str(eccodes.codes_get(gid,key))
            except (ValueError,RuntimeError):
                pass
        for station, meta in stations.items():
            cache_key = (grid_key, station)
            if cache_key not in _NEAREST_CACHE:
                point = eccodes.codes_grib_find_nearest(gid, meta["lat"], meta["lon"])[0]
                if isinstance(point, dict):
                    index, distance = int(point["index"]), float(point["distance"])
                else:
                    index, distance = int(point[4]), float(point[3])
                _NEAREST_CACHE[cache_key] = (index, distance)
            index, distance = _NEAREST_CACHE[cache_key]
            value = float(eccodes.codes_get_double_element(gid, "values", index))
            if not math.isfinite(value) or distance > 30:
                continue
            fahrenheit = (value - 273.15) * 9 / 5 + 32
            if not -110 <= fahrenheit <= 145:
                continue
            out.append({
                "station": station, "element": element, "percentile": percentile,
                "init": iso(cycle), "valid": iso(cycle + timedelta(hours=lead)),
                "lead": lead, "value": round(fahrenheit, 2),
                "gridDistanceKm": round(distance, 2),
                "source": "NOAA NBM QMD CONUS",
                "gribMetadata": grib_metadata,
            })
        return out
    finally:
        eccodes.codes_release(gid)


def fetch_cycle(cycle, lead, stations):
    url = source_url(cycle, lead)
    inventory = parse_index(get(url + ".idx").decode("utf-8"))
    selections = select_index(inventory)
    required = {(element, p) for element in VARIABLES for p in PERCENTILES}
    missing = required - set(selections)
    if missing:
        raise ValueError(f"QMD fields missing for f{lead:03d}: {sorted(missing)}")
    values = []
    for (element, percentile), (start, end, description) in sorted(selections.items()):
        message = get(url, start, end)
        values.extend(decode_points(message, element, percentile, cycle, lead, stations))
    return values


def quantile_loss(predicted, observed, q):
    """Pinball loss; correct orientation for an observation below the quantile."""
    error = observed - predicted
    return max(q * error, (q - 1) * error)


def interval_score(lower, upper, observed, alpha):
    """Proper interval score (lower is better); nominal coverage 1-alpha."""
    return (upper - lower) + 2 / alpha * max(lower - observed, 0) + 2 / alpha * max(observed - upper, 0)


def weighted_interval_score(quantiles, observed):
    """Five-quantile WIS using two central intervals and median."""
    q = quantiles
    return (0.5 * abs(q[50] - observed)
            + 0.1 * interval_score(q[10], q[90], observed, 0.2)
            + 0.25 * interval_score(q[25], q[75], observed, 0.5)) / 2.5



def attach_same_cycle_guidance(cases, forecasts):
    """Attach archived station guidance only for the identical model cycle,
    valid time and lead as each verified QMD point.

    Do not compare GFS/NAM MOS to raw deterministic GFS/NAM. Never mix model
    initialization times or apply nearest-valid interpolation. Missing values
    stay missing, so plotted lines cannot imply fictitious forecasts.
    """
    index = {}
    models = ("NBS", "NBE", "GFS", "NAM")
    for item in forecasts:
        model = item.get("model")
        if model not in models:
            continue
        key = (item.get("station"), item.get("init"), item.get("valid"),
               model)
        # Original vintages are unique in the main archive. Explicitly
        # preserve first non-missing values if a duplicate has nulls.
        previous = index.get(key, {})
        index[key] = {**previous, **{
            element: item[element] for element in ("tmp", "dpt")
            if item.get(element) is not None
        }}
    counts = {model: 0 for model in models}
    enriched = []
    for row in cases:
        guidance = {}
        for model in models:
            key = (row["station"], row["init"], row["valid"], model)
            value = index.get(key, {}).get(row["element"])
            if value is not None:
                guidance[model] = round(float(value), 2)
                counts[model] += 1
        enriched.append({**row, "guidance": guidance})
    return enriched, counts


def verify(records, observations, now, case_limit=2500, tolerance_seconds=2400):
    obs = defaultdict(list)
    for x in observations:
        obs[x["station"]].append(x)
    for group in obs.values():
        group.sort(key=lambda r: r["valid"])
    cases = defaultdict(dict)
    for f in records:
        if f["valid"] > iso(now - timedelta(minutes=10)) or f["valid"] < iso(now - timedelta(days=30)):
            continue
        key = (f["station"], f["element"], f["valid"], f["init"], f["lead"])
        cases[key][f["percentile"]] = f["value"]
    group_stats = defaultdict(list)
    matched_cases = 0
    case_details = []
    for (station, element, valid, init, lead), q in cases.items():
        if set(PERCENTILES) != set(q):
            continue
        if not all(q[a] <= q[b] for a,b in zip(PERCENTILES, PERCENTILES[1:])):
            continue
        verifying = closest_observation(obs[station], valid, element, tolerance_seconds=tolerance_seconds)
        if verifying is None:
            continue
        y = verifying[element]
        matched_cases += 1
        absolute_errors = {p: abs(q[p] - y) for p in PERCENTILES}
        smallest_error = min(absolute_errors.values())
        # Share wins between tied values; ties are common in rounded percentiles.
        closest = [p for p in PERCENTILES
                   if math.isclose(absolute_errors[p], smallest_error,
                                   rel_tol=0, abs_tol=1e-8)]
        case_details.append({
            "station": station, "element": element, "valid": valid,
            "init": init, "lead": lead, "observed": round(y, 2),
            "observedAt": verifying["valid"],
            "forecast": {str(p): round(q[p], 2) for p in PERCENTILES},
            "absoluteErrors": {str(p): round(absolute_errors[p], 2) for p in PERCENTILES},
            "closest": closest,
        })
        metrics = {
            "p50AbsError": abs(q[50] - y),
            "p50Bias": q[50] - y,
            "p10Below": float(y <= q[10]), "p25Below": float(y <= q[25]),
            "p50Below": float(y <= q[50]), "p75Below": float(y <= q[75]),
            "p90Below": float(y <= q[90]),
            "coverage80": float(q[10] <= y <= q[90]),
            "coverage50": float(q[25] <= y <= q[75]),
            "width80": q[90] - q[10],
            "wis": weighted_interval_score(q, y),
        }
        for p in PERCENTILES:
            metrics[f"pinball{p}"] = quantile_loss(q[p], y, p/100)
            metrics[f"absError{p}"] = absolute_errors[p]
            metrics[f"bias{p}"] = q[p] - y
            metrics[f"closestCredit{p}"] = 1.0 / len(closest) if p in closest else 0.0
        for days in (7, 30):
            if dt(valid) >= now - timedelta(days=days):
                for station_key in (station, "ALL"):
                    group_stats[(station_key, element, lead, days)].append(metrics)
    scored = []
    for (station, element, lead, days), items in group_stats.items():
        n = len(items)
        mean = lambda key: round(sum(x[key] for x in items)/n, 3)
        entry = {"station": station, "element": element, "lead": lead, "days": days, "n": n,
                 "p50MAE": mean("p50AbsError"), "p50Bias": mean("p50Bias"),
                 "wis": mean("wis"), "interval80Width": mean("width80")}
        for key in ("coverage80", "coverage50", "p10Below", "p25Below", "p50Below", "p75Below", "p90Below"):
            entry[key] = round(100 * mean(key), 1)
        ranking = []
        for p in PERCENTILES:
            entry[f"pinball{p}"] = mean(f"pinball{p}")
            ranking.append({
                "percentile": p,
                "mae": mean(f"absError{p}"),
                "bias": mean(f"bias{p}"),
                "closestPct": round(100 * mean(f"closestCredit{p}"), 1),
            })
        ranking.sort(key=lambda r: (r["mae"], r["percentile"]))
        entry["closestRanking"] = ranking
        entry["closestByMAE"] = ranking[0]["percentile"]
        entry["closestMostOften"] = min(
            ranking, key=lambda r: (-r["closestPct"], r["mae"]))["percentile"]
        scored.append(entry)
    scored.sort(key=lambda x: (x["station"], x["element"], x["lead"], x["days"]))
    case_details.sort(key=lambda case: (case["valid"], case["station"],
                                         case["element"], case["lead"]), reverse=True)
    return scored, matched_cases, case_details if case_limit is None else case_details[:case_limit]


def available_qmd_cycles(now, days):
    """List issued QMD 00/06/12/18Z cycles after conservative 9h latency."""
    eligible = now - timedelta(hours=9)
    newest_day = eligible.replace(hour=0, minute=0, second=0, microsecond=0)
    return [
        newest_day - timedelta(days=age) + timedelta(hours=hour)
        for age in range(days)
        for hour in (0, 6, 12, 18)
        if newest_day - timedelta(days=age) + timedelta(hours=hour) <= eligible
    ]


def quantile_source_health(archive, expected_cycle, leads, elements, stations):
    expected = {(s,e,l,q) for s in stations for e in elements for l in leads for q in PERCENTILES}
    actual = {(r["station"],r["element"],r["lead"],r["percentile"]) for r in archive
              if r["init"] == iso(expected_cycle)}
    count = len(expected & actual)
    return {"expectedCycle": iso(expected_cycle), "expectedValues": len(expected),
            "availableValues": count, "status": "healthy" if count == len(expected) else "degraded" if count else "missing",
            "latestCycle": max((r["init"] for r in archive), default=None)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=2, help="How many recent UTC dates of 00/06/12/18Z QMD to attempt")
    parser.add_argument("--no-network", action="store_true")
    parser.add_argument("--max-stations", type=int, default=7)
    args = parser.parse_args()
    if not 1 <= args.days <= 30:
        parser.error("--days must be between 1 and 30")
    now = utcnow()
    seed_existing()
    previous = json.loads(ARCHIVE_FILE.read_text()) if ARCHIVE_FILE.exists() else []
    records = {tuple(row[key] for key in ("station","element","percentile","init","lead")):row
               for row in previous if row.get("valid","") >= iso(now-timedelta(days=35))}
    warnings = []
    if not args.no_network:
        # CONUS QMD issues at 00/06/12/18 UTC; allow publication latency.
        for cycle in available_qmd_cycles(now, args.days):
            for lead in LEADS:
                known = {(r["station"],r["element"],r["percentile"])
                         for r in records.values() if r["init"] == iso(cycle) and r["lead"]==lead}
                expected = {(station,element,p) for station in list(STATIONS)[:args.max_stations]
                            for element in VARIABLES for p in PERCENTILES}
                if expected <= known:
                    continue
                try:
                    print(f"QMD {cycle.isoformat()} f{lead:03d}: fetching source inventory",flush=True)
                    subset=fetch_cycle(cycle,lead,dict(list(STATIONS.items())[:args.max_stations]))
                    if not subset:
                        raise ValueError("No valid station samples decoded")
                    preserve("qmd_forecasts", subset, utcnow(), "backfill" if cycle < now-timedelta(hours=24) else "live")
                    for row in subset:
                        records[tuple(row[key] for key in ("station","element","percentile","init","lead"))]=row
                    print(f"Saved {len(subset)} percentile station values",flush=True)
                except Exception as error:
                    warning=f"{iso(cycle)} f{lead:03d}: {type(error).__name__}: {str(error)[:180]}"
                    warnings.append(warning)
                    print("WARNING "+warning,flush=True)
    archive=sorted(records.values(),key=lambda r:(r["init"],r["lead"],r["station"],r["element"],r["percentile"]))
    observations=read_archive("observations.json")
    scores, matched, full_cases=verify(archive,observations,now,case_limit=None)
    case_details=full_cases[:2500]
    # Archive MOS guidance is only overlaid when its original run matches
    # the exact QMD initialization and valid time. Never borrow a newer run.
    case_details, guidance_counts = attach_same_cycle_guidance(
        case_details, read_archive("forecasts.json"))
    write_json(ARCHIVE_FILE,archive)
    research=write_cases("qmd", [quantile_case(c,"qmd") for c in full_cases], now, [ARCHIVE_FILE, ARCHIVE/"observations.json"], matched)
    write_json(OUTPUT,{
        "researchDataset":{"schemaVersion":1,"caseCount":research["case_count"],"method":research["method"]},
        "generatedAt":iso(now),
        "source":"NOAA AWS NBM QMD CONUS GRIB2 / nearest gridpoint",
        "dataStatus":"verified" if scores else ("collecting" if archive else "unavailable"),
        "elements":[{"id":k,"label":v,"unit":"°F"} for k,v in LABELS.items()],
        "percentiles":list(PERCENTILES),"leads":list(LEADS),
        "stations":[{"id":key,"name":meta["name"]} for key,meta in STATIONS.items()],
        "scores":scores,
        "recentCases":case_details,
        "timeseries":case_details,
        "guidanceLabels":{"NBS":"NBM Short","NBE":"NBM Extended",
                          "GFS":"GFS MOS","NAM":"NAM MOS"},
        "guidanceMatching":"same-station-exact-init-valid-time",
        "verificationType":"instantaneous-2m-temperature-dewpoint-not-daily-maximum",
        "quality":{"archivedQuantilePoints":len(archive),"completeVerifyingCases":matched,
                   "observationToleranceMinutes":40,
                   "sameCycleGuidanceValues":guidance_counts,
                   "sourceHealth":quantile_source_health(archive, max(available_qmd_cycles(now, 1)), LEADS, VARIABLES, list(STATIONS)[:args.max_stations]),
                   "warnings":warnings,"sourceCycles":"00/06/12/18Z","spatialMethod":"nearest grid point"},
    })
    print(f"QMD status: {len(archive)} quantile values; {matched} verifying cases; {len(warnings)} warnings",flush=True)


if __name__=="__main__":
    main()
