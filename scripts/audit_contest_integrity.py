#!/usr/bin/env python3
"""Audit source, current-precinct, and district contest integrity invariants."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
from aggregate_contests_to_vtd20_crosswalks import POST_2024_PLAN_COUNTIES, norm  # noqa: E402


FIELDS = ("dem_votes", "rep_votes", "other_votes", "total_votes")
COMPONENT_FIELDS = FIELDS[:3]


def totals(rows: list[dict], precinct: bool) -> dict[str, int]:
    selected = [row for row in rows if (" - " in str(row.get("county") or "")) == precinct]
    return {field: sum(int(row.get(field) or 0) for row in selected) for field in FIELDS}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--district-root", default="data/district_contests")
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    district_root = REPO_ROOT / args.district_root
    base_dir = REPO_ROOT / "data/contests"
    current_dir = REPO_ROOT / "data/contests_2025_crosswalked"
    base_manifest = json.loads((base_dir / "manifest.json").read_text(encoding="utf-8"))
    current_manifest = json.loads((current_dir / "manifest.json").read_text(encoding="utf-8"))
    source_report = json.loads((base_dir / "source_integrity.json").read_text(encoding="utf-8"))
    district_report = json.loads((district_root / "current_geojson_qa.json").read_text(encoding="utf-8"))
    district_crosswalk = json.loads((REPO_ROOT / "data/crosswalk/current_precinct_to_district_weights.json").read_text(encoding="utf-8"))
    precincts = json.loads((REPO_ROOT / "data/Voting_Precincts.geojson").read_text(encoding="utf-8"))

    current_keys = set()
    for feature in precincts.get("features") or []:
        props = (feature or {}).get("properties") or {}
        county = str(props.get("county_nam") or "").strip()
        for value in (
            props.get("precinct_norm"),
            props.get("precinct_display_name"),
            f"{county} - {str(props.get('precinct_full_name') or '').strip()}",
            f"{county} - {str(props.get('prec_id') or '').strip()}",
        ):
            key = norm(value)
            if key:
                current_keys.add(key)

    source_by_contest = {
        (int(row["year"]), str(row["contest_type"])): row
        for row in source_report.get("contests") or []
    }
    current_entries = {entry["file"]: entry for entry in current_manifest.get("files") or []}
    errors = []
    warnings = []
    contests = []
    for entry in base_manifest.get("files") or []:
        file_name = entry["file"]
        base = json.loads((base_dir / file_name).read_text(encoding="utf-8"))
        current = json.loads((current_dir / file_name).read_text(encoding="utf-8"))
        base_rows = base.get("rows") or []
        current_rows = current.get("rows") or []
        duplicate_base = len(base_rows) - len({str(row.get("county") or "") for row in base_rows})
        duplicate_current = len(current_rows) - len({str(row.get("county") or "") for row in current_rows})
        calculation_errors = sum(
            int(row.get("total_votes") or 0)
            != int(row.get("dem_votes") or 0) + int(row.get("rep_votes") or 0) + int(row.get("other_votes") or 0)
            for row in base_rows + current_rows
        )
        base_county = totals(base_rows, False)
        base_precinct = totals(base_rows, True)
        current_county = totals(current_rows, False)
        current_precinct = totals(current_rows, True)
        conservation = {
            field: current_precinct[field] - base_precinct[field]
            for field in FIELDS
        }
        source = source_by_contest.get((int(entry["year"]), str(entry["contest_type"]))) or {}
        source_delta = {
            "county_votes": base_county["total_votes"] - int(source.get("county_votes") or 0),
            "geographic_precinct_votes": base_precinct["total_votes"] - int(source.get("geographic_precinct_votes") or 0),
        }
        unmatched = [
            row for row in current_rows
            if " - " in str(row.get("county") or "") and norm(row.get("county")) not in current_keys
        ]
        exact_2024_drifts = []
        if int(entry["year"]) == 2024:
            current_by_norm = {
                norm(row.get("county")): row
                for row in current_rows
                if " - " in str(row.get("county") or "")
            }
            for row in base_rows:
                source_key = str(row.get("county") or "")
                source_norm = norm(source_key)
                county_norm = norm(source_key.split(" - ", 1)[0])
                if (
                    " - " not in source_key
                    or county_norm in POST_2024_PLAN_COUNTIES
                    or source_norm not in current_keys
                    or source_norm not in current_by_norm
                ):
                    continue
                target = current_by_norm[source_norm]
                if any(int(row.get(field) or 0) != int(target.get(field) or 0) for field in FIELDS):
                    exact_2024_drifts.append(source_key)
        record = {
            "year": entry["year"],
            "contest_type": entry["contest_type"],
            "file": file_name,
            "base_rows": len(base_rows),
            "current_rows": len(current_rows),
            "duplicate_base_keys": duplicate_base,
            "duplicate_current_keys": duplicate_current,
            "calculation_errors": calculation_errors,
            "source_delta": source_delta,
            "current_crosswalk_conservation_delta": conservation,
            "unmatched_current_precinct_rows": len(unmatched),
            "unmatched_current_precinct_votes": sum(int(row.get("total_votes") or 0) for row in unmatched),
            "source_exact_2024_vote_drifts": len(exact_2024_drifts),
        }
        contests.append(record)
        if file_name not in current_entries:
            errors.append(f"missing current manifest entry: {file_name}")
        if (
            duplicate_base
            or duplicate_current
            or calculation_errors
            or any(source_delta.values())
            or any(conservation.values())
            or exact_2024_drifts
        ):
            errors.append(f"contest integrity failure: {file_name}")
        if unmatched:
            warnings.append(f"{file_name}: {len(unmatched)} unmatched current rows / {record['unmatched_current_precinct_votes']} votes")

    crosswalk_scopes = []
    precinct_count = int(district_crosswalk.get("meta", {}).get("precinct_count") or 0)
    for scope, data in (district_crosswalk.get("scopes") or {}).items():
        bad_weight_sums = sum(abs(sum(float(v) for v in shares.values()) - 1.0) > 1e-9 for shares in data.get("weights", {}).values())
        record = {
            "scope": scope,
            "precincts_mapped": int(data.get("precincts_mapped") or 0),
            "precincts_unmapped": int(data.get("precincts_unmapped") or 0),
            "bad_weight_sums": bad_weight_sums,
        }
        crosswalk_scopes.append(record)
        if record["precincts_mapped"] != precinct_count or record["precincts_unmapped"] or bad_weight_sums:
            errors.append(f"district crosswalk integrity failure: {scope}")

    district_files = district_report.get("files") or []
    district_conservation_failures = sum(any(int(v) for v in row.get("conservation_delta", {}).values()) for row in district_files)
    if district_conservation_failures:
        errors.append(f"district conservation failures: {district_conservation_failures}")
    district_statewide_total_failures = 0
    district_statewide_total_checks = 0
    county_total_cache = {}
    county_rows_cache = {}
    district_component_failures = 0
    district_component_checks = 0
    component_catalog_path = district_root / "mixed_county_components.json"
    component_plans = (json.loads(component_catalog_path.read_text(encoding="utf-8")).get("plans") or {}
                       if component_catalog_path.exists() else {})
    for record in district_files if str(district_report.get("assignment_method") or "").startswith("nc_county_constrained") else []:
        district_statewide_total_checks += 1
        contest_key = (str(record.get("contest_type") or ""), int(record.get("year") or 0))
        if contest_key not in county_total_cache:
            contest_path = current_dir / f"{contest_key[0]}_{contest_key[1]}.json"
            contest_rows = json.loads(contest_path.read_text(encoding="utf-8")).get("rows") or []
            county_total_cache[contest_key] = totals(contest_rows, False)
            county_rows_cache[contest_key] = {
                str(row.get("county") or "").strip().upper(): row for row in contest_rows
                if " - " not in str(row.get("county") or "")
            }
        filename = str(record.get("file") or "")
        if filename.endswith("_2022_lines.json"):
            district_path = district_root / "state_house_2022_lines" / filename
        elif filename.endswith("_2024_lines.json"):
            district_path = district_root / "state_house_2024_lines" / filename
        else:
            district_path = district_root / filename
        district_payload = json.loads(district_path.read_text(encoding="utf-8"))
        results = (district_payload.get("general") or {}).get("results") or {}
        actual = {field: sum(int(row.get(field) or 0) for row in results.values()) for field in FIELDS}
        expected = county_total_cache[contest_key]
        if any(actual[field] != expected[field] for field in FIELDS):
            district_statewide_total_failures += 1
        district_component_checks += 1
        meta = district_payload.get("meta") or {}
        exact = meta.get("whole_county_vote_components") or {}
        split = meta.get("split_county_vote_components") or {}
        plan = component_plans.get(str(record.get("scope") or "")) or {}
        expected_exact = {}
        for county, district in (plan.get("whole_county_destinations") or {}).items():
            row = county_rows_cache[contest_key].get(county)
            if row:
                bucket = expected_exact.setdefault(district, {field: 0 for field in COMPONENT_FIELDS})
                for field in COMPONENT_FIELDS:
                    bucket[field] += int(row.get(field) or 0)
        components_valid = bool(plan) and exact == expected_exact and set(split) == set(results)
        for district, result in results.items():
            components_valid &= all(
                int(exact.get(district, {}).get(field, 0)) + int(split.get(district, {}).get(field, 0))
                == int(result.get(field) or 0) for field in COMPONENT_FIELDS
            )
            components_valid &= sum(int(result.get(field) or 0) for field in COMPONENT_FIELDS) == int(result.get("total_votes") or 0)
        if not components_valid:
            district_component_failures += 1
    if district_statewide_total_failures:
        errors.append(f"district statewide totals differ from official county rows: {district_statewide_total_failures}")
    if district_component_failures:
        errors.append(f"district whole/split component failures: {district_component_failures}")
    ballot_aggregation_checks = 0
    ballot_aggregation_failures = 0
    if args.district_root == "data/district_contests":
        statewide_2026 = {e["contest_type"] for e in base_manifest["files"] if e["year"] == 2026}
        for scope, directory, manifest_name, expected_count in (
            ("congressional", district_root, "manifest.json", 7),
            ("state_house", district_root / "state_house_2024_lines", "manifest_2024_lines.json", 124),
        ):
            entries = json.loads((directory / manifest_name).read_text(encoding="utf-8"))["files"]
            statewide_entries = {e["contest_type"]: e for e in entries
                                 if e["year"] == 2026 and e.get("scope") == scope and e["contest_type"] in statewide_2026}
            if set(statewide_entries) != statewide_2026:
                errors.append(f"Missing 2026 statewide ballot aggregations for {scope}")
            for contest, entry in statewide_entries.items():
                ballot_aggregation_checks += 1
                source = json.loads((base_dir / f"{contest}_2026.json").read_text(encoding="utf-8"))
                expected = totals(source["rows"], False)
                payload = json.loads((directory / entry["file"]).read_text(encoding="utf-8"))
                results = payload["general"]["results"]
                actual = {field: sum(row[field] for row in results.values()) for field in FIELDS}
                if (set(results) != {str(n) for n in range(1, expected_count + 1)} or actual != expected
                        or payload["meta"].get("assignment_method") != "2026_district_contest_ballot_vote_shares"
                        or any(payload["meta"].get("conservation_delta", {}).values())):
                    ballot_aggregation_failures += 1
                    errors.append(f"2026 ballot aggregation failed: {scope} {contest}")
    snapshot_calibrations = [row for row in district_files if row.get("calibration_target_file")]
    snapshot_comparisons = [row for row in district_files if row.get("snapshot_comparison_target_file")]
    skipped_snapshot_calibrations = [
        row for row in snapshot_comparisons
        if str(row.get("snapshot_calibration_status") or "").startswith("comparison_only")
    ]
    expected_snapshot_comparisons = int(district_report.get("snapshot_comparisons_expected") or 0)
    expected_snapshot_calibrations = int(district_report.get("snapshot_calibrations_expected") or 0)
    snapshot_calibration_failures = sum(
        int(row.get("calibration_districts") or 0) != int(row.get("calibration_expected_districts") or 0)
        or float(row.get("calibration_max_abs_share_delta_pp") or 0) > float(row.get("calibration_tolerance_pp") or 0)
        or any(int(v) for v in (row.get("calibration_conservation_delta") or {}).values())
        for row in snapshot_calibrations
    )
    if len(snapshot_calibrations) != expected_snapshot_calibrations:
        errors.append(
            f"expected {expected_snapshot_calibrations} district snapshot calibrations, found {len(snapshot_calibrations)}"
        )
    if len(snapshot_comparisons) != expected_snapshot_comparisons:
        errors.append(
            f"expected {expected_snapshot_comparisons} district snapshot comparisons, found {len(snapshot_comparisons)}"
        )
    if snapshot_calibration_failures:
        errors.append(f"snapshot calibration failures: {snapshot_calibration_failures}")
    report = {
        "summary": {
            "source_files": len(source_report.get("sources") or []),
            "contest_files": len(contests),
            "district_files": len(district_files),
            "district_crosswalk_scopes": len(crosswalk_scopes),
            "errors": len(errors),
            "warnings": len(warnings),
            "district_conservation_failures": district_conservation_failures,
            "district_statewide_total_failures": district_statewide_total_failures,
            "district_statewide_total_checks": district_statewide_total_checks,
            "district_component_checks": district_component_checks,
            "district_component_failures": district_component_failures,
            "ballot_aggregation_checks": ballot_aggregation_checks,
            "ballot_aggregation_failures": ballot_aggregation_failures,
            "snapshot_calibrations": len(snapshot_calibrations),
            "snapshot_calibration_failures": snapshot_calibration_failures,
            "snapshot_comparisons": len(snapshot_comparisons),
            "snapshot_calibrations_skipped": len(skipped_snapshot_calibrations),
        },
        "errors": errors,
        "warnings": warnings,
        "district_crosswalks": crosswalk_scopes,
        "contests": contests,
    }
    out_path = REPO_ROOT / args.out if args.out else (
        district_root / "contest_integrity_report.json" if args.district_root != "data/district_contests"
        else REPO_ROOT / "data/contest_integrity_report.json"
    )
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
