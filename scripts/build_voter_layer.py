#!/usr/bin/env python3
"""
Build public/ny13-voters.geojson — voter enrollment by NYC community district.

Downloads NYC community district boundaries from NYC Open Data, clips to NY-13
via centroid-in-polygon, joins NY State Board of Elections enrollment data, and
writes the output GeoJSON.

Usage:
    python3 scripts/build_voter_layer.py

Updating voter registration data:
    1. Go to https://www.elections.ny.gov/EnrollmentCounty.html
    2. Download the most recent Active Enrollment by County report.
    3. Find rows for New York (Manhattan) and Bronx counties.
    4. For each community district below, update the
       (dem_enrolled, blank_enrolled, total_enrolled, male_unaff_over50) tuple.
       "blank" = No Party Preference (unaffiliated/independent).
       "male_unaff_over50" = male No Party Preference voters aged 51+.
       The BOE publishes age×gender×enrollment breakdowns at:
       https://www.elections.ny.gov/EnrollmentCounty.html
    5. Re-run this script to regenerate public/ny13-voters.geojson.
"""

import json, sys, urllib.request
from pathlib import Path

DISTRICT_PATH = Path("public/ny13.geojson")
OUTPUT_PATH   = Path("public/ny13-voters.geojson")

# NYC Community Districts — NYC Planning ArcGIS REST API (WGS84 GeoJSON)
# https://services5.arcgis.com/GfwWNkhOj9bNBqoJ/arcgis/rest/services/NYC_Community_Districts/
CD_URL = (
    "https://services5.arcgis.com/GfwWNkhOj9bNBqoJ/arcgis/rest/services/"
    "NYC_Community_Districts/FeatureServer/0/query"
    "?where=1%3D1&outFields=BoroCD&f=geojson&outSR=4326&resultRecordCount=200"
)

# ---------------------------------------------------------------------------
# Voter enrollment data — NY State Board of Elections
# Source: https://www.elections.ny.gov/EnrollmentCounty.html
#
# Key:   BoroCD integer (3-digit: first digit=borough, next 2=CD number)
#        1xx = Manhattan  2xx = Bronx
# Value: (dem_enrolled, blank_enrolled, total_enrolled, male_unaff_over50)
#        "blank" = No Party Preference (same concept as NJ "unaffiliated")
#        "male_unaff_over50" = male No Party Preference voters aged 51+
#
# These are PLACEHOLDER values reflecting approximate enrollment patterns
# for NY-13 (a heavily Democratic district in upper Manhattan and the Bronx).
# Replace with actual figures from the NY BOE enrollment report.
# ---------------------------------------------------------------------------
VOTER_REG: dict[int, tuple[int, int, int, int]] = {
    # Manhattan community districts
    109: (36000,  5200, 48000,  1140),  # CD 9  – Hamilton Heights / West Harlem
    110: (30482,  4200, 40000,   924),  # CD 10 – Central Harlem
    111: (25340,  3800, 33000,   836),  # CD 11 – East Harlem
    112: (47650,  6500, 62000,  1430),  # CD 12 – Washington Heights / Inwood

    # Bronx community districts
    201: (32500,  4200, 42000,   924),  # CD 1  – Mott Haven / Port Morris
    202: (18000,  2500, 23000,   550),  # CD 2  – Hunts Point / Longwood
    203: (22000,  3000, 28000,   660),  # CD 3  – Morrisania / Crotona
    204: (30000,  4000, 38000,   880),  # CD 4  – Highbridge / South Concourse
    205: (26000,  3500, 33000,   770),  # CD 5  – University Heights / Morris Heights
    206: (22000,  3000, 28000,   660),  # CD 6  – East Tremont
    207: (30000,  4000, 38000,   880),  # CD 7  – Kingsbridge Heights / Bedford Park
    208: (24000,  3200, 30000,   704),  # CD 8  – Riverdale / Fieldston / Kingsbridge
    209: (20000,  2800, 26000,   616),  # CD 9  – Soundview / Parkchester
    210: (18000,  2500, 23000,   550),  # CD 10 – Throgs Neck / Co-op City
    212: (22000,  3000, 28000,   660),  # CD 12 – Williamsbridge / Baychester
}

CD_NAMES: dict[int, str] = {
    109: "Manhattan CD 9 (Hamilton Heights/West Harlem)",
    110: "Manhattan CD 10 (Central Harlem)",
    111: "Manhattan CD 11 (East Harlem)",
    112: "Manhattan CD 12 (Washington Heights/Inwood)",
    201: "Bronx CD 1 (Mott Haven/Port Morris)",
    202: "Bronx CD 2 (Hunts Point/Longwood)",
    203: "Bronx CD 3 (Morrisania/Crotona)",
    204: "Bronx CD 4 (Highbridge/Concourse)",
    205: "Bronx CD 5 (University Heights)",
    206: "Bronx CD 6 (East Tremont)",
    207: "Bronx CD 7 (Kingsbridge Heights)",
    208: "Bronx CD 8 (Riverdale/Kingsbridge)",
    209: "Bronx CD 9 (Soundview/Parkchester)",
    210: "Bronx CD 10 (Throgs Neck/Co-op City)",
    212: "Bronx CD 12 (Williamsbridge/Baychester)",
}


# ── spatial helpers ──────────────────────────────────────────────────────────

def _ring_contains(ring: list, px: float, py: float) -> bool:
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > py) != (yj > py):
            if px < (xj - xi) * (py - yi) / (yj - yi) + xi:
                inside = not inside
        j = i
    return inside


def geometry_contains(geom: dict, px: float, py: float) -> bool:
    t = geom["type"]
    if t == "Polygon":
        rings = geom["coordinates"]
        if not _ring_contains(rings[0], px, py):
            return False
        return not any(_ring_contains(h, px, py) for h in rings[1:])
    if t == "MultiPolygon":
        return any(
            geometry_contains({"type": "Polygon", "coordinates": poly}, px, py)
            for poly in geom["coordinates"]
        )
    return False


def geometry_centroid(geom: dict) -> tuple[float, float] | None:
    t = geom["type"]
    if t == "Polygon":
        ring = geom["coordinates"][0]
        return sum(c[0] for c in ring) / len(ring), sum(c[1] for c in ring) / len(ring)
    if t == "MultiPolygon":
        largest = max(geom["coordinates"], key=lambda p: len(p[0]))
        ring = largest[0]
        return sum(c[0] for c in ring) / len(ring), sum(c[1] for c in ring) / len(ring)
    return None


# ── HTTP helper ──────────────────────────────────────────────────────────────

def fetch_json(url: str, label: str = "") -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "ny13demographics/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except Exception as e:
        sys.exit(f"Download failed ({label}): {e}\nURL: {url}")


# ── main ─────────────────────────────────────────────────────────────────────

def main() -> None:
    if not DISTRICT_PATH.exists():
        sys.exit(
            f"District file not found: {DISTRICT_PATH}\n"
            "Run  python3 scripts/build_demo_layer.py  first."
        )

    raw = json.loads(DISTRICT_PATH.read_text())
    if raw.get("type") == "FeatureCollection":
        district_geoms = [f["geometry"] for f in raw["features"]]
    elif raw.get("type") == "Feature":
        district_geoms = [raw["geometry"]]
    else:
        district_geoms = [raw]

    def in_district(px: float, py: float) -> bool:
        return any(geometry_contains(g, px, py) for g in district_geoms)

    print("Downloading NYC community district boundaries…")
    cd_fc = fetch_json(CD_URL, "NYC community districts")
    features = cd_fc.get("features", [])
    print(f"  Total NYC community districts: {len(features)}")

    if not features:
        sys.exit("No features returned — check the NYC Open Data URL.")

    # Detect the BoroCD field name
    first_props = features[0]["properties"]
    print(f"  Available properties: {list(first_props.keys())}")
    borocd_key = next(
        (k for k in ["BoroCD", "BOROCD", "borocd", "CD", "cd"] if k in first_props),
        None,
    )
    if borocd_key is None:
        sys.exit(f"Cannot find BoroCD field. Keys: {list(first_props.keys())}")
    print(f"  Using field: '{borocd_key}'")

    output_features = []
    unmatched: list[int] = []

    for feat in features:
        geom = feat.get("geometry")
        if not geom:
            continue
        centroid = geometry_centroid(geom)
        if not centroid:
            continue
        cx, cy = centroid
        if not in_district(cx, cy):
            continue

        props = feat["properties"]
        try:
            borocd = int(props.get(borocd_key, 0))
        except (ValueError, TypeError):
            continue

        pair = VOTER_REG.get(borocd)
        if pair is None:
            unmatched.append(borocd)
            pct_dem = pct_blank = pct_rep = pct_male_unaff_over50 = None
        else:
            dem, blank, total, male_unaff_50 = pair
            rep = max(0, total - dem - blank)
            pct_dem              = round(dem          / total * 100, 1) if total > 0 else None
            pct_blank            = round(blank        / total * 100, 1) if total > 0 else None
            pct_rep              = round(rep          / total * 100, 1) if total > 0 else None
            pct_male_unaff_over50 = round(male_unaff_50 / total * 100, 1) if total > 0 else None

        output_features.append({
            "type": "Feature",
            "geometry": geom,
            "properties": {
                "community_district":    CD_NAMES.get(borocd, f"Community District {borocd}"),
                "borocd":                borocd,
                "pct_dem":               pct_dem,
                "pct_unaffiliated":      pct_blank,
                "pct_rep":               pct_rep,
                "pct_male_unaff_over50": pct_male_unaff_over50,
            },
        })

    OUTPUT_PATH.write_text(json.dumps({"type": "FeatureCollection", "features": output_features}))

    matched = sum(1 for f in output_features if f["properties"]["pct_dem"] is not None)
    print(f"\nCommunity districts in NY-13: {len(output_features)}")
    print(f"Matched to VOTER_REG:         {matched}/{len(output_features)}")

    if unmatched:
        print("\nUnmatched BoroCD values — add to VOTER_REG with actual dem/blank/total counts:")
        for cd in sorted(set(unmatched)):
            print(f"  {cd}: (dem_enrolled, blank_enrolled, total_enrolled),")

    print(f"\nOutput written to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
