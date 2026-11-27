import os
import re
import sys
from pathlib import Path

import pymssql
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
GO_LINE = re.compile(r"^\s*GO\s*$", re.IGNORECASE | re.MULTILINE)


def batches(sql_text):
    return [b.strip() for b in GO_LINE.split(sql_text) if b.strip()]


def first_code_line(batch):
    for line in batch.splitlines():
        s = line.strip()
        if s and not s.startswith("--") and not s.startswith("/*"):
            return s[:80]
    return batch.splitlines()[0][:80]


def print_table(cursor):
    cols = [c[0] or "(no name)" for c in cursor.description]
    rows = cursor.fetchall()
    shown = [[("NULL" if v is None else str(v)) for v in r] for r in rows[:30]]
    widths = [max([len(c)] + [len(r[i]) for r in shown]) for i, c in enumerate(cols)]
    print("  " + "  ".join(c.ljust(w) for c, w in zip(cols, widths)))
    print("  " + "  ".join("-" * w for w in widths))
    for r in shown:
        print("  " + "  ".join(v.ljust(w) for v, w in zip(r, widths)))
    extra = f" (showing 30)" if len(rows) > 30 else ""
    print(f"  ({len(rows)} rows{extra})\n")


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    path = Path(sys.argv[1])
    load_dotenv(ROOT / ".env")
    conn = pymssql.connect(server=os.getenv("DB_HOST", "localhost"), port=int(os.getenv("DB_PORT", "1433")),
                           user=os.getenv("DB_USER"), password=os.getenv("DB_PASSWORD"), autocommit=True)
    cursor = conn.cursor()
    parts = batches(path.read_text(encoding="utf-8"))
    print(f"{path}: {len(parts)} batches\n")
    for n, batch in enumerate(parts, 1):
        print(f"[batch {n}/{len(parts)}] {first_code_line(batch)}")
        try:
            cursor.execute(batch)
            while True:
                if cursor.description:
                    print_table(cursor)
                if not cursor.nextset():
                    break
        except pymssql.Error as ex:
            print(f"\nFAILED in batch {n}: {ex}")
            conn.close()
            sys.exit(1)
    conn.close()
    print("done: all batches ran")


if __name__ == "__main__":
    main()
