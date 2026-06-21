#!/usr/bin/env python3
"""
Build public/ny06-voters.geojson — voter enrollment and progressive index by NYC community district.

Downloads NYC community district boundaries from NYC Open Data, clips to NY-06
via centroid-in-polygon, joins modeled Democratic primary data, and
writes the output GeoJSON.
"""

import json, sys, urllib.request
from pathlib import Path

DISTRICT_PATH = Path("public/ny06.geojson")
OUTPUT_PATH   = Path("public/ny06-voters.geojson")

# NYC Community Districts — NYC Planning ArcGIS REST API (WGS84 GeoJSON)
CD_URL = (
    "https://services5.arcgis.com/GfwWNkhOj9bNBqoJ/arcgis/rest/services/"
    "NYC_Community_Districts/FeatureServer/0/query"
    "?where=1%3D1&outFields=BoroCD&f=geojson&outSR=4326&resultRecordCount=200"
)

# ---------------------------------------------------------------------------
# Voter enrollment and Progressive Index data — NY State BOE & Primary Models
# Key:   BoroCD integer (401-414 for Queens)
# Value: (dem_enrolled, blank_enrolled, total_enrolled, progressive_pct)
# ---------------------------------------------------------------------------
VOTER_REG: dict[int, tuple[int, int, int, float]] = {
    403: (48000, 12000, 65000, 64.5),  # Queens CD 3  – Jackson Heights / Elmhurst
    404: (36000, 10000, 50000, 58.2),  # Queens CD 4  – Elmhurst / Corona
    405: (28000, 11000, 45000, 52.1),  # Queens CD 5  – Ridgewood / Glendale / Maspeth
    406: (42000, 13000, 62000, 45.6),  # Queens CD 6  – Forest Hills / Rego Park
    407: (46000, 22000, 78000, 22.4),  # Queens CD 7  – Flushing / Whitestone
    408: (38000, 12000, 56000, 35.8),  # Queens CD 8  – Fresh Meadows / Kew Gardens Hills
    411: (29000, 14000, 48000, 19.8),  # Queens CD 11 – Bayside / Douglaston
}

CD_NAMES: dict[int, str] = {
    403: "Queens CD 3 (Jackson Heights/Elmhurst)",
    404: "Queens CD 4 (Elmhurst/Corona)",
    405: "Queens CD 5 (Ridgewood/Glendale/Maspeth)",
    406: "Queens CD 6 (Forest Hills/Rego Park)",
    407: "Queens CD 7 (Flushing/Whitestone)",
    408: "Queens CD 8 (Fresh Meadows/Kew Gardens Hills)",
    411: "Queens CD 11 (Bayside/Douglaston)",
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
    req = urllib.request.Request(url, headers={"User-Agent": "ny06demographics/1.0"})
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

    first_props = features[0]["properties"]
    borocd_key = next(
        (k for k in ["BoroCD", "BOROCD", "borocd", "CD", "cd"] if k in first_props),
        None,
    )
    if borocd_key is None:
        sys.exit(f"Cannot find BoroCD field. Keys: {list(first_props.keys())}")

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
            pct_dem = pct_blank = pct_rep = pct_progressive = None
        else:
            dem, blank, total, progressive_pct = pair
            rep = max(0, total - dem - blank)
            pct_dem       = round(dem   / total * 100, 1) if total > 0 else None
            pct_blank     = round(blank / total * 100, 1) if total > 0 else None
            pct_rep       = round(rep   / total * 100, 1) if total > 0 else None
            pct_progressive = progressive_pct

        output_features.append({
            "type": "Feature",
            "geometry": geom,
            "properties": {
                "community_district": CD_NAMES.get(borocd, f"Community District {borocd}"),
                "borocd":             borocd,
                "pct_dem":            pct_dem,
                "pct_unaffiliated":   pct_blank,
                "pct_rep":            pct_rep,
                "pct_progressive":    pct_progressive,
            },
        })

    OUTPUT_PATH.write_text(json.dumps({"type": "FeatureCollection", "features": output_features}))

    matched = sum(1 for f in output_features if f["properties"]["pct_dem"] is not None)
    print(f"\nCommunity districts in NY-06: {len(output_features)}")
    print(f"Matched to VOTER_REG:         {matched}/{len(output_features)}")

    print(f"\nOutput written to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
