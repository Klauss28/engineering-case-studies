# "Database is locked": three causes that look the same

**Type:** SQLite concurrency. **Based on:** a real case, anonymized and rebuilt from scratch.
**Run it:** needs Python 3.11+, nothing else.

```bash
python lab.py
```

## The problem

A label-printing program read its data through a driver that kept a local SQLite cache. Single queries worked. When the program opened many connections at once, some failed with `database is locked` and labels didn't print. A spreadsheet program showed the same fault.

In one 110-second recording I counted 24 connections and 24 lock errors. Only 3 of them were visible to the user, so the problem looked smaller than it was.

## Finding the cause

I ran the same load with the cache in PostgreSQL instead of SQLite: 27 connections, no failures. So the programs and the query logic were fine, and the fault was in how the SQLite file was shared.

By default SQLite uses a *rollback journal*. A connection that is still reading stops others from finishing a write. With **WAL** (write-ahead log), readers and one writer can work at the same time.

**Fix for the customer:** delete the old cache file and turn on WAL in the cache connection string. The customer then printed labels successfully.

## Results

24 connections, 10 rounds each. Typical numbers from three runs:

| Setup | Lock errors | Saved |
|---|---|---|
| Default journal, wait 0.1 s | about 110 | about 130 of 240 |
| WAL, wait 0.1 s | 0 to 1 | 239 to 240 of 240 |
| **WAL, wait 10 s** | **0** | **240 of 240** |
| WAL, wait 10 s, read and write in one `BEGIN` | **about 230** | about 10 of 240 |
| **WAL, wait 10 s, `BEGIN IMMEDIATE`** | **0** | **240 of 240** |

![Output of one run](output.png)

### The row that surprises people

WAL and a long wait are the usual advice, and row 4 has both. It still fails almost every time, and it fails **at once** without waiting.

A plain `BEGIN` starts as a reader. If another connection writes before this one does, its view of the data is out of date. Waiting can't repair that, so SQLite refuses immediately. `BEGIN IMMEDIATE` asks for the write lock at the start, so the connections queue up properly. The price is time: about 2 seconds here, because the work runs one at a time.

I added rows 4 and 5 while building this lab. They weren't part of the customer's case.

## Which fix for which cause?

| Sign | Cause | Fix |
|---|---|---|
| Fails while others are reading | Rollback journal | `PRAGMA journal_mode=WAL` |
| Fails after a short wait, under heavy writing | Wait is too short | A longer busy timeout |
| Fails at once, inside a transaction | Read first, then write | `BEGIN IMMEDIATE` |

## What I learned

1. Change one thing to find the cause. Swapping the cache database ruled out half the suspects.
2. Count errors in the log, not only the ones users report.
3. One error message can have several causes, each with its own fix.

## Limits

WAL needs all connections on the same computer, so don't use it on a network share. It still allows only one writer at a time. For heavy writing from many clients, use a database server.
