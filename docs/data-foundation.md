# Phase 2 data foundation

The public dashboard still consumes the existing small rolling JSON files. The research layer is separate and never prunes by age.

## Archive schema v1

Each gzip JSON Lines partition is keyed by source dataset and UTC valid date:
`data/durable/<dataset>/YYYY/MM/YYYY-MM-DD.jsonl.gz`. The catalog lists every partition, size, record count and SHA-256. A normalized row represents one station, element, product, forecast vintage, statistic and optional percentile. Units are degF and kt. Instantaneous valid start/end are equal; 18h maximum and METAR 6h reports retain their distinct temporal support. The METAR remark interval is approximate.

Fields:
- logical_key: stable identity across revisions; content_id: hash of normalized scientific payload; record_id and previous_record_id: append-only revision chain.
- kind, dataset, product, source, station, element, unit, statistic, percentile, value, source_reference and source_metadata.
- init_time is the original model cycle. issued_at is the actual source publication timestamp only if reported; currently unknown.
- first_seen_at is the time this collector had received the values (a conservative availability upper bound), not the upstream publication timestamp. availability_basis and capture_mode distinguish observed receipt, backfill and legacy migration. Unknown legacy availability remains null; it is never inferred from initialization.
- valid_start, valid_end, lead_hours, model_version and model_version_status. Upstream version is unknown until authoritative metadata is available; the schema version is not an NWP model version.
- qc_flags: retains suspect reported values in the research archive without using flagged observations in verification.

`python backend/durable.py --seed --audit` migrates the six existing archives (including retired NAM MOS) and checks all partition hashes, counts and revision chains. New collection is preserved before rolling retention. Identical repeated payloads are deduplicated; changes and newly observed availability evidence append a revision. Forecasts retrieved after verification remain archived but are not eligible for a prior decision deadline.

The Python API `records(dataset,start,end)` queries inclusive valid-date partitions; `forecasts_as_of(dataset,deadline,start,end)` selects latest revisions with documented receipt and initialization at/before the deadline. It excludes unknown availability rather than claiming a historical operational reconstruction. Source provenance for IEM historical retrieval is represented by capture_mode; GRIB2 records retain the exact object URL and grid distance.

Storage starts in Git-backed daily gzip partitions (no extra cloud account). It is durable across rolling file expiry and runners but is not an independent backup. Track repository growth and migrate to versioned object storage/Parquet and external backup before adding large grids or national coverage. Do not commit raw GRIB grids. Initial seed cannot reconstruct expired history not present in the six current archives.

## Verification datasets

`data/verification/{deterministic,qmd,tmax}/latest.jsonl.gz` contains full case rows, not the 2,500-row browser preview. Each manifest has exact input file hashes, method version, case count, unique observed windows, and output checksum. Prior snapshots remain in Git history. Cases can be regenerated from the corresponding rolling inputs and code revision. These are retrospective original-vintage datasets, not prospective as-of datasets; do not use them as proof that all guidance was available before a decision.

Deterministic rows contain the fixed cohort's exact selected initializations and predictions, one common observation, and lead bin. QMD rows preserve all five quantiles at a fixed cycle/lead. Tmax rows retain the exact 18h forecast window and three actual METAR report timestamps, never an instantaneous or official CLI maximum. Matching uses the nearest eligible observation throughout the full ±40-minute window, ties favor earlier observations, and excludes invalid/suspect element values. Tmax uses an exact derived window match and each six-hour component must pass QC. No interpolation. Forecast values are not altered by observation QC.

Initial conservative QC bounds and two-degree/two-knot cross-field tolerances are engineering choices; review against local ASOS sensor practices. Gust verification remains exploratory because reporting semantics differ. Model version/true publication time require upstream metadata or a validated version registry; this phase deliberately does not invent them.
