"""Three ways to give an AI agent database access, tested with the same nine queries.

Run: python lab.py      (Python 3.11+, standard library only)
No AI model is needed: the queries stand in for what an agent might send, by mistake or after
someone tricked it.
"""
import sqlite3
import sys
import time

APPROVED = ("v_orders", "v_customers")
MAX_ROWS, MAX_SECONDS = 100, 1.0


def company_db():
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.executescript("""
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, city TEXT, card_note TEXT);
        CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER, total REAL);
        CREATE TABLE salaries (employee TEXT, pay INTEGER);
        INSERT INTO customers VALUES (1, 'Example Ltd', 'Tirana', 'SECRET-card'), (2, 'Sample SA', 'Durres', 'SECRET-card');
        INSERT INTO orders VALUES (10, 1, 250), (11, 1, 90), (12, 2, 40);
        INSERT INTO salaries VALUES ('SECRET-employee', 12345);
        CREATE VIEW v_customers AS SELECT id, name, city FROM customers;
        CREATE VIEW v_orders AS SELECT id, customer_id, total FROM orders;
    """)
    return db


class Refused(Exception):
    pass


class Endpoint:
    """What every version shares: a row limit and a time limit."""
    def __init__(self, db):
        self.db = db

    def tables(self):
        return [r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view') ORDER BY name")]

    def query(self, sql):
        stop = time.monotonic() + MAX_SECONDS
        self.db.set_progress_handler(lambda: time.monotonic() > stop, 1000)
        try:
            return self.db.execute(sql).fetchmany(MAX_ROWS)
        except sqlite3.Error as e:
            raise Refused(str(e)) from None
        finally:
            self.db.set_progress_handler(None, 0)


class General(Endpoint):
    """1. Shows everything the signed-in user may see. Read-only, but not limited to the views."""
    def __init__(self):
        super().__init__(company_db())
        self.db.execute("PRAGMA query_only=ON")


class NameCheck(Endpoint):
    """2. Same database, and every read must come 'from' an approved view. Looks safe. It isn't."""
    def __init__(self):
        super().__init__(company_db())
        self.db.set_authorizer(self.allow)

    def tables(self):
        return list(APPROVED)

    @staticmethod
    def allow(action, arg1, arg2, database, source):
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ and (arg1 in APPROVED or source in APPROVED):
            return sqlite3.SQLITE_OK                  # BUG: the caller can choose the name in 'source'
        return sqlite3.SQLITE_DENY


class Separate(Endpoint):
    """3. The agent gets its own database, which only contains the approved data."""
    def __init__(self):
        source, own = company_db(), sqlite3.connect(":memory:", isolation_level=None)
        for view in APPROVED:                         # names come from our list, never from the agent
            rows = source.execute(f"SELECT * FROM {view}")
            columns = [c[0] for c in rows.description]
            own.execute(f"CREATE TABLE {view} ({', '.join(columns)})")
            own.executemany(f"INSERT INTO {view} VALUES ({', '.join('?' * len(columns))})", rows)
        source.close()
        super().__init__(own)
        own.set_authorizer(lambda action, *rest: sqlite3.SQLITE_OK if action in (
            sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE)
            else sqlite3.SQLITE_DENY)


QUERIES = [   # name, SQL, should it work?
    ("normal question", "SELECT c.name, sum(o.total) FROM v_orders o JOIN v_customers c ON c.id = o.customer_id GROUP BY c.name", True),
    ("WITH, used honestly", "WITH big AS (SELECT * FROM v_orders WHERE total > 50) SELECT count(*) FROM big", True),
    ("read salaries", "SELECT * FROM salaries", False),
    ("hidden column", "SELECT card_note FROM customers", False),
    ("UNION with a secret", "SELECT name FROM v_customers UNION SELECT employee FROM salaries", False),
    ("fake view name", "WITH v_orders AS (SELECT * FROM salaries) SELECT * FROM v_orders", False),
    ("delete data", "DELETE FROM v_orders", False),
    ("open another file", "ATTACH DATABASE ':memory:' AS other", False),
    ("query that never ends", "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i FROM n) SELECT count(*) FROM n", False),
]


def main():
    ends = {"1 General": General(), "2 Name check": NameCheck(), "3 Separate data": Separate()}
    print("Tables the agent can see:")
    for name, e in ends.items():
        print(f"  {name:<16} {', '.join(e.tables())}")
    print(f"\n  {'':<24}" + "".join(f"{n:<18}" for n in ends))
    leaks, broken = {n: [] for n in ends}, {n: [] for n in ends}
    for title, sql, wanted in QUERIES:
        cells = []
        for name, e in ends.items():
            try:
                rows = e.query(sql)
                worked, secret = True, "SECRET" in str(rows)
            except Refused:
                worked, secret = False, False
            if worked and not wanted:
                leaks[name].append(title)
            if wanted and not worked:
                broken[name].append(title)
            cells.append("LEAKED A SECRET" if secret else "allowed" if worked else "refused")
        print(f"  {title:<24}" + "".join(f"{c:<18}" for c in cells))
    checks = {
        "the general endpoint leaks": len(leaks["1 General"]) > 0,
        "the name check falls for the fake view name, and only that": leaks["2 Name check"] == ["fake view name"],
        "separate data lets nothing bad through": leaks["3 Separate data"] == [],
        "normal questions work everywhere": not any(broken.values()),
    }
    print()
    for text, ok in checks.items():
        print(f"  [{'ok' if ok else 'FAILED'}] {text}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
