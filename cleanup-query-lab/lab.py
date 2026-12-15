"""A batched DELETE that isn't batched, because AND binds tighter than OR.

Run: python lab.py      (Python 3.11+, standard library only)
"""
import sqlite3
import sys
import time

ROWS, CHUNK, KEEP_AFTER = 200_000, 10_000, 150_000     # rows up to 150,000 are expired

BROKEN = "ts < :cutoff OR id <= :min_keep AND id >= :lo AND id < :hi"
FIXED = "(ts < :cutoff OR id <= :min_keep) AND id >= :lo AND id < :hi"


def build(indexed, expired):
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.execute(f"CREATE TABLE logs (id INTEGER {'PRIMARY KEY' if indexed else ''}, ts INTEGER, message TEXT)")
    db.execute("BEGIN")
    # ts equals the id, so "older" simply means "smaller". Without expired rows, all are newer than the cutoff.
    shift = 0 if expired else ROWS
    db.executemany("INSERT INTO logs VALUES (?, ?, ?)", ((i, i + shift, "x" * 60) for i in range(1, ROWS + 1)))
    db.execute("COMMIT")
    return db


def clean(db, where):
    """Walk the ids in chunks, like a cleanup job does. Returns what each chunk cost."""
    args = {"cutoff": KEEP_AFTER, "min_keep": 0}
    plan = db.execute("EXPLAIN QUERY PLAN DELETE FROM logs WHERE " + where, {**args, "lo": 1, "hi": 2}).fetchone()[3]
    deleted, work = [], 0

    def tick():
        nonlocal work
        work += 1
        return 0

    db.set_progress_handler(tick, 1000)                # counts database steps, in thousands
    start = time.perf_counter()
    for lo in range(1, ROWS + 1, CHUNK):
        deleted.append(db.execute("DELETE FROM logs WHERE " + where, {**args, "lo": lo, "hi": lo + CHUNK}).rowcount)
    seconds = time.perf_counter() - start
    db.set_progress_handler(None, 0)
    left = db.execute("SELECT count(*) FROM logs").fetchone()[0]
    return {"plan": plan, "biggest": max(deleted), "total": sum(deleted), "left": left, "work": work, "seconds": seconds}


def row(name, r):
    print(f"  {name:<30} {r['biggest']:>13,} {r['total']:>9,} {r['work']:>8,}k {r['seconds']:>8.2f}s   {r['plan']}")


def main():
    results = {}
    for expired in (True, False):
        print(f"\n{'150,000 of 200,000 rows are expired' if expired else 'NOTHING is expired, so there is nothing to delete'}"
              f" (chunk size {CHUNK:,})")
        print(f"  {'':<30} {'biggest chunk':>13} {'deleted':>9} {'db steps':>9} {'time':>9}   plan")
        for name, where, indexed in (("broken", BROKEN, True), ("fixed", FIXED, True), ("fixed, but no index on id", FIXED, False)):
            r = results[expired, name] = clean(build(indexed, expired), where)
            row(name, r)

    checks = {
        "the broken query deletes everything in one chunk": results[True, "broken"]["biggest"] == KEEP_AFTER - 1,
        "the fixed query never goes over the chunk size": results[True, "fixed"]["biggest"] <= CHUNK,
        "both end with the same rows": results[True, "broken"]["left"] == results[True, "fixed"]["left"],
        "with nothing to delete, broken does over 5x the work": results[False, "broken"]["work"] > 5 * results[False, "fixed"]["work"],
        "without an index, the fix still scans the table": results[False, "fixed, but no index on id"]["plan"].startswith("SCAN"),
    }
    print()
    for text, ok in checks.items():
        print(f"  [{'ok' if ok else 'FAILED'}] {text}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
