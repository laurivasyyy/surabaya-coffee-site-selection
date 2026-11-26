"""Cut Surabaya's 31 kecamatan out of the HDX COD-AB Indonesia admin-3 file.

Input : data/raw/boundaries/idn_admin_boundaries/idn_admin3.geojson  (whole country, ~290 MB, gitignored)
Output: data/processed/surabaya_kecamatan.geojson  (31 polygons, small, publishable with HDX attribution)
"""
from pathlib import Path

import geopandas as gpd
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "raw" / "boundaries" / "idn_admin_boundaries" / "idn_admin3.geojson"
OUT = ROOT / "data" / "processed" / "surabaya_kecamatan.geojson"
KELURAHAN = ROOT / "data" / "manual" / "search_kelurahan.csv"


def key(name):
    return "".join(str(name).lower().split())


g = gpd.read_file(SRC)
sby = g.loc[g["adm2_name"] == "Kota Surabaya", ["adm3_name", "adm3_pcode", "area_sqkm", "valid_on", "geometry"]].copy()

# project spelling (same rule as prepare_population.py)
official = {key(k): k for k in pd.read_csv(KELURAHAN)["kecamatan"].dropna().unique()}
sby["kecamatan"] = sby["adm3_name"].map(lambda k: official.get(key(k)))
unmatched = sby.loc[sby["kecamatan"].isna(), "adm3_name"].tolist()
assert not unmatched, f"boundary names not in the project list: {unmatched}"
assert len(sby) == 31 and sby["kecamatan"].is_unique, "expected 31 unique kecamatan"

sby = sby.rename(columns={"adm3_pcode": "pcode"})[["kecamatan", "pcode", "area_sqkm", "valid_on", "geometry"]]
sby.sort_values("kecamatan").to_file(OUT, driver="GeoJSON")
print(f"wrote {len(sby)} kecamatan to {OUT.relative_to(ROOT)} ({OUT.stat().st_size / 1e6:.1f} MB), "
      f"area {sby['area_sqkm'].sum():.0f} km2; boundary version valid_on {sby['valid_on'].iloc[0]}")
