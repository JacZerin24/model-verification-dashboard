"""One-time import of the full read-only validation artifact, not the reduced failed production preview."""
import json
import sys
from pathlib import Path
from collections import defaultdict
from datetime import timedelta
from pipeline import ROOT, ARCHIVE, dt, utcnow, write_json, STATIONS
from grid_sources import PRODUCTS
from durable import preserve, seed_existing, sha_file, audit
from grid_guidance import GRID_FILE

def recover(directory):
    if GRID_FILE.exists():
        print("Native archive already exists; no recovery needed.")
        return
    candidates=list(Path(directory).rglob("grid_forecasts.json"))
    if len(candidates)!=1:
        print("Full validation artifact unavailable; collect fresh data instead.")
        return
    path=candidates[0]
    rows=json.loads(path.read_text())
    if len(rows)!=609:
        raise ValueError("Unexpected validation artifact row count")
    keys=set();batches=defaultdict(list)
    for row in rows:
        key=(row["model"],row["station"],row["init"],row["lead"])
        if key in keys or row["model"] not in PRODUCTS or row["station"] not in STATIONS:
            raise ValueError("Unexpected artifact identity")
        keys.add(key)
        if not row.get("fieldMetadata") or not row.get("source_reference") or not row.get("received_at"):
            raise ValueError("Missing full source provenance")
        if dt(row["init"])+timedelta(hours=row["lead"])!=dt(row["valid"]):
            raise ValueError("Invalid artifact valid time")
        if dt(row["received_at"])>utcnow() or dt(row["received_at"])<dt(row["init"]):
            raise ValueError("Invalid artifact receipt time")
        batches[row["received_at"]].append(row)
    seed_existing()
    for received,batch in sorted(batches.items()):
        live=[r for r in batch if dt(r["valid"])>dt(received)]
        past=[r for r in batch if dt(r["valid"])<=dt(received)]
        if live: preserve("grid_forecasts",live,received,"live")
        if past: preserve("grid_forecasts",past,received,"backfill")
    audit()
    write_json(GRID_FILE,rows)
    write_json(ROOT/"diagnostics"/"grid-recovery.json",{
        "source_run":51641957509,"artifact_id":17792860069,
        "source_sha256":sha_file(path),"rows":len(rows),
        "note":"Full read-only validation archive with original receipt times. Failed production preview lacked full field/member provenance and was not imported."})
    print(f"Recovered {len(rows)} actual forecast rows from validation artifact.")

if __name__=="__main__":
    recover(sys.argv[1])
