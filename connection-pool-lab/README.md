# The connection pool that didn't protect the database

**Type:** Java performance and concurrency. **Based on:** a real escalation, anonymized and rebuilt from scratch.
**Run it:** needs JDK 17+. No database and no libraries.

```bash
java PoolLab.java       # takes under a minute
```

## The problem

A large enterprise upgraded a Java data API to a new major version and rejected it as not fit for use:

- Throughput collapsed under load.
- Connection pooling was switched on in the settings, but every request still opened its own database connection.
- Later, with pooling working, the database sometimes held **more sessions than the pool limit allowed**. In one measurement it was 211 sessions with a limit of 200.

There were two separate faults. Each one hid behind a setting that looked correct.

## Fault 1: the pool key changed on every request

The pool was keyed on the full connection string. The product also wrote one log file per query and put that file's path **in the connection string**:

```
Server=db;Log=/logs/query-1.log     -> pool 1
Server=db;Log=/logs/query-2.log     -> pool 2
```

Every request looked like a new database, so a pool could never reuse anything. The product avoided creating thousands of pools by quietly switching pooling off. The setting still said "on", but each request opened and closed its own connection.

Closing was the expensive part. The logger waited for its file to flush **while holding a lock shared by the whole process**, so 100 threads closed connections one at a time.

| Lab run, 100 threads for 3 seconds | Requests/s | Connections opened | Most threads blocked |
|---|---|---|---|
| Log path in key, global lock | about 125 | about 375 | **99 of 100** |
| Log path in key, lock fixed | about 4,500 | about 13,600 | 0 |
| **Stable key**, global lock | about 17,400 | **100** | 0 |
| Stable key, lock fixed | about 17,500 | 100 | 0 |

- Fixing only the lock restores speed but still hammers the database with new connections.
- Fixing only the key hides the lock, because pooled connections are rarely closed. The lock is still there, waiting for the next code path that closes often. Both need fixing.

**How to find it:** if throughput is low but the CPU isn't busy, threads are probably waiting. Take a few thread dumps under load. If most request threads are `BLOCKED` on the same lock, look at what the thread holding it is doing.

```bash
jcmd <pid> Thread.print
```

## Fault 2: a startup race created a second pool

With pooling fixed, the limit was still broken, but only sometimes and only after a restart under load.

1. The first request builds the list of connection properties.
2. It makes the list visible to other threads **before it's finished**, then adds one more item.
3. Another thread is reading the list at that moment and gets a `ConcurrentModificationException`.
4. The code catches it and falls back to a different source. The properties are correct, but written differently: other order, default port added.
5. A different string means a different pool key, so **one connection now has two pools**, each with its own limit.

| Lab run, limit 50, 20 restarts per row | Restarts that got 2 pools | Peak sessions |
|---|---|---|
| Racy cache, no slowdown | 2 of 20 in one run, 0 of 20 in the next | 52, then 50 |
| Racy cache, 2 ms slowdown added | 20 of 20 | **100** |
| Fixed cache | 0 of 20 | 50 |

The first row is why this kind of bug survives testing. The slowdown doesn't create the race. It only makes it happen every time, so a fix can be proven.

In the real system the same test (limit 50, 100 threads, 15 minutes) gave 57 and 56 sessions without the fix and 50 with it, and the fix had no measurable cost in throughput.

## The fixes

| Fault | Fix |
|---|---|
| Key changes per request | Keep per-request values out of the pool key |
| Slow work under a global lock | Flush first, then hold the lock only to update the map |
| Half-built list is visible | Build it completely, then publish it |
| Many threads build at once | One builder, and the others wait for its result |

**Workaround until the fix shipped:** send one request after a restart, before real traffic arrives.

## What I learned

1. "Pooling is on" is a setting. Count the sessions in the database to know if it works.
2. A pool limit applies **per pool**. Ask how many pools there are.
3. A `ConcurrentHashMap` doesn't protect an unfinished object stored in it.
4. A caught exception with a fallback can hide a serious bug. Log it loudly.
5. Make a race reliable before trying to fix it, or you can't prove the fix.

## My part

I reproduced both problems, found the causes using session counts, thread dumps, a heap dump and the source code, tested a trial fix for the race with before/after runs, and suggested the fix. The product's developers wrote and shipped the final code.

## Limits

`FakeDb` only counts sessions and sleeps. The numbers show the pattern, not the speed of any real product. The code here is new and contains nothing from the original product.
