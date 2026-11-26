from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "manual" / "penduduk-surabaya-per-kecamatan-2025.csv"
OUT = ROOT / "data" / "manual" / "population_kecamatan.csv"
KELURAHAN = ROOT / "data" / "manual" / "search_kelurahan.csv"
YEAR = 2025


def key(name):
    """Spelling-insensitive key: 'Karang Pilang' and 'Karangpilang' both -> 'karangpilang'."""
    return "".join(str(name).lower().split())

bps = pd.read_csv(SRC, encoding="utf-8-sig", skiprows=4, header=None,
                  names=["kecamatan", "male", "female", "population"])
bps["kecamatan"] = bps["kecamatan"].str.strip()

# 3: separate the city total and use it as a check
is_total = bps["kecamatan"].str.lower().eq("kota surabaya")
city_total = int(bps.loc[is_total, "population"].iloc[0])
bps = bps.loc[~is_total].copy()

# 4: project spelling, taken from the kecamatan list used for the searches
official = {key(k): k for k in pd.read_csv(KELURAHAN)["kecamatan"].dropna().unique()}
bps["kecamatan_project"] = bps["kecamatan"].map(lambda k: official.get(key(k)))
unmatched = bps.loc[bps["kecamatan_project"].isna(), "kecamatan"].tolist()
assert not unmatched, f"kecamatan not in the project list: {unmatched}"

renamed = bps.loc[bps["kecamatan"] != bps["kecamatan_project"], ["kecamatan", "kecamatan_project"]]

# checks: 31 districts, no duplicates, male + female = total, districts add up to the city
assert len(bps) == 31, f"expected 31 kecamatan, got {len(bps)}"
assert bps["kecamatan_project"].is_unique, "duplicate kecamatan after renaming"
assert (bps["male"] + bps["female"] == bps["population"]).all(), "male + female != total on some row"
assert bps["population"].sum() == city_total, f"districts sum {bps['population'].sum():,} != city {city_total:,}"

# 5: tidy output
out = (bps.assign(kecamatan=bps["kecamatan_project"], population_year=YEAR)
          [["kecamatan", "population", "population_year"]]
          .sort_values("kecamatan"))
out.to_csv(OUT, index=False)

print(f"wrote {len(out)} rows to {OUT.relative_to(ROOT)}; total {out['population'].sum():,} = city total {city_total:,}")
if len(renamed):
    print("renamed to project spelling:\n" + renamed.to_string(index=False))
