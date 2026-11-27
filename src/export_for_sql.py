from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "interim" / "sql_load"
FILES = {
    "places_located.csv": ROOT / "data" / "interim" / "places_located.csv",
    "places_kecamatan_weights.csv": ROOT / "data" / "interim" / "places_kecamatan_weights.csv",
    "population_kecamatan.csv": ROOT / "data" / "manual" / "population_kecamatan.csv",
}

OUT_DIR.mkdir(parents=True, exist_ok=True)
for name, src in FILES.items():
    df = pd.read_csv(src, dtype=str, keep_default_na=False)       # as text: no "258" -> "258.0" surprises
    out = OUT_DIR / name
    df.to_csv(out, index=False, encoding="utf-16", lineterminator="\n")   # utf-16 LE with BOM; LF only: on Linux ROWTERMINATOR '\n' is LF
    print(f"{name:32} {len(df):>6,} rows -> {out.relative_to(ROOT)}")

print("\nnext: docker cp data/interim/sql_load/. sql_server_container:/var/opt/mssql/import/")
