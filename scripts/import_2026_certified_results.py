#!/usr/bin/env python3
"""Import certified 2026 statewide results and allocate them using 2026 ballots."""

from __future__ import annotations

import csv
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

from rebuild_all_contests_from_sources import make_row
from rebuild_district_contests_from_current_geojson import allocate_integer, make_result
from sc_results_workbook_to_openelections import METHOD_FIELDS, OUTPUT_FIELDS, parse_contest
from aggregate_contests_to_vtd20_crosswalks import norm
import build_data


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
INPUTS = DATA / "2026_precinct_results"
ARCHIVE = INPUTS / "2026-11-10-certified-detailxml.zip"
SOURCE = INPUTS / "20261103__sc__general__certified.csv"
STATEWIDE = {
    "21500": ("governor", "governor-and-lieutenant-governor"),
    "22500": ("secretary_of_state", "secretary-of-state"),
    "23000": ("state_treasurer", "state-treasurer"),
    "23500": ("attorney_general", "attorney-general"),
    "24000": ("comptroller_general", "comptroller-general"),
    "24500": ("superintendent", "state-superintendent-of-education"),
    "25500": ("commissioner_agriculture", "commissioner-of-agriculture"),
    "26000": ("us_senate", "u-s-senate"),
}
FIELDS = ("dem_votes", "rep_votes", "other_votes")
CERTIFIED_URL = "https://www.enr-scvotes.org/SC/127300/web.345435/#/summary"
PRECINCT_URL = "https://elections.scpol.info/2026/"
PRECINCT_ALIASES = {
    "Calhoun - Murph Hill": "Calhoun - Murph Mill",
    "Chester - Lando/Lansford": "Chester - Landolandsford",
    "Chesterfield - Angelus-Cararrh": "Chesterfield - Angelus-Catarrh",
    "Chesterfield - Mt. Groghan": "Chesterfield - Mt. Croghan",
    "Edgefield - Merriweather No.1": "Edgefield - Merriwether No. 1",
    "Edgefield - Merriweather No.2": "Edgefield - Merriwether No. 2",
    "Edgefield - Trenton No.1": "Edgefield - Trenton",
    "Fairfield - Dutchmans Creek": "Fairfield - Dutchman Creek",
    "Fairfield - Woodard": "Fairfield - Woodward",
    "Florence - Cowards No. 1": "Florence - Coward 1",
    "Florence - Cowards No. 2": "Florence - Coward 2",
    "Georgetown - Spring Gully": "Georgetown - Spring Gulley",
    "Greenwood - Levi's Knoll": "Greenwood - Livis Knoll",
    "Hampton - Crocket-Miley": "Hampton - Crocketville-Miley",
    "Hampton - Hampton Courthouse No.1": "Hampton - Hampton No. 1",
    "Hampton - Hampton Courthouse No.2": "Hampton - Hampton No. 2",
    "Horry - Cresent": "Horry - Crescent",
    "Horry - Gallivants Ferry": "Horry - Galivants Ferry",
    "Horry - Jerigans X Roads": "Horry - Jernigans X Roads",
    "Kershaw - Camden No. 2 & 3": "Kershaw - Camden No. 2",
    "Kershaw - Rabon's X Roads": "Kershaw - Rabons Crossroads",
    "Lancaster - Chesterfield Avenue": "Lancaster - Chesterfield Ave",
    "Lancaster - McIlwain": "Lancaster - McLlwain",
    "Lexington - Cayce No. 1": "Lexington - Cayce Ward No. 1",
    "Lexington - Cayce No. 2": "Lexington - Cayce Ward No. 2",
    "Lexington - Cayce No. 3": "Lexington - Cayce Ward No. 3",
    "Lexington - Old Barnwell Road": "Lexington - Old Barnwell Rd",
    "Lexington - Pilgrim Chruch": "Lexington - Pilgrim Church",
    "Marlboro - E Bennettsville": "Marlboro - East Bennettsville",
    "Oconee - Long Creek": "Oconee - Long Cree",
    "Orangeburg - Ornageburg WD 7": "Orangeburg - Orangeburg Ward 7",
    "Pickens - Lenhart": "Pickens - Lenhardt",
    "Pickens - McAllister": "Pickens - McAlister",
    "Spartanburg - Morningside Baptist": "Spartanburg - Morningside",
    "Spartanburg - Pacolet Elementary": "Spartanburg - Pacolet Elementary School",
    "Sumter - Bunrs-Downs": "Sumter - Burns-Downs",
    "Sumter - Oakland Plantation 1": "Sumter - Oakland Plant 1",
    "Sumter - Oakland Plantation 2": "Sumter - Oakland Plant 2",
    "Union - Monarch": "Union - Monarch Box 1",
}
PRECINCT_ALIASES.update({f"Orangeburg - Orangeburg WD {n}": f"Orangeburg - Orangeburg Ward {n}"
                         for n in range(1, 11)})


def candidate_name(choice):
    return choice.get("text").removeprefix(choice.get("party") + " ")


def county_rows(contest):
    """Return certified candidate totals by county, retaining voting methods."""
    rows = []
    office, district = parse_contest(contest.get("text"))
    for choice in contest.findall("Choice"):
        by_county = defaultdict(Counter)
        for method in choice.findall("VoteType"):
            name = method.get("name")
            field = METHOD_FIELDS["Provisional" if name == "Provionsal" else name]
            for county in method.findall("County"):
                by_county[county.get("name")][field] += int(county.get("votes"))
        if sum(sum(v.values()) for v in by_county.values()) != int(choice.get("totalVotes")):
            raise ValueError(f"Certified XML does not reconcile: {contest.get('text')}, {choice.get('text')}")
        for county, methods in sorted(by_county.items()):
            rows.append({**methods, "county": county, "precinct": "", "office": office,
                         "district": district, "candidate": candidate_name(choice),
                         "party": choice.get("party"), "votes": sum(methods.values())})
    return rows


def read_exports(paths, contests, certified):
    """Validate each exported precinct candidate against every official county total."""
    exports = defaultdict(dict)
    for path in paths:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                contest_id = row["Contest ID"]
                contest = contests[contest_id]
                key = (row["County"], row["Precinct"])
                if key in exports[contest_id]:
                    raise ValueError(f"Duplicate precinct in {path.name}: {key}")
                choices = {}
                for choice in contest.findall("Choice"):
                    party = choice.get("party")
                    header = f"{choice.get('text')} ({party})"
                    choices[(party, candidate_name(choice))] = int(row[header] or 0)
                if sum(choices.values()) != int(row["Contest Total Votes"]):
                    raise ValueError(f"Precinct total mismatch in {path.name}: {key}")
                exports[contest_id][key] = choices
    for contest_id, precincts in exports.items():
        expected = Counter({(r["county"], r["party"], r["candidate"]): r["votes"]
                            for r in certified[contest_id]})
        actual = Counter()
        for (county, _), choices in precincts.items():
            for (party, candidate), votes in choices.items():
                actual[(county, party, candidate)] += votes
        if actual != expected:
            raise ValueError(f"Precinct export differs from certified county report: {contests[contest_id].get('text')}")
    return exports


def vote_totals(choices):
    totals = dict.fromkeys(FIELDS, 0)
    for (party, _), votes in choices.items():
        field = {"DEM": "dem_votes", "REP": "rep_votes"}.get(party, "other_votes")
        totals[field] += votes
    return totals


def ballot_weights(exports, contest_ids):
    weights = defaultdict(dict)
    county_weights = defaultdict(Counter)
    for contest_id in contest_ids:
        district = str((int(contest_id) - (27000 if int(contest_id) < 28000 else 28000)) // 2)
        for key, choices in exports[contest_id].items():
            total = sum(choices.values())
            if total:
                weights[key][district] = total
                county_weights[key[0]][district] += total
    return weights, county_weights


def aggregate(precincts, weights, county_weights, dem_candidate, rep_candidate):
    """Allocate each party within each precinct by observed district ballot counts."""
    districts = defaultdict(Counter)
    county_parties = defaultdict(lambda: defaultdict(Counter))
    fallback = []
    split_geography = split_nongeo = fallback_votes = 0
    split_geography_votes = split_nongeo_votes = 0
    voting_rows = 0
    for key, choices in sorted(precincts.items()):
        votes = vote_totals(choices)
        total = sum(votes.values())
        if not total:
            continue
        voting_rows += 1
        shares = weights.get(key)
        if not shares:
            if not build_data.is_non_geo(key[1]):
                raise ValueError(f"No ballot geography for voting precinct {key}")
            fallback.append((key, votes))
            fallback_votes += total
            continue
        if len(shares) > 1:
            if build_data.is_non_geo(key[1]):
                split_nongeo += 1
                split_nongeo_votes += total
            else:
                split_geography += 1
                split_geography_votes += total
        for field, count in votes.items():
            for district, allocated in allocate_integer(count, shares).items():
                districts[district][field] += allocated
                county_parties[key[0]][field][district] += allocated

    # A small number of county-level provisional categories have no votes in
    # the district contests. Allocate those by the observed county party shares.
    for (county, _), votes in fallback:
        for field, count in votes.items():
            shares = county_parties[county][field] or county_weights[county]
            for district, allocated in allocate_integer(count, shares).items():
                districts[district][field] += allocated

    results = {d: make_result(votes, dem_candidate, rep_candidate)
               for d, votes in sorted(districts.items(), key=lambda item: int(item[0]))}
    expected = {field: sum(vote_totals(v)[field] for v in precincts.values()) for field in FIELDS}
    delta = {field: sum(row[field] for row in results.values()) - expected[field] for field in FIELDS}
    if any(delta.values()):
        raise ValueError(f"District vote conservation failed: {delta}")
    meta = {
        "assignment_method": "2026_district_contest_ballot_vote_shares",
        "source_status": "certified", "source_updated": "2026-11-10",
        "source_url": CERTIFIED_URL, "precinct_source_url": PRECINCT_URL,
        "match_coverage_pct": round((voting_rows - len(fallback)) * 100 / voting_rows, 4),
        "geographic_precinct_match_coverage_pct": 100.0,
        "geographic_precincts_split": split_geography,
        "geographic_split_votes": split_geography_votes,
        "non_geographic_rows_split": split_nongeo, "non_geographic_split_votes": split_nongeo_votes,
        "non_geographic_rows_county_party_fallback": len(fallback),
        "non_geographic_votes_county_party_fallback": fallback_votes,
        "canonical_statewide_totals": expected, "conservation_delta": delta,
    }
    return {"general": {"results": results}, "meta": meta}


def map_precinct_rows(precincts, features, dem_candidate, rep_candidate):
    """Use the existing precinct geometry names for the map whenever unambiguous."""
    def compact(value):
        return re.sub(r"[^A-Z0-9]", "", norm(value))

    names = defaultdict(set)
    for feature in features:
        props = feature["properties"]
        county = props["county_nam"]
        display = props["precinct_display_name"]
        for label in (display, props["precinct_norm"], f"{county} - {props['source_precinct_name']}",
                      f"{county} - {props['precinct_full_name']}", f"{county} - {props['prec_id']}"):
            names[compact(label)].add(build_data.title_precinct_name(props["precinct_norm"]))
    aliases = {compact(source): compact(target) for source, target in PRECINCT_ALIASES.items()}
    totals = defaultdict(Counter)
    for (county, precinct), choices in precincts.items():
        if build_data.is_non_geo(precinct):
            continue
        raw = f"{county} - {precinct}"
        options = names[aliases.get(compact(raw), compact(raw))]
        label = next(iter(options)) if len(options) == 1 else raw
        totals[label].update(vote_totals(choices))
    return [make_row(k, v, (dem_candidate, rep_candidate)) for k, v in sorted(totals.items())]


def upsert_manifest(path, entries):
    manifest = json.loads(path.read_text(encoding="utf-8"))
    keys = {(e.get("scope"), e["contest_type"], e["year"]) for e in entries}
    manifest["files"] = entries + [e for e in manifest["files"]
                                   if (e.get("scope"), e["contest_type"], e["year"]) not in keys]
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def main():
    with zipfile.ZipFile(ARCHIVE) as archive:
        root = ET.fromstring(archive.read("detail.xml"))
    contests = {c.get("key"): c for c in root.findall("Contest")}
    certified = {key: county_rows(c) for key, c in contests.items()}
    congress_ids = [str(27000 + 2 * n) for n in range(1, 8)]
    house_ids = [str(28000 + 2 * n) for n in range(1, 125)]
    paths = [INPUTS / f"sc-2026-{slug}-precincts.csv" for _, slug in STATEWIDE.values()]
    paths.extend([INPUTS / "sc-2026-all-u-s-house-precincts.csv",
                  INPUTS / "sc-2026-all-state-house-precincts.csv"])
    exports = read_exports(paths, contests, certified)
    if set(exports) != set(STATEWIDE) | set(congress_ids) | set(house_ids):
        raise ValueError("Missing required precinct exports")

    # The county report includes the other direct contests. Precinct-level
    # voting methods are unavailable in the exports, so leave those fields blank.
    with SOURCE.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS, lineterminator="\n")
        writer.writeheader()
        for key, rows in certified.items():
            writer.writerows(rows)
            office, district = parse_contest(contests[key].get("text"))
            for (county, precinct), choices in exports.get(key, {}).items():
                for (party, candidate), votes in choices.items():
                    writer.writerow({"county": county, "precinct": precinct, "office": office,
                                     "district": district, "candidate": candidate, "party": party, "votes": votes})

    # Reuse the normal source-exact county contest builder and integrity report.
    subprocess.run([sys.executable, str(ROOT / "scripts/rebuild_all_contests_from_sources.py"), "--years", "2026"],
                   cwd=ROOT, check=True)
    congressional, congress_counties = ballot_weights(exports, congress_ids)
    house, house_counties = ballot_weights(exports, house_ids)
    features = json.loads((DATA / "Voting_Precincts.geojson").read_text(encoding="utf-8"))["features"]
    current_dir = DATA / "contests_2025_crosswalked"
    district_dir = DATA / "district_contests"
    house_dir = district_dir / "state_house_2024_lines"
    county_entries, congress_entries, house_entries = [], [], []
    for contest_id, (contest_type, _) in STATEWIDE.items():
        filename = f"{contest_type}_2026.json"
        source = json.loads((DATA / "contests" / filename).read_text(encoding="utf-8"))
        county_results = [r for r in source["rows"] if " - " not in r["county"]]
        dem, rep = county_results[0]["dem_candidate"], county_results[0]["rep_candidate"]
        mapped = map_precinct_rows(exports[contest_id], features, dem, rep)
        source["rows"] = county_results + mapped
        (current_dir / filename).write_text(json.dumps(source, separators=(",", ":")), encoding="utf-8")
        county_entries.append({"year": 2026, "contest_type": contest_type, "file": filename,
                               "rows": len(source["rows"]), "major_party_contested": True})
        expected = {f: sum(r[f] for r in county_results) for f in FIELDS}
        for scope, weights, county_weights, target_dir, suffix, entries, n in (
            ("congressional", congressional, congress_counties, district_dir, "", congress_entries, 7),
            ("state_house", house, house_counties, house_dir, "_2024_lines", house_entries, 124),
        ):
            payload = aggregate(exports[contest_id], weights, county_weights, dem, rep)
            results = payload["general"]["results"]
            if set(results) != {str(d) for d in range(1, n + 1)} or payload["meta"]["canonical_statewide_totals"] != expected:
                raise ValueError(f"Incorrect district coverage or certified totals: {scope} {contest_type}")
            payload["meta"]["district_lines_file"] = ("data/tileset/sc_cd118_tileset.geojson" if scope == "congressional"
                                                       else "data/tileset/sc_state_house_2024_lines_tileset.geojson")
            district_filename = f"{scope}_{contest_type}_2026{suffix}.json"
            (target_dir / district_filename).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            entry = {"scope": scope, "contest_type": contest_type, "year": 2026, "file": district_filename,
                     "rows": n, "major_party_contested": True}
            if suffix:
                entry["district_lines"] = "2024_lines"
            entries.append(entry)
            print(f"{scope}/{contest_type}: {sum(expected.values()):,} verified votes across {n} districts")
    upsert_manifest(current_dir / "manifest.json", county_entries)
    upsert_manifest(district_dir / "manifest.json", congress_entries)
    upsert_manifest(house_dir / "manifest_2024_lines.json", house_entries)


if __name__ == "__main__":
    main()
