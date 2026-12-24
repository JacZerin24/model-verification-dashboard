"""Validate real data separately from software deployment."""
import argparse
import json
from pathlib import Path
from datetime import datetime, timezone

root = Path(__file__).resolve().parents[1] / "public" / "data"
parser = argparse.ArgumentParser()
parser.add_argument("--offline-regression", action="store_true")
parser.add_argument("--dataset", choices=["dashboard", "qmd", "tmax", "all"], default="all")
args = parser.parse_args()
errors = []
names = ["dashboard", "qmd", "tmax"] if args.dataset == "all" else [args.dataset]
for name in names:
    p = json.loads((root / (name + ".json")).read_text())
    if not args.offline_regression:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(p["generatedAt"].replace("Z","+00:00"))).total_seconds()/3600
        if age > (8 if name == "dashboard" else 18):
            errors.append(f"{name}: stale payload ({age:.1f}h)")
    if name == "dashboard":
        expected = p["comparisonProducts"]
        if any("NAM" in cohort for leads in expected.values() for cohort in leads.values()):
            errors.append("NAM in active cohort")
        for element in ("tmp", "dpt", "wsp", "gst"):
            regional = [r for r in p["fairScores"] if r["station"] == "ALL" and r["element"] == element and r["days"] == 30]
            if not regional:
                errors.append(f"dashboard: missing regional {element} scores")
            for lead in {r["lead"] for r in regional}:
                subset = [r for r in regional if r["lead"] == lead]
                if {r["model"] for r in subset} != set(expected[element][lead]) or len({r["n"] for r in subset}) != 1:
                    errors.append(f"dashboard: unequal cohort {element} {lead}")
        feeds = p["quality"].get("sourceHealth", [])
        if len(feeds) != 28:
            errors.append("dashboard: expected 28 station/source health records")
        if not args.offline_regression:
            errors.extend(f"{f['station']} {f['source']}: {f['status']}" for f in feeds if f["status"] != "healthy")
    elif not args.offline_regression:
        q = p["quality"]
        if not p["scores"] or not q["completeVerifyingCases"]:
            errors.append(f"{name}: no verifying cases")
        if q.get("sourceHealth", {}).get("status") != "healthy":
            errors.append(f"{name}: latest expected cycle incomplete")
        if q.get("warnings"):
            errors.append(f"{name}: {len(q['warnings'])} upstream warnings")
for error in errors:
    print("DATA HEALTH:", error)
if errors:
    raise SystemExit(1)
print("Data validation passed:", ", ".join(names))
