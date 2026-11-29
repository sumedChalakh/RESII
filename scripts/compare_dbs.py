import sqlite3
import os
import datetime

def inspect_db(path):
    print(f"=== DB: {path} ===")
    if not os.path.exists(path):
        print("FILE NOT FOUND")
        return {}
    stat = os.stat(path)
    print("Size:", stat.st_size, "bytes")
    print("Modified:", datetime.datetime.fromtimestamp(stat.st_mtime).isoformat())
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    cur = conn.cursor()
    cur.execute("SELECT name, sql FROM sqlite_master WHERE type='table' ORDER BY name;")
    tables = cur.fetchall()
    table_counts = {}
    print(f"Tables ({len(tables)}):")
    for name, ddl in tables:
        if name.startswith("sqlite_"):
            continue
        try:
            cur.execute(f'SELECT COUNT(*) FROM "{name}";')
            cnt = cur.fetchone()[0]
            table_counts[name] = cnt
            print(f"  {name}: {cnt}")
        except Exception as e:
            table_counts[name] = f"ERROR: {e}"
            print(f"  {name}: ERROR {e}")
    conn.close()
    return table_counts

if __name__ == "__main__":
    t1 = inspect_db("rezifi.db")
    print()
    t2 = inspect_db("data/resii.db")
    print("\n=== COMPARISON SUMMARY ===")
    all_tables = sorted(set(list(t1.keys()) + list(t2.keys())))
    print(f"{'Table':<30} | {'rezifi.db':<12} | {'data/resii.db':<12}")
    print("-" * 60)
    for t in all_tables:
        c1 = str(t1.get(t, "MISSING"))
        c2 = str(t2.get(t, "MISSING"))
        print(f"{t:<30} | {c1:<12} | {c2:<12}")
