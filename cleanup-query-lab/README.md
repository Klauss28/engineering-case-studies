# The batched delete that wasn't batched

**Type:** SQL correctness and performance. **Based on:** a real case, anonymized and rebuilt from scratch.
**Run it:** needs Python 3.11+, nothing else.

```bash
python lab.py
```

## The problem

A server product cleaned old log rows in small chunks, so that no single delete would hold locks for long. On large log tables the cleanup still caused long transactions and timeouts. On one database the delete hit its 60-second limit, rolled back, and removed nothing.

## Root cause

The cleanup rule and the chunk limits were joined without brackets:

```sql
-- written
WHERE ts < :cutoff OR id <= :min_keep AND id >= :lo AND id < :hi

-- what the database reads, because AND comes before OR
WHERE ts < :cutoff OR (id <= :min_keep AND id >= :lo AND id < :hi)
```

So the chunk limits applied only to the second half. The first chunk deleted **every** expired row.

The fix is one pair of brackets:

```sql
WHERE (ts < :cutoff OR id <= :min_keep) AND id >= :lo AND id < :hi
```

## Results

200,000 rows, chunk size 10,000. Times are small because this is an in-memory database, so compare the **work**.

| 150,000 rows expired | Biggest chunk | Database steps | Plan |
|---|---|---|---|
| Broken | **149,999** | 5,750k | Full scan |
| Fixed | 10,000 | 1,400k | Uses the id index |
| Fixed, but no index on `id` | 10,000 | **13,700k** | Full scan |

| Nothing expired | Deleted | Database steps |
|---|---|---|
| Broken | 0 | **20,000k** |
| Fixed | 0 | 1,400k |
| Fixed, but no index on `id` | 0 | **20,000k** |

Two things are easy to miss:

- **It costs a lot even when there's nothing to delete.** The broken query scans the whole table once per chunk. In the real case that was over 12 minutes on a 4.4 GB log store that was one day old.
- **The brackets aren't enough without an index.** The chunks are the right size, but each one still scans the whole table.

The final rows are the same either way, so a test that only checks *what* was deleted passes. You have to check *how*.

## My part

A developer found and fixed the missing brackets. I tested the cleanup under load and measured the effects: the scans when nothing had expired, the need for an index on one of the supported databases, and log rows lost while the long delete held its locks.

## What I learned

1. If code adds conditions to a filter it receives, it must put brackets around that filter first.
2. Test the size of each batch, not only the final result.
3. Read the query plan. A schema that declares a primary key doesn't prove the index is there or used.
4. Test the "nothing to do" case. It runs most often.
