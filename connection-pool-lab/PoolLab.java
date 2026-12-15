import java.lang.management.ManagementFactory;
import java.lang.management.ThreadInfo;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;

/**
 * Two ways a connection pool can be switched on and still not protect the database.
 *
 *   Part 1: a per-request value in the pool key, plus a global lock held during close.
 *   Part 2: a startup race that gives one connection two pools.
 *
 * No real database: FakeDb only counts sessions and sleeps. Run: java PoolLab.java
 */
public class PoolLab {
    static final int THREADS = 100;

    public static void main(String[] args) throws Exception {
        boolean ok = part1() & part2();
        System.out.println(ok ? "All checks passed." : "A CHECK FAILED, see above.");
        System.exit(ok ? 0 : 1);
    }

    // ------------------------------------------------------------------ shared pieces

    /** Stands in for a database server: counts open sessions. */
    static class FakeDb {
        final AtomicInteger open = new AtomicInteger(), peak = new AtomicInteger(), opened = new AtomicInteger();
        void connect() { pause(5); opened.incrementAndGet(); peak.accumulateAndGet(open.incrementAndGet(), Math::max); }
        void query()   { pause(5); }
        void close()   { open.decrementAndGet(); }
    }

    /** A pool with a hard limit. The limit is per POOL, which matters in part 2. */
    static class Pool {
        final FakeDb db; final Semaphore permits; final Deque<Object> idle = new ConcurrentLinkedDeque<>();
        Pool(FakeDb db, int max) { this.db = db; this.permits = new Semaphore(max); }
        Object borrow() throws InterruptedException {
            permits.acquire();
            Object c = idle.poll();
            if (c == null) { db.connect(); c = new Object(); }
            return c;
        }
        void giveBack(Object c) { idle.push(c); permits.release(); }
    }

    static void pause(long ms) {
        try { Thread.sleep(ms); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
    }

    // ------------------------------------------------------------------ part 1

    /** Query logger. Every instance registers in one process-wide map. */
    static class QueryLogger {
        static final Object GLOBAL = new Object();
        static final Map<String, QueryLogger> ALL = new HashMap<>();
        final String path;
        QueryLogger(String path) { this.path = path; synchronized (GLOBAL) { ALL.put(path, this); } }

        /** BUG: waits for the log to flush while holding the lock that everyone needs. */
        void closeHoldingGlobalLock() { synchronized (GLOBAL) { flush(); ALL.remove(path); } }
        /** FIX: flush first, then take the lock only to update the map. */
        void closeNarrowLock() { flush(); synchronized (GLOBAL) { ALL.remove(path); } }
        void flush() { pause(10); }
    }

    static boolean part1() throws Exception {
        System.out.println("PART 1: pool key changes on every request, and close() holds a global lock");
        System.out.printf("  %d threads, 3 seconds each%n%n", THREADS);
        System.out.printf("  %-34s %9s %12s %14s%n", "", "req/s", "connections", "most blocked");
        Load bad     = load("log path in key + global lock", false, false);
        Load lock    = load("log path in key, lock fixed",    false, true);
        Load pooled  = load("stable key, global lock",        true,  false);
        Load both    = load("stable key, lock fixed",         true,  true);
        System.out.println();
        System.out.println("  Where the blocked threads were waiting (first case): " + bad.where);
        System.out.println();
        return check("a stable pool key gives at least 5x the throughput", pooled.rps > bad.rps * 5)
             & check("pooled runs open no more connections than the limit", pooled.opened <= THREADS && both.opened <= THREADS)
             & check("most threads are blocked on one lock in the bad case", bad.blocked > THREADS / 2)
             & nl();
    }

    record Load(double rps, int opened, int blocked, String where) {}

    static Load load(String name, boolean stableKey, boolean narrowLock) throws Exception {
        FakeDb db = new FakeDb();
        Map<String, Pool> pools = new ConcurrentHashMap<>();
        AtomicLong done = new AtomicLong(), id = new AtomicLong();
        long end = System.nanoTime() + TimeUnit.SECONDS.toNanos(3);
        ExecutorService ex = Executors.newFixedThreadPool(THREADS, r -> new Thread(r, "request"));
        for (int t = 0; t < THREADS; t++) ex.submit(() -> {
            while (System.nanoTime() < end) {
                if (stableKey) {
                    Pool p = pools.computeIfAbsent("Server=db;Log=CUSTOM", k -> new Pool(db, THREADS));
                    Object c = p.borrow();
                    try { db.query(); } finally { p.giveBack(c); }   // the logger lives as long as the connection
                } else {
                    // Each key is unique, so a pool could never reuse anything: open, use once, close.
                    String path = "/logs/query-" + id.incrementAndGet() + ".log";
                    QueryLogger log = new QueryLogger(path);
                    db.connect();
                    try { db.query(); } finally {
                        if (narrowLock) log.closeNarrowLock(); else log.closeHoldingGlobalLock();
                        db.close();
                    }
                }
                done.incrementAndGet();
            }
            return null;
        });
        // A tiny thread dump, taken every 100 ms while the load runs
        int mostBlocked = 0; String where = "none";
        while (System.nanoTime() < end) {
            pause(100);
            int blocked = 0; String top = null;
            for (ThreadInfo i : ManagementFactory.getThreadMXBean().dumpAllThreads(false, false)) {
                if (i.getThreadName().equals("request") && i.getThreadState() == Thread.State.BLOCKED) {
                    blocked++;
                    if (top == null && i.getStackTrace().length > 0) {
                        StackTraceElement e = i.getStackTrace()[0];
                        top = e.getClassName() + "." + e.getMethodName();
                    }
                }
            }
            if (blocked > mostBlocked) { mostBlocked = blocked; where = top; }
        }
        ex.shutdown(); ex.awaitTermination(60, TimeUnit.SECONDS);
        Load r = new Load(done.get() / 3.0, db.opened.get(), mostBlocked, where);
        System.out.printf("  %-34s %9.0f %12d %14d%n", name, r.rps, r.opened, r.blocked);
        return r;
    }

    // ------------------------------------------------------------------ part 2

    /** Finds the connection properties once and caches them. */
    static abstract class PropertyCache {
        final AtomicInteger fallbacks = new AtomicInteger(), builds = new AtomicInteger();
        abstract List<String> get();
        static List<String> base() { return new ArrayList<>(List.of("Server=db", "Database=app", "User=svc", "AuthScheme=Password")); }
        /** Same connection, written differently: sorted, default port added, AuthScheme left out. */
        static List<String> fromDriver() { return List.of("Database=app", "Port=5432", "Server=db", "User=svc"); }
    }

    /** BUG: the list becomes visible to other threads before it is finished. */
    static class RacyCache extends PropertyCache {
        final Map<String, List<String>> cache = new ConcurrentHashMap<>();   // a thread-safe map does not save us
        volatile List<String> shared;
        final int slowdownMs;
        RacyCache(int slowdownMs) { this.slowdownMs = slowdownMs; }

        List<String> get() {
            List<String> hit = cache.get("db");
            if (hit != null) return hit;
            builds.incrementAndGet();
            List<String> result = new ArrayList<>();
            try {
                for (String p : definition()) { if (slowdownMs > 0) pause(slowdownMs); result.add(p); }
            } catch (ConcurrentModificationException e) {     // "handled", so nobody notices
                fallbacks.incrementAndGet();
                result = fromDriver();
            }
            cache.put("db", result);                          // last writer wins, right or wrong
            return result;
        }
        List<String> definition() {
            if (shared != null) return shared;
            List<String> list = base();
            shared = list;                                    // published too early ...
            if (slowdownMs > 0) pause(slowdownMs);
            list.add("Session=default");                      // ... and changed afterwards
            return list;
        }
    }

    /** FIX: one builder at a time, and the list is published only when complete. */
    static class SafeCache extends PropertyCache {
        private List<String> cached;
        synchronized List<String> get() {
            if (cached == null) {
                builds.incrementAndGet();
                List<String> list = base();
                list.add("Session=default");
                cached = List.copyOf(list);
            }
            return cached;
        }
    }

    static boolean part2() throws Exception {
        int max = 50, runs = 20;
        System.out.println("PART 2: burst of requests right after a restart, pool limit " + max);
        System.out.printf("  %d restarts per row, %d threads%n%n", runs, THREADS);
        System.out.printf("  %-34s %16s %14s %13s%n", "", "runs with 2 pools", "peak sessions", "max builds");
        Burst natural = bursts("racy cache, no slowdown", max, runs, () -> new RacyCache(0));
        Burst racy    = bursts("racy cache, 2 ms slowdown", max, runs, () -> new RacyCache(2));
        Burst safe    = bursts("fixed cache", max, runs, SafeCache::new);
        System.out.println();
        return check("the race creates a second pool and breaks the limit", racy.twoPools > 0 && racy.peak > max)
             & check("the fix always gives one pool within the limit", safe.twoPools == 0 && safe.peak <= max)
             & check("the fix builds the list once", safe.builds == 1)
             & nl();
    }

    record Burst(int twoPools, int peak, int builds) {}

    static Burst bursts(String name, int max, int runs, java.util.function.Supplier<PropertyCache> make) throws Exception {
        int two = 0, peak = 0, builds = 0;
        for (int r = 0; r < runs; r++) {
            FakeDb db = new FakeDb();
            PropertyCache cache = make.get();
            Map<String, Pool> pools = new ConcurrentHashMap<>();
            CountDownLatch go = new CountDownLatch(1);
            ExecutorService ex = Executors.newFixedThreadPool(THREADS);
            for (int t = 0; t < THREADS; t++) ex.submit(() -> {
                go.await();
                for (int i = 0; i < 10; i++) {
                    String key = String.join(";", cache.get());
                    Pool p = pools.computeIfAbsent(key, k -> new Pool(db, max));
                    Object c = p.borrow();
                    try { db.query(); } finally { p.giveBack(c); }
                }
                return null;
            });
            go.countDown();
            ex.shutdown(); ex.awaitTermination(60, TimeUnit.SECONDS);
            if (pools.size() > 1) two++;
            peak = Math.max(peak, db.peak.get());
            builds = Math.max(builds, cache.builds.get());
        }
        System.out.printf("  %-34s %13d/%d %14d %13d%n", name, two, runs, peak, builds);
        return new Burst(two, peak, builds);
    }

    // ------------------------------------------------------------------ output helpers

    static boolean check(String what, boolean ok) { System.out.println("  [" + (ok ? "ok" : "FAILED") + "] " + what); return ok; }
    static boolean nl() { System.out.println(); return true; }
}
