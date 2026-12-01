"""Give each place in data/interim/places.csv a location and a precision tier.

Steps (run in order):
    python src/locate_places.py match     # plus codes + Overture name match (offline, seconds)
    python src/locate_places.py geocode   # unique streets via Nominatim, 1 request/s, resumable (~70 min)
    python src/locate_places.py combine   # merge, assign precision tier, print the located-share gate
    python src/locate_places.py sample    # 50-place stratified spot-check sheet
    python src/locate_places.py recheck   # fresh 20 exact places, to retest after a rule change

Outputs go to data/interim/ (gitignored: they are derived from the Google listings).

Precision tiers:
    exact        plus code, Overture match (exact name, or fuzzy name on the same street)
    street       nearest house number on the same street in Overture, or a short street
                 (Nominatim road result or Overture street extent, diagonal <= MAX_STREET_KM)
    district     only the district is known (long street, or kecamatan named in the address)
    none         no usable location
    outside      point falls outside the 31 Surabaya kecamatan (Sidoarjo, Gresik): dropped
Grid-grade = exact + street. The 1 km grid models need grid-grade share >= GATE.
"""
import json
import math
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq
from openlocationcode import openlocationcode as olc

ROOT = Path(__file__).resolve().parents[1]
INTERIM = ROOT / "data" / "interim"
PLACES = INTERIM / "places.csv"
OVERTURE = ROOT / "data" / "raw" / "overture_places_surabaya.parquet"
KELURAHAN = ROOT / "data" / "manual" / "search_kelurahan.csv"
STAGE1 = INTERIM / "located_stage1.csv"
STREETS = INTERIM / "streets_to_geocode.csv"
CACHE = INTERIM / "geocode_cache.json"
OUT = INTERIM / "places_located.csv"
OV_STREETS = INTERIM / "overture_streets.csv"
STREET_KEC = INTERIM / "street_kecamatan_shares.csv"
WEIGHTS = INTERIM / "places_kecamatan_weights.csv"
SPOT = INTERIM / "spot_check_50.csv"
KECAMATAN_SHAPES = ROOT / "data" / "processed" / "surabaya_kecamatan.geojson"   # from src/prepare_boundaries.py

CITY_LAT, CITY_LNG = -7.2575, 112.7521          # reference point for short plus codes
BBOX = (112.58, -7.36, 112.86, -7.18)            # lon_min, lat_min, lon_max, lat_max (same as Overture download)
MAX_STREET_KM = 1.0
MAJORITY = 0.8             # a street is "in" one kecamatan when >= 80% of its Overture places are there
MIN_SHARE = 0.1            # split streets: kecamatan holding < 10% of the street are ignored, then weights renormalised
MAX_HOUSE_GAP = -1         # house-number match DISABLED: 66% within 250 m on the plus-code test (KPI needs 80%)
FUZZY_MIN = 90             # rapidfuzz token_set_ratio needed for a same-street name match
GATE = 0.70
# Nominatim result types that are roads. Anything else (a mosque, a bank, a building) is a wrong point for a street.
ROAD_TYPES = {"residential", "tertiary", "secondary", "primary", "trunk", "living_street", "unclassified",
              "service", "road", "pedestrian", "primary_link", "secondary_link", "tertiary_link", "trunk_link"}
USER_AGENT = "surabaya-coffee-site-selection/0.1 (portfolio project; github.com/laurivasyyy)"


def norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", str(s).lower())).strip()


ABBREVIATIONS = {r"Tim\.": "Timur", r"Bar\.": "Barat", r"Sel\.": "Selatan", r"Utr\.": "Utara",
                 r"Gn\.": "Gunung", r"Kp\.": "Kampung", r"Tj\.": "Tanjung", r"Tlk\.": "Teluk",
                 r"Pd\.": "Pondok", r"Ds\.": "Desa", r"Mayjend\.?": "Mayjen", r"Jend\.": "Jenderal",
                 r"Kol\.": "Kolonel", r"Ky\.": "Kyai"}
STOP = r"\s+(?:no\.?|nomor|kav\.?|blok|rt\.?|rw\.?|lt\.?)\b|\s+\d|,"


def expand(s):
    for short, full in ABBREVIATIONS.items():
        s = re.sub(rf"(?<![A-Za-z]){short}(?=\s|$)", full, s)
    return re.sub(r"\s+", " ", s).strip()


def street_of(address):
    """'Jl. Raya Darmo No.5, Wonokromo' -> 'Raya Darmo'; 'Gg. Lebar No.3' -> 'Gang Lebar';
    'Dukuh Kupang XXVIII No.6' -> 'Dukuh Kupang XXVIII'; 'Kendangsari Gg. Lebar' -> 'Kendangsari'."""
    a = str(address)
    m = re.search(r"\b(?:jl|jln|jalan)\.?\s+([^,]+)", a, re.I)
    if m:
        s = re.split(STOP, m.group(1), flags=re.I)[0]
        s = re.split(r"\s+(?:gg|gang)\.?\s", s, flags=re.I)[0]          # main street of a gang address
    else:
        g = re.match(r"\s*(?:gg|gang)\.?\s+([^,]+)", a, re.I)
        if g:                                                              # address starts with the gang itself
            s = "Gang " + re.split(STOP, g.group(1), flags=re.I)[0]
        else:
            # no "Jl.": accept '<name> No.<n>' as a street, only for the first address part
            n = re.match(r"\s*([A-Za-z][A-Za-z .']{3,}?(?:\s+[IVXL]+)?)\s+(?:no\.?|nomor)\s*\d", a, re.I)
            if not n:
                return None
            s = n.group(1)
    s = expand(s).title()
    return s or None


def house_no_of(address):
    """First house number in the address: 'No.25', 'No 25A', 'Jalan Rungkut Barata XI 25' -> 25."""
    a = str(address)
    m = re.search(r"\bno\.?\s*(\d{1,4})", a, re.I) or re.search(r"[A-Za-z]\s+(\d{1,4})\b(?!\s*(?:/|rt|rw))", a.split(",")[0])
    return float(m.group(1)) if m else None


# addresses that name another regency or city: not Surabaya places
OTHER_AREA = re.compile(r"\b(?:regency|kabupaten|kab\.)\b|\b(?!surabaya)[a-z]+ city,", re.I)


def in_bbox(lat, lng):
    return BBOX[1] <= lat <= BBOX[3] and BBOX[0] <= lng <= BBOX[2]


def km(lat1, lng1, lat2, lng2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


# ---------------------------------------------------------------- step 1
def step_match():
    p = pd.read_csv(PLACES)
    p["lat"], p["lng"], p["method"] = float("nan"), float("nan"), None

    # 1a plus codes
    for i, code in p["plus_code"].dropna().items():
        try:
            a = olc.decode(olc.recoverNearest(code, CITY_LAT, CITY_LNG))
            p.loc[i, ["lat", "lng", "method"]] = [a.latitudeCenter, a.longitudeCenter, "plus_code"]
        except Exception:
            pass

    # 1b Overture: same normalised name, accepted only when unambiguous
    o = pq.read_table(OVERTURE, columns=["id", "names", "addresses", "geometry"]).to_pandas()
    o["n"] = o["names"].map(lambda d: norm((d or {}).get("primary", "")))
    # addr: all address lines, lowercased, for "does it mention this street" checks
    # addr_first: the first address line in its original case, for the street parser (abbreviations are case-sensitive)
    o["addr"] = o["addresses"].map(
        lambda a: " ".join((x.get("freeform") or "") for x in a).lower() if a is not None else "")
    o["addr_first"] = o["addresses"].map(
        lambda a: (a[0].get("freeform") or "") if a is not None and len(a) else "")
    import shapely.wkb
    pts = o["geometry"].map(lambda g: shapely.wkb.loads(bytes(g)))
    o["olat"], o["olng"] = pts.map(lambda g: g.y), pts.map(lambda g: g.x)
    o = o[o["n"] != ""]
    o_groups = {n: g for n, g in o.groupby("n")}
    p_counts = p["name"].map(norm).value_counts()

    for i, r in p[p["method"].isna()].iterrows():
        n = norm(r["name"])
        g = o_groups.get(n)
        if g is None:
            continue
        pick = None
        if len(g) == 1 and p_counts.get(n, 0) == 1:
            pick = g.iloc[0]                                  # unique on both sides
        else:
            s = street_of(r["address"])
            if s:
                hits = g[g["addr"].str.contains(re.escape(s.lower()), na=False)]
                if len(hits) == 1:
                    pick = hits.iloc[0]                       # same name and same street
        if pick is not None:
            p.loc[i, ["lat", "lng", "method"]] = [pick["olat"], pick["olng"], "overture"]

    p["street"] = p["address"].map(street_of)
    p["house_no"] = p["address"].map(house_no_of)

    # Overture as a street gazetteer: its own addresses parsed with the same street rules
    o["street"] = o["addr_first"].map(lambda a: street_of(a) if a else None)
    o["house_no"] = o["addr_first"].map(lambda a: house_no_of(a) if a else None)
    o_streets = {k: g for k, g in o[o["street"].notna()].groupby("street")}

    from rapidfuzz import fuzz
    for i, r in p[p["method"].isna() & p["street"].notna()].iterrows():
        g = o_streets.get(r["street"])
        if g is None:
            continue
        # 1c same street, near-identical name (unambiguous best)
        scores = g["n"].map(lambda n: fuzz.token_set_ratio(norm(r["name"]), n))
        best = scores.max()
        if best >= FUZZY_MIN and (scores == best).sum() == 1:
            hit = g.loc[scores.idxmax()]
            p.loc[i, ["lat", "lng", "method"]] = [hit["olat"], hit["olng"], "fuzzy"]
            continue
        # 1d same street, nearest house number
        if pd.notna(r["house_no"]):
            h = g[g["house_no"].notna()]
            if len(h):
                gap = (h["house_no"] - r["house_no"]).abs()
                if gap.min() <= MAX_HOUSE_GAP:
                    hit = h.loc[gap.idxmin()]
                    p.loc[i, ["lat", "lng", "method"]] = [hit["olat"], hit["olng"], "house_no"]

    # street extent from Overture: centre and size of each street, used later when Nominatim has no answer
    rows = []
    for k, g in o_streets.items():
        if len(g) >= 3:
            rows.append({"street": k, "n_overture": len(g), "lat": g["olat"].median(), "lng": g["olng"].median(),
                         "diag_km": round(km(g["olat"].min(), g["olng"].min(), g["olat"].max(), g["olng"].max()), 3)})
    pd.DataFrame(rows).to_csv(OV_STREETS, index=False)

    # which kecamatan each street runs through, judged by where its Overture places are
    import geopandas as gpd
    shapes = gpd.read_file(KECAMATAN_SHAPES)[["kecamatan", "geometry"]]
    named = o[o["street"].notna()]
    opts = gpd.GeoDataFrame(named[["street"]], geometry=gpd.points_from_xy(named["olng"], named["olat"]), crs=shapes.crs)
    j = gpd.sjoin(opts, shapes, how="inner", predicate="within")
    shares = j.groupby(["street", "kecamatan"]).size().rename("n").reset_index()
    shares["share"] = shares["n"] / shares.groupby("street")["n"].transform("sum")
    shares.to_csv(STREET_KEC, index=False)

    p.to_csv(STAGE1, index=False)
    todo = p.loc[p["method"].isna() & p["street"].notna(), "street"].value_counts()
    todo.rename_axis("street").reset_index(name="n_places").to_csv(STREETS, index=False)
    print(p["method"].value_counts(dropna=False).to_string())
    print(f"streets to geocode: {len(todo)}  (places waiting on them: {todo.sum()})")


# ---------------------------------------------------------------- step 2
def nominatim(street):
    """Geocode one street. OpenStreetMap splits a long street into many segments and the top result is
    only one of them, so ask for up to 10 results and measure the box that all same-named segments cover."""
    q = urllib.parse.urlencode({
        "q": f"{'' if street.startswith('Gang ') else 'Jalan '}{street}, Surabaya, Jawa Timur, Indonesia",
        "format": "jsonv2", "limit": 10,
        "countrycodes": "id", "viewbox": ",".join(map(str, BBOX)), "bounded": 1})
    req = urllib.request.Request(f"https://nominatim.openstreetmap.org/search?{q}",
                                 headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        res = json.load(resp)
    if not res:
        return {"found": False, "n_parts": 0, "v": 2}      # v marks "asked by the current version", found or not
    roads = [r for r in res if r.get("type") in ROAD_TYPES]
    top = roads[0] if roads else res[0]                    # a road beats a mosque or bank that shares the name
    parts = [r for r in (roads or res) if (r.get("name") or "").lower() == (top.get("name") or "").lower()] or [top]
    boxes = [list(map(float, r["boundingbox"])) for r in parts]       # south, north, west, east
    s, n = min(b[0] for b in boxes), max(b[1] for b in boxes)
    w, e = min(b[2] for b in boxes), max(b[3] for b in boxes)
    return {"found": True, "lat": float(top["lat"]), "lng": float(top["lon"]),
            "diag_km": round(km(s, w, n, e), 3), "n_parts": len(parts),
            "type": top.get("type"), "display": top.get("display_name"), "v": 2}


def step_geocode():
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    streets = pd.read_csv(STREETS)["street"].tolist()
    def needs_query(s):
        g = cache.get(s)
        if g is None or "n_parts" not in g:
            return True                                     # never asked, or asked by the one-segment version
        if g.get("v") == 2:
            return False
        return (not g.get("found")) or g.get("type") not in ROAD_TYPES   # v1 misses and non-roads: ask again
    todo = [s for s in streets if needs_query(s)]
    print(f"{len(streets)} streets, {len(cache)} cached, {len(todo)} to go (~{len(todo) // 60} min)")
    for k, s in enumerate(todo, 1):
        try:
            cache[s] = nominatim(s)
        except Exception as ex:                      # network hiccup: keep going, retry next run
            print(f"  skip {s!r}: {ex}")
        if k % 25 == 0 or k == len(todo):  # save often so a stop loses at most 25 answers
            CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=0))
            print(f"  {k}/{len(todo)}")
        time.sleep(1.1)                              # Nominatim usage policy: max 1 request per second
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=0))


# ---------------------------------------------------------------- step 3
# Fixed output layout: sql/02_load_raw.sql loads this file by position, so change both together.
OUT_COLUMNS = ["place_key", "name", "category", "reviews", "address", "plus_code", "price_band",
               "status_at_collection", "n_search_batches", "lat", "lng", "method", "street", "street_diag_km",
               "street_type", "precision", "kecamatan", "kecamatan_source"]


def step_combine():
    p = pd.read_csv(STAGE1)
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    p["street_diag_km"] = float("nan")
    p["street_type"] = None
    p["kecamatan_geocoder"] = None
    kec = sorted(pd.read_csv(KELURAHAN)["kecamatan"].dropna().unique(), key=len, reverse=True)
    def kec_in(text):
        t = str(text).lower()
        return next((k for k in kec if k.lower() in t), None)
    ov = pd.read_csv(OV_STREETS).set_index("street") if OV_STREETS.exists() else pd.DataFrame()

    # Address agreement (added 27 Nov after the spot check): a name match to Overture is only kept if the point
    # lies on the street written in the address (within half the street's length + 250 m of its centre).
    # Catches generic names like "Toko Aisyah" matched to a different shop 12 km away.
    def agrees(r):
        refs = []
        g = cache.get(r["street"])
        if g and g.get("found") and g.get("type") in ROAD_TYPES:
            refs.append((g["lat"], g["lng"], g["diag_km"]))
        if r["street"] in ov.index:
            v = ov.loc[r["street"]]
            refs.append((v["lat"], v["lng"], v["diag_km"]))
        if not refs:
            return True                                    # nothing to compare with: keep the match
        return any(km(r["lat"], r["lng"], a, b) <= d / 2 + 0.25 for a, b, d in refs)
    name_match = p["method"].isin(["overture", "fuzzy"]) & p["street"].notna()
    rejected = name_match & ~p[name_match].apply(agrees, axis=1).reindex(p.index, fill_value=True)
    p.loc[rejected, ["lat", "lng", "method"]] = [float("nan"), float("nan"), None]
    print(f"name matches rejected by address agreement: {int(rejected.sum())}")

    for i, r in p[p["method"].isna() & p["street"].notna()].iterrows():
        g = cache.get(r["street"])
        nominatim_ok = bool(g and g.get("found") and in_bbox(g["lat"], g["lng"]) and g.get("type") in ROAD_TYPES
                            and g["diag_km"] <= MAX_STREET_KM)
        if g and g.get("found") and in_bbox(g["lat"], g["lng"]):
            p.loc[i, "kecamatan_geocoder"] = kec_in(g.get("display"))
        if nominatim_ok:
            p.loc[i, ["lat", "lng", "method", "street_diag_km", "street_type"]] = [
                g["lat"], g["lng"], "street", g["diag_km"], g.get("type")]
        elif r["street"] in ov.index:                       # Nominatim missed or too long: try Overture's view
            v = ov.loc[r["street"]]
            p.loc[i, ["lat", "lng", "method", "street_diag_km", "street_type"]] = [
                v["lat"], v["lng"], "ov_street", v["diag_km"], "overture"]
        elif g and g.get("found") and in_bbox(g["lat"], g["lng"]):
            p.loc[i, ["lat", "lng", "method", "street_diag_km", "street_type"]] = [
                g["lat"], g["lng"], "street", g["diag_km"], g.get("type")]

    p["precision"] = "none"
    p.loc[p["method"].isin(["plus_code", "overture", "fuzzy"]), "precision"] = "exact"
    p.loc[p["method"] == "house_no", "precision"] = "street"
    is_road = p["street_type"].isin(ROAD_TYPES | {"overture"})
    is_line = p["method"].isin(["street", "ov_street"])
    p.loc[is_line & is_road & (p["street_diag_km"] <= MAX_STREET_KM), "precision"] = "street"
    p.loc[is_line & ~((p["street_diag_km"] <= MAX_STREET_KM) & is_road), "precision"] = "district"
    # points outside the study box are not Surabaya places
    outside = p["lat"].notna() & ~p.apply(lambda r: pd.isna(r["lat"]) or in_bbox(r["lat"], r["lng"]), axis=1)
    p.loc[outside, "precision"] = "none"

    # kecamatan for points: by location inside the 31 kecamatan polygons (most reliable source)
    import geopandas as gpd
    shapes = gpd.read_file(KECAMATAN_SHAPES)[["kecamatan", "geometry"]]
    has_pt = p["precision"].isin(["exact", "street"])
    pts = gpd.GeoDataFrame(p.loc[has_pt, []], geometry=gpd.points_from_xy(p.loc[has_pt, "lng"], p.loc[has_pt, "lat"]),
                           crs=shapes.crs)
    joined = gpd.sjoin(pts, shapes, how="left", predicate="within")
    joined = joined[~joined.index.duplicated()]
    p["kecamatan_boundary"] = joined["kecamatan"].reindex(p.index)
    # a point inside the box but outside all 31 kecamatan is in Sidoarjo or Gresik: not a Surabaya place
    p.loc[has_pt & p["kecamatan_boundary"].isna(), "precision"] = "outside"

    # kecamatan for the rest: address text first, else the geocoder's answer
    p["kecamatan_text"] = p["address"].map(kec_in)
    p["kecamatan"] = p["kecamatan_boundary"].fillna(p["kecamatan_text"]).fillna(p["kecamatan_geocoder"])
    p["kecamatan_source"] = None
    # addresses naming another regency or city are out of scope, whatever else we found
    other_area = p["address"].astype(str).str.contains(OTHER_AREA)
    for col, label in [("kecamatan_geocoder", "geocoder"), ("kecamatan_text", "address"), ("kecamatan_boundary", "boundary")]:
        p.loc[p[col].notna(), "kecamatan_source"] = label          # later labels win, same order as the fillna above reversed
    p.loc[(p["precision"] == "none") & p["kecamatan"].notna(), "precision"] = "district"
    p.loc[other_area, "precision"] = "outside"
    # a district-tier place without a kecamatan cannot be counted anywhere
    p.loc[(p["precision"] == "district") & p["kecamatan"].isna(), "precision"] = "none"
    # long-street and non-road points must not be used as points
    p.loc[p["precision"].isin(["district", "none", "outside"]), ["lat", "lng"]] = float("nan")
    p.loc[p["precision"] == "outside", ["kecamatan", "kecamatan_source"]] = None

    # Long streets cross kecamatan borders, and the geocoder names the kecamatan of one segment only.
    # For district-tier places labelled by the geocoder, use the street's spread over kecamatan instead (27 Nov).
    sk = pd.read_csv(STREET_KEC)
    sk = sk[sk["share"] >= MIN_SHARE].copy()
    sk["share"] = sk["share"] / sk.groupby("street")["share"].transform("sum")
    top = sk.sort_values("share", ascending=False).drop_duplicates("street").set_index("street")
    redo = (p["precision"] == "district") & (p["kecamatan_source"] == "geocoder") & p["street"].isin(top.index)
    p.loc[redo, "kecamatan"] = p.loc[redo, "street"].map(top["kecamatan"])
    split = redo & (p["street"].map(top["share"]) < MAJORITY)
    p.loc[redo & ~split, "kecamatan_source"] = "street"
    p.loc[split, "kecamatan_source"] = "split"

    # one row per place and kecamatan; weights add up to 1 per place (split places spread by street share)
    single = p[p["kecamatan"].notna() & (p["kecamatan_source"] != "split")][["place_key", "kecamatan", "kecamatan_source"]]
    single = single.assign(weight=1.0)
    multi = p.loc[split, ["place_key", "street"]].merge(sk, on="street")[["place_key", "kecamatan", "share"]]
    multi = multi.rename(columns={"share": "weight"}).assign(kecamatan_source="split")
    w = pd.concat([single, multi])[["place_key", "kecamatan", "weight", "kecamatan_source"]]
    w["weight"] = w["weight"].round(4)
    assert (w.groupby("place_key")["weight"].sum().sub(1).abs() < 0.001).all(), "weights must add up to 1 per place"
    w.to_csv(WEIGHTS, index=False)
    print(f"kecamatan for district tier: {int((redo & ~split).sum())} by street majority, {int(split.sum())} split across kecamatan")

    p = p[OUT_COLUMNS]
    p.to_csv(OUT, index=False)
    t = p["precision"].value_counts().reindex(["exact", "street", "district", "none", "outside"]).fillna(0).astype(int)
    share = (t / len(p) * 100).round(1)
    print(pd.DataFrame({"places": t, "share_%": share}).to_string())
    in_scope = len(p) - t["outside"]
    grid = (t["exact"] + t["street"]) / in_scope
    print(p.loc[p["precision"].isin(["exact", "street"]), "method"].value_counts().to_string())
    print(f"\ngrid-grade share of in-scope places ({in_scope:,}): {grid:.1%}  -> {'PASS: 1 km grid' if grid >= GATE else 'FAIL: district level'} (gate {GATE:.0%})")
    if not cache:
        print("note: geocode cache is empty, run the geocode step before trusting this gate")


# ---------------------------------------------------------------- step 4
def step_sample(plan=(("exact", 20), ("street", 20), ("district", 10)), seed=42, out=None):
    p = pd.read_csv(OUT)
    parts = []
    for tier, n in plan:
        g = p[p["precision"] == tier]
        parts.append(g.sample(min(n, len(g)), random_state=seed))
    s = pd.concat(parts)[["place_key", "name", "address", "precision", "method", "lat", "lng", "kecamatan"]]
    s["checked_on"] = ""        # e.g. openstreetmap.org
    s["within_250m"] = ""       # yes / no / unknown  (district rows: is the district right? yes / no)
    s["note"] = ""
    out = out or SPOT
    s.to_csv(out, index=False)
    print(f"wrote {len(s)} rows to {out.relative_to(ROOT)}")


def step_recheck():
    """Fresh 20 exact places (new seed, none from the first sheet) to test the address-agreement rule."""
    first = set(pd.read_csv(SPOT)["place_key"])
    p = pd.read_csv(OUT)
    g = p[(p["precision"] == "exact") & ~p["place_key"].isin(first)]
    s = g.sample(20, random_state=2026)[["place_key", "name", "address", "precision", "method", "lat", "lng", "kecamatan"]]
    s["checked_on"], s["within_250m"], s["note"] = "", "", ""
    out = INTERIM / "spot_check_exact_retest.csv"
    s.to_csv(out, index=False)
    print(f"wrote {len(s)} rows to {out.relative_to(ROOT)}")


if __name__ == "__main__":
    steps = {"match": step_match, "geocode": step_geocode, "combine": step_combine, "sample": step_sample,
             "recheck": step_recheck}
    if len(sys.argv) != 2 or sys.argv[1] not in steps:
        sys.exit(__doc__)
    steps[sys.argv[1]]()
