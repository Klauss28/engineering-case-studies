"""Why "database is locked" appears, and which setting fixes which cause.

Run: python lab.py      (Python 3.11+, standard library only)
"""
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

WORKERS, ROUNDS = 24, 10


def run(name, journal, timeout, begin):
    """24 connections share one cache file. Each reads for a moment, then writes one row."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "cache.db"
        db = sqlite3.connect(path, isolation_level=None)
        db.execute(f"PRAGMA journal_mode={journal}")
        db.execute("CREATE TABLE cache (id INTEGER PRIMARY KEY, value TEXT)")
        db.executemany("INSERT INTO cache (value) VALUES (?)", [("seed",)] * 100)
        locked, saved, guard = 0, 0, threading.Lock()
        go = threading.Barrier(WORKERS)

        def worker():
            nonlocal locked, saved
            c = sqlite3.connect(path, timeout=timeout, isolation_level=None)
            c.execute("PRAGMA synchronous=NORMAL")
            go.wait()
            for _ in range(ROUNDS):
                try:
                    if begin:                                   # read and write in ONE transaction
                        c.execute(begin)
                        c.execute("SELECT count(*) FROM cache").fetchone()
                        time.sleep(0.002)
                        c.execute("INSERT INTO cache (value) VALUES ('new')")
                        c.execute("COMMIT")
                    else:                                       # a slow read, then a separate write
                        rows = c.execute("SELECT * FROM cache")
                        rows.fetchone()
                        time.sleep(0.01)                        # the client is still reading
                        rows.close()
                        c.execute("INSERT INTO cache (value) VALUES ('new')")
                    with guard:
                        saved += 1
                except sqlite3.OperationalError as e:
                    if "locked" not in str(e):
                        raise
                    if c.in_transaction:
                        c.execute("ROLLBACK")
                    with guard:
                        locked += 1
            c.close()

        start = time.perf_counter()
        threads = [threading.Thread(target=worker) for _ in range(WORKERS)]
        for t in threads: t.start()
        for t in threads: t.join()
        seconds = time.perf_counter() - start
        rows = db.execute("SELECT count(*) FROM cache").fetchone()[0] - 100
        db.close()
    assert rows == saved, "every write that reported success must be in the file"
    print(f"  {name:<44} {locked:>6} {saved:>5}/{WORKERS * ROUNDS} {seconds:>7.2f}s")
    return locked


def main():
    print(f"{WORKERS} connections, {ROUNDS} read+write rounds each\n")
    print(f"  {'':<44} {'locked':>6} {'saved':>9} {'time':>8}")
    print("  Read, then write separately")
    a = run("default journal, wait 0.1 s", "DELETE", 0.1, None)
    b = run("WAL, wait 0.1 s", "WAL", 0.1, None)
    c = run("WAL, wait 10 s", "WAL", 10, None)
    print("  Read and write inside one transaction")
    d = run("WAL, wait 10 s, BEGIN", "WAL", 10, "BEGIN")
    e = run("WAL, wait 10 s, BEGIN IMMEDIATE", "WAL", 10, "BEGIN IMMEDIATE")
    checks = {
        "the default journal gives lock errors": a > 0,
        "WAL gives fewer": b < a,
        "WAL plus a longer wait gives none": c == 0,
        "a plain BEGIN still fails, however long the wait": d > 0,
        "BEGIN IMMEDIATE fixes that": e == 0,
    }
    print()
    for text, ok in checks.items():
        print(f"  [{'ok' if ok else 'FAILED'}] {text}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
