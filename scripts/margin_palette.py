"""Apply origin/main's default margin palette to election result JSON."""

import argparse
import json
import re
from pathlib import Path


# Keep these thresholds and colors aligned with categoryColorForMargin in
# origin/main:index.html. Positive margins are Republican.
MARGIN_TIERS = (
    (40, "#67000d", "#08306b"),
    (30, "#a50f15", "#08519c"),
    (20, "#cb181d", "#2876b5"),
    (10, "#e93a2d", "#3f8fc9"),
    (5.5, "#f7634b", "#5b9fd0"),
    (1, "#fcae91", "#9ecae1"),
    (0.5, "#f4c9c5", "#c7ddf0"),
)
TOSSUP_COLOR = "#f7f7f7"


def margin_color(signed_pct: float) -> str:
    for threshold, republican, democratic in MARGIN_TIERS:
        if abs(signed_pct) >= threshold:
            return republican if signed_pct > 0 else democratic
    return TOSSUP_COLOR


# Result rows are flat objects. Match whole JSON strings so a brace in a
# candidate or precinct name cannot be mistaken for an object boundary.
ROW = re.compile(rb'\{(?:[^{}"\\]|"(?:[^"\\]|\\.)*")*\}')
COLOR = re.compile(rb'("color"\s*:\s*")#[0-9a-fA-F]{6}(")')
VOTE_FIELDS = {"dem_votes", "rep_votes", "total_votes"}


def sync_colors(data_dir: Path, check: bool) -> tuple[int, int]:
    files = records = 0
    for path in sorted(data_dir.rglob("*.json")):
        source = path.read_bytes()
        if b'"margin_pct"' not in source or not COLOR.search(source):
            continue
        updates = 0

        def recolor(match: re.Match) -> bytes:
            nonlocal updates
            row = match[0]
            if b'"margin_pct"' not in row or not COLOR.search(row):
                return row
            values = json.loads(row)
            if not VOTE_FIELDS.issubset(values) or not isinstance(values.get("margin_pct"), (int, float)):
                return row
            color = margin_color(values["margin_pct"])
            if values.get("color") == color:
                return row
            updates += 1
            return COLOR.sub(lambda m: m[1] + color.encode("ascii") + m[2], row, count=1)

        updated = ROW.sub(recolor, source)
        if updates:
            files += 1
            records += updates
            if not check:
                path.write_bytes(updated)
    return files, records


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Report mismatches without writing files")
    args = parser.parse_args()
    files, records = sync_colors(Path(__file__).resolve().parents[1] / "data", args.check)
    action = "Found" if args.check else "Updated"
    print(f"{action} {records:,} colors across {files:,} JSON files.")
    return int(args.check and records > 0)


if __name__ == "__main__":
    raise SystemExit(main())
