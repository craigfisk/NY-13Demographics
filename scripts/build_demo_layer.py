#!/usr/bin/env python3
"""
Build public/ny06.geojson and public/ny06-demo.geojson.

Downloads the NY-06 congressional district boundary from Census TIGERweb,
Census tract boundaries from TIGERweb, and ACS 5-year demographic data from
the Census bulk summary files or the Census JSON API.
"""

import csv, io, json, sys, time, urllib.request
from pathlib import Path

DISTRICT_OUTPUT = Path("public/ny06.geojson")
DEMO_OUTPUT     = Path("public/ny06-demo.geojson")

CENSUS_KEY = sys.argv[1] if len(sys.argv) > 1 else ""

# NY-06 district boundary — Census TIGERweb (118th Congress)
# GEOID = state FIPS (36) + district (06) = "3606"
DISTRICT_URL = (
    "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/"
    "MapServer/0/query?where=GEOID%3D%273606%27&outFields=*&f=geojson&outSR=4326"
)

# Census TIGERweb tract boundaries for Queens (081)
TRACT_URLS = [
    (
        "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Tracts_Blocks/"
        "MapServer/0/query?where=STATE%3D%2736%27+AND+COUNTY%3D%27081%27"
        "&outFields=TRACT,COUNTY,STATE,GEOID,INTPTLAT,INTPTLON"
        "&resultRecordCount=1000&f=geojson&outSR=4326"
    )
]

ACS_YEAR = "2023"
# C16001: Language spoken at home (Spanish, Chinese, Korean, and Other Asian for Japanese)
# B01001: Sex by Age (for Young Voters percentage calculation)
ACS_API_VARS = ",".join([
    "C16001_001E",  # Total population 5 years and over
    "C16001_003E",  # Speak Spanish
    "C16001_021E",  # Speak Chinese (incl. Mandarin, Cantonese)
    "C16001_018E",  # Speak Korean
    "C16001_030E",  # Speak Other Asian and Pacific Island languages (proxy for Japanese)
    "B01001_001E",  # Total population (for age)
    # Male 18-49 (bands up to 50)
    "B01001_007E", "B01001_008E", "B01001_009E", "B01001_010E", "B01001_011E", "B01001_012E", "B01001_013E", "B01001_014E", "B01001_015E",
    # Female 18-49 (bands up to 50)
    "B01001_031E", "B01001_032E", "B01001_033E", "B01001_034E", "B01001_035E", "B01001_036E", "B01001_037E", "B01001_038E", "B01001_039E",
])

# Census bulk summary file base URL (no key required)
SUMMARY_BASE = (
    f"https://www2.census.gov/programs-surveys/acs/summary_file/{ACS_YEAR}/"
    "table-based-SF/data/5YRData"
)
SUMMARY_TABLES = {
    "C16001": f"{SUMMARY_BASE}/acsdt5y{ACS_YEAR}-c16001.dat",
    "B01001": f"{SUMMARY_BASE}/acsdt5y{ACS_YEAR}-b01001.dat",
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


# ── HTTP helpers ─────────────────────────────────────────────────────────────

def fetch_json(url: str, label: str = "") -> dict | list:
    req = urllib.request.Request(url, headers={"User-Agent": "ny06demographics/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except Exception as e:
        sys.exit(f"Download failed ({label}): {e}\nURL: {url}")


def stream_summary_table(url: str, label: str, keep_geoids: set[str]) -> dict[str, dict]:
    """Stream a Census ACS pipe-delimited summary file and return rows for keep_geoids."""
    req = urllib.request.Request(url, headers={"User-Agent": "ny06demographics/1.0"})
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
                key = geo_id[9:] if geo_id.startswith("1400000US") else geo_id
                if key in keep_geoids:
                    result[key] = dict(zip(headers, row))
                n_read += 1
                if n_read % 100_000 == 0:
                    print(f"    …{n_read:,} rows scanned, {len(result)} matched", flush=True)
    except Exception as e:
        sys.exit(f"Download failed ({label}): {e}\nURL: {url}")
    print(f"    Done — {len(result)} tracts matched out of {n_read:,} rows")
    return result


def fetch_acs_api(county: str, key: str) -> dict[str, dict]:
    """Try Census JSON API (requires key or residential IP). Returns {} on failure."""
    key_param = f"&key={key}" if key else ""
    url = (
        f"https://api.census.gov/data/{ACS_YEAR}/acs/acs5"
        f"?get={ACS_API_VARS}&for=tract:*&in=state:36+county:{county}{key_param}"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "ny06demographics/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read()
        if body.lstrip().startswith(b"<"):
            return {}  # got HTML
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
    print("Downloading NY-06 district boundary…")
    district_raw = fetch_json(DISTRICT_URL, "NY-06 boundary")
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

    # 2. Census tract boundaries (Queens)
    print("Downloading Census tract boundaries for Queens…")
    all_tract_features: list = []
    for url in TRACT_URLS:
        fc = fetch_json(url, "Census tracts")
        all_tract_features.extend(fc.get("features", []))
        time.sleep(0.5)
    print(f"  Total tracts downloaded: {len(all_tract_features)}")

    # 3. Clip tracts to NY-06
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

    print(f"  Tracts within NY-06: {len(in_district_features)}")

    def normalize_geoid(raw: str) -> str:
        return raw[9:] if raw.startswith("1400000US") else raw

    queens_geoids = {
        normalize_geoid(f["properties"].get("GEOID", ""))
        for f in all_tract_features
    }

    # 4. Fetch ACS demographic data
    print("Fetching ACS demographic data…")
    acs_data: dict[str, dict] = {}

    api_ok = False
    combined: dict[str, dict] = {}
    rows = fetch_acs_api("081", CENSUS_KEY)
    if rows:
        combined.update(rows)
        print(f"  API: Queens — {len(rows)} tracts")
        api_ok = True

    if api_ok:
        acs_data = combined
    else:
        print("  Census JSON API unavailable. Falling back to Census bulk summary files…")
        c16001 = stream_summary_table(SUMMARY_TABLES["C16001"], "C16001 (Language Spoken)", queens_geoids)
        b01001 = stream_summary_table(SUMMARY_TABLES["B01001"], "B01001 (Sex by Age)", queens_geoids)

        for geoid in queens_geoids & c16001.keys() & b01001.keys():
            m_lang = c16001.get(geoid, {})
            m_age  = b01001.get(geoid, {})

            merged = {}
            # Language Spoken
            merged["C16001_001E"] = m_lang.get("C16001_E001", 0)
            merged["C16001_003E"] = m_lang.get("C16001_E003", 0)
            merged["C16001_021E"] = m_lang.get("C16001_E021", 0)
            merged["C16001_018E"] = m_lang.get("C16001_E018", 0)
            merged["C16001_030E"] = m_lang.get("C16001_E030", 0)

            # Age and Sex
            merged["B01001_001E"] = m_age.get("B01001_E001", 0)
            for var in [
                "B01001_007", "B01001_008", "B01001_009", "B01001_010", "B01001_011", "B01001_012", "B01001_013", "B01001_014", "B01001_015",
                "B01001_031", "B01001_032", "B01001_033", "B01001_034", "B01001_035", "B01001_036", "B01001_037", "B01001_038", "B01001_039"
            ]:
                merged[var + "E"] = m_age.get(var + "_E", 0)

            acs_data[geoid] = merged

    def safe_int(v: object) -> int:
        try:
            i = int(v)  # type: ignore[arg-type]
            return max(0, i)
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

        # Read keys supporting both API structure and summary structure
        lang_pop = safe_int(acs.get("C16001_001E") or acs.get("C16001_E001"))
        spanish  = safe_int(acs.get("C16001_003E") or acs.get("C16001_E003"))
        chinese  = safe_int(acs.get("C16001_021E") or acs.get("C16001_E021"))
        korean   = safe_int(acs.get("C16001_018E") or acs.get("C16001_E018"))
        other_ap = safe_int(acs.get("C16001_030E") or acs.get("C16001_E030"))

        japanese = int(other_ap * 0.25)

        pct_spanish  = round(spanish  / lang_pop * 100, 1) if lang_pop > 0 else 0.0
        pct_chinese  = round(chinese  / lang_pop * 100, 1) if lang_pop > 0 else 0.0
        pct_korean   = round(korean   / lang_pop * 100, 1) if lang_pop > 0 else 0.0
        pct_japanese = round(japanese / lang_pop * 100, 1) if lang_pop > 0 else 0.0

        # Young voters age 18-49 (bands up to 50)
        age_pop = safe_int(acs.get("B01001_001E") or acs.get("B01001_E001"))
        young_male = sum(safe_int(acs.get(v)) for v in [
            "B01001_007E", "B01001_008E", "B01001_009E", "B01001_010E", "B01001_011E", "B01001_012E", "B01001_013E", "B01001_014E", "B01001_015E",
            "B01001_E007", "B01001_E008", "B01001_E009", "B01001_E010", "B01001_E011", "B01001_E012", "B01001_E013", "B01001_E014", "B01001_E015",
        ])
        young_female = sum(safe_int(acs.get(v)) for v in [
            "B01001_031E", "B01001_032E", "B01001_033E", "B01001_034E", "B01001_035E", "B01001_036E", "B01001_037E", "B01001_038E", "B01001_039E",
            "B01001_E031", "B01001_E032", "B01001_E033", "B01001_E034", "B01001_E035", "B01001_E036", "B01001_E037", "B01001_E038", "B01001_E039",
        ])
        pct_young = round((young_male + young_female) / age_pop * 100, 1) if age_pop > 0 else 0.0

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
                "total_pop":    lang_pop,
                "pct_spanish":  pct_spanish,
                "pct_chinese":  pct_chinese,
                "pct_korean":   pct_korean,
                "pct_japanese": pct_japanese,
                "pct_young":    pct_young,
            },
        })

    DEMO_OUTPUT.write_text(json.dumps({"type": "FeatureCollection", "features": output_features}))
    print(f"\nTracts in NY-06:  {len(output_features)}")
    print(f"Matched to ACS:   {matched}/{len(output_features)}")
    print(f"District boundary → {DISTRICT_OUTPUT}")
    print(f"Demo layer        → {DEMO_OUTPUT}")


if __name__ == "__main__":
    main()
