#!/usr/bin/env python3
"""
Build public/ny13.geojson and public/ny13-demo.geojson.

Downloads the NY-13 congressional district boundary from Census TIGERweb,
Census tract boundaries from TIGERweb, and ACS 5-year demographic data from
the Census bulk summary files (no API key required).

Usage:
    python3 scripts/build_demo_layer.py [CENSUS_API_KEY]

The Census API key is optional.  If provided (get one free at
https://api.census.gov/data/key_signup.html), it is used with the JSON API.
Without one the script falls back to the Census bulk summary file downloads
from www2.census.gov (no key needed, ~280 MB of streaming data).
"""

import csv, io, json, sys, time, urllib.request
from pathlib import Path

DISTRICT_OUTPUT = Path("public/ny13.geojson")
DEMO_OUTPUT     = Path("public/ny13-demo.geojson")

CENSUS_KEY = sys.argv[1] if len(sys.argv) > 1 else ""

# NY-13 district boundary — Census TIGERweb (118th Congress)
# GEOID = state FIPS (36) + district (13) = "3613"
DISTRICT_URL = (
    "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/"
    "MapServer/0/query?where=GEOID%3D%273613%27&outFields=*&f=geojson&outSR=4326"
)

# Census TIGERweb tract boundaries for Bronx (005) and Manhattan (061)
TRACT_URLS = [
    (
        "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Tracts_Blocks/"
        "MapServer/0/query?where=STATE%3D%2736%27+AND+COUNTY%3D%27005%27"
        "&outFields=TRACT,COUNTY,STATE,GEOID,INTPTLAT,INTPTLON"
        "&resultRecordCount=1000&f=geojson&outSR=4326"
    ),
    (
        "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Tracts_Blocks/"
        "MapServer/0/query?where=STATE%3D%2736%27+AND+COUNTY%3D%27061%27"
        "&outFields=TRACT,COUNTY,STATE,GEOID,INTPTLAT,INTPTLON"
        "&resultRecordCount=1000&f=geojson&outSR=4326"
    ),
]

ACS_YEAR = "2023"
ACS_API_VARS = ",".join([
    "B03002_001E", "B03002_012E",
    "B16001_001E", "B16001_003E",
    "B01001_001E",
    "B01001_007E", "B01001_008E", "B01001_009E",
    "B01001_010E", "B01001_011E", "B01001_012E",
    "B01001_031E", "B01001_032E", "B01001_033E",
    "B01001_034E", "B01001_035E", "B01001_036E",
])

# Census bulk summary file base URL (no key required)
SUMMARY_BASE = (
    f"https://www2.census.gov/programs-surveys/acs/summary_file/{ACS_YEAR}/"
    "table-based-SF/data/5YRData"
)
# B03002 = Hispanic/Latino by race (~79 MB)
# B16004 = Age by language spoken at home, tract-level (~214 MB)
#           B16004_E004=Spanish 5-17yr  B16004_E026=Spanish 18-64yr  B16004_E048=Spanish 65+
# B01001 = Age/sex (~200 MB; streamed line-by-line to keep memory low)
SUMMARY_TABLES = {
    "B03002": f"{SUMMARY_BASE}/acsdt5y{ACS_YEAR}-b03002.dat",
    "B16004": f"{SUMMARY_BASE}/acsdt5y{ACS_YEAR}-b16004.dat",
    "B01001": f"{SUMMARY_BASE}/acsdt5y{ACS_YEAR}-b01001.dat",
}

# Bronx + Manhattan GEO_ID prefixes in summary files ("1400000US" + state + county)
NY_TRACT_PREFIXES = ("1400000US36005", "1400000US36061")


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


# ── HTTP helpers ─────────────────────────────────────────────────────────────

def fetch_json(url: str, label: str = "") -> dict | list:
    req = urllib.request.Request(url, headers={"User-Agent": "ny13demographics/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except Exception as e:
        sys.exit(f"Download failed ({label}): {e}\nURL: {url}")


def stream_summary_table(url: str, label: str, keep_geoids: set[str]) -> dict[str, dict]:
    """Stream a Census ACS pipe-delimited summary file and return rows for keep_geoids."""
    req = urllib.request.Request(url, headers={"User-Agent": "ny13demographics/1.0"})
    result: dict[str, dict] = {}
    n_read = 0
    print(f"  Streaming {label} from Census summary files…", flush=True)
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            reader = csv.reader(io.TextIOWrapper(r, encoding="utf-8"), delimiter="|")
            headers: list[str] = []
            for row in reader:
                if not headers:
                    headers = row
                    continue
                if not row:
                    continue
                geo_id = row[0]
                # Normalise: strip "1400000US" prefix → 11-digit GEOID
                key = geo_id[9:] if geo_id.startswith("1400000US") else geo_id
                if key in keep_geoids:
                    result[key] = dict(zip(headers, row))
                n_read += 1
                if n_read % 200_000 == 0:
                    print(f"    …{n_read:,} rows scanned, {len(result)} matched", flush=True)
    except Exception as e:
        sys.exit(f"Download failed ({label}): {e}\nURL: {url}")
    print(f"    Done — {len(result)} tracts matched out of {n_read:,} rows")
    return result


def fetch_acs_api(county: str, key: str) -> dict[str, dict]:
    """Try Census JSON API (requires key or residential IP).  Returns {} on failure."""
    key_param = f"&key={key}" if key else ""
    url = (
        f"https://api.census.gov/data/{ACS_YEAR}/acs/acs5"
        f"?get={ACS_API_VARS}&for=tract:*&in=state:36+county:{county}{key_param}"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "ny13demographics/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read()
        if body.lstrip().startswith(b"<"):
            return {}  # got HTML (missing-key redirect)
        rows = json.loads(body)
        if not isinstance(rows, list) or len(rows) < 2:
            return {}
        headers = rows[0]
        return {
            rec["state"] + county + rec["tract"]: rec
            for row in rows[1:]
            if (rec := dict(zip(headers, row)))
        }
    except Exception:
        return {}


# ── main ─────────────────────────────────────────────────────────────────────

def main() -> None:
    Path("public").mkdir(exist_ok=True)

    # 1. District boundary
    print("Downloading NY-13 district boundary…")
    district_raw = fetch_json(DISTRICT_URL, "NY-13 boundary")
    if district_raw.get("type") == "FeatureCollection":
        district_geoms = [f["geometry"] for f in district_raw["features"]]
    elif district_raw.get("type") == "Feature":
        district_geoms = [district_raw["geometry"]]
    else:
        district_geoms = [district_raw]

    DISTRICT_OUTPUT.write_text(json.dumps({
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": g, "properties": {}}
            for g in district_geoms
        ],
    }))
    print(f"  Written to {DISTRICT_OUTPUT}")

    def in_district(px: float, py: float) -> bool:
        return any(geometry_contains(g, px, py) for g in district_geoms)

    # 2. Census tract boundaries (Bronx + Manhattan)
    print("Downloading Census tract boundaries for Bronx + Manhattan…")
    all_tract_features: list = []
    for url in TRACT_URLS:
        fc = fetch_json(url, "Census tracts")
        all_tract_features.extend(fc.get("features", []))
        time.sleep(0.5)
    print(f"  Total tracts downloaded: {len(all_tract_features)}")

    # 3. Clip tracts to NY-13
    in_district_features = []
    for feat in all_tract_features:
        geom = feat.get("geometry")
        if not geom:
            continue
        props = feat["properties"]
        try:
            cx = float(props.get("INTPTLON") or 0)
            cy = float(props.get("INTPTLAT") or 0)
        except (ValueError, TypeError):
            cx, cy = 0.0, 0.0
        if not cx or not cy:
            c = geometry_centroid(geom)
            if not c:
                continue
            cx, cy = c
        if in_district(cx, cy):
            in_district_features.append(feat)

    print(f"  Tracts within NY-13: {len(in_district_features)}")

    # Build set of 11-digit GEOIDs for fast lookup
    def normalize_geoid(raw: str) -> str:
        return raw[9:] if raw.startswith("1400000US") else raw

    ny13_geoids = {
        normalize_geoid(f["properties"].get("GEOID", ""))
        for f in in_district_features
    }
    # Also keep all Bronx+Manhattan tracts for streaming filter (faster than full file)
    bronx_mh_geoids = {
        normalize_geoid(f["properties"].get("GEOID", ""))
        for f in all_tract_features
    }

    # 4. Fetch ACS demographic data
    print("Fetching ACS demographic data…")
    acs_data: dict[str, dict] = {}

    # Try JSON API first (works if a key is provided or from residential IP)
    api_ok = False
    if True:
        combined: dict[str, dict] = {}
        for county, name in [("005", "Bronx"), ("061", "Manhattan")]:
            rows = fetch_acs_api(county, CENSUS_KEY)
            if rows:
                combined.update(rows)
                print(f"  API: {name} — {len(rows)} tracts")
                api_ok = True
            time.sleep(0.3)

    if api_ok:
        acs_data = combined
    else:
        # Fallback: stream Census bulk summary files
        print("  Census JSON API unavailable (no key or datacenter IP).")
        print("  Falling back to Census bulk summary files (streaming ~280 MB total)…")

        b03002 = stream_summary_table(SUMMARY_TABLES["B03002"], "B03002 (race/ethnicity)", bronx_mh_geoids)
        b16004 = stream_summary_table(SUMMARY_TABLES["B16004"], "B16004 (language by age)", bronx_mh_geoids)
        b01001 = stream_summary_table(SUMMARY_TABLES["B01001"], "B01001 (age/sex)", bronx_mh_geoids)

        # Merge into acs_data keyed by 11-digit GEOID
        all_geoids = bronx_mh_geoids & (b03002.keys() | b16004.keys() | b01001.keys())
        for geoid in all_geoids:
            merged: dict = {}
            merged.update(b03002.get(geoid, {}))
            merged.update(b16004.get(geoid, {}))
            merged.update(b01001.get(geoid, {}))
            # Summary files use _E suffix; B16004: sum Spanish across 3 age bands
            lang_pop = int(merged.get("B16004_E001") or 0)
            spanish  = (int(merged.get("B16004_E004") or 0)   # Spanish 5-17
                      + int(merged.get("B16004_E026") or 0)   # Spanish 18-64
                      + int(merged.get("B16004_E048") or 0))  # Spanish 65+
            # Summary files use _E suffix for estimates; map to API-style names
            acs_data[geoid] = {
                "B03002_001E": merged.get("B03002_E001", 0),
                "B03002_012E": merged.get("B03002_E012", 0),
                "B16001_001E": lang_pop,
                "B16001_003E": spanish,
                "B01001_001E": merged.get("B01001_E001", 0),
                "B01001_007E": merged.get("B01001_E007", 0),
                "B01001_008E": merged.get("B01001_E008", 0),
                "B01001_009E": merged.get("B01001_E009", 0),
                "B01001_010E": merged.get("B01001_E010", 0),
                "B01001_011E": merged.get("B01001_E011", 0),
                "B01001_012E": merged.get("B01001_E012", 0),
                "B01001_031E": merged.get("B01001_E031", 0),
                "B01001_032E": merged.get("B01001_E032", 0),
                "B01001_033E": merged.get("B01001_E033", 0),
                "B01001_034E": merged.get("B01001_E034", 0),
                "B01001_035E": merged.get("B01001_E035", 0),
                "B01001_036E": merged.get("B01001_E036", 0),
            }

    # 5. Join ACS data to tract geometries and write output
    def safe_int(v: object) -> int:
        try:
            i = int(v)  # type: ignore[arg-type]
            return max(0, i)   # Census uses -666666666 for suppressed values
        except (TypeError, ValueError):
            return 0

    output_features = []
    matched = 0
    for feat in in_district_features:
        props = feat["properties"]
        geoid_raw = props.get("GEOID", "")
        geoid = normalize_geoid(geoid_raw)
        acs = acs_data.get(geoid, {})
        if acs:
            matched += 1

        total_pop  = safe_int(acs.get("B03002_001E"))
        hispanic   = safe_int(acs.get("B03002_012E"))
        lang_pop   = safe_int(acs.get("B16001_001E"))
        spanish    = safe_int(acs.get("B16001_003E"))
        age_pop    = safe_int(acs.get("B01001_001E"))

        young_male = sum(safe_int(acs.get(v)) for v in [
            "B01001_007E", "B01001_008E", "B01001_009E",
            "B01001_010E", "B01001_011E", "B01001_012E",
        ])
        young_female = sum(safe_int(acs.get(v)) for v in [
            "B01001_031E", "B01001_032E", "B01001_033E",
            "B01001_034E", "B01001_035E", "B01001_036E",
        ])

        pct_hispanic = round(hispanic / total_pop * 100, 1) if total_pop > 0 else 0.0
        pct_spanish  = round(spanish  / lang_pop  * 100, 1) if lang_pop  > 0 else 0.0
        pct_young    = round((young_male + young_female) / age_pop * 100, 1) if age_pop > 0 else 0.0

        output_features.append({
            "type": "Feature",
            "geometry": feat["geometry"],
            "properties": {
                "TRACT":        props.get("TRACT", ""),
                "COUNTY":       props.get("COUNTY", ""),
                "STATE":        props.get("STATE", ""),
                "GEOID":        geoid_raw,
                "INTPTLAT":     props.get("INTPTLAT", ""),
                "INTPTLON":     props.get("INTPTLON", ""),
                "total_pop":    total_pop,
                "pct_hispanic": pct_hispanic,
                "pct_spanish":  pct_spanish,
                "pct_young":    pct_young,
            },
        })

    DEMO_OUTPUT.write_text(json.dumps({"type": "FeatureCollection", "features": output_features}))
    print(f"\nTracts in NY-13:  {len(output_features)}")
    print(f"Matched to ACS:   {matched}/{len(output_features)}")
    print(f"District boundary → {DISTRICT_OUTPUT}")
    print(f"Demo layer        → {DEMO_OUTPUT}")


if __name__ == "__main__":
    main()
