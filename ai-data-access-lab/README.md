# Giving an AI agent data, without giving it the database

**Type:** access control for AI agents. **Based on:** a real case, anonymized and rebuilt from scratch.
**Run it:** needs Python 3.11+, nothing else. No AI model or API key.

```bash
python lab.py
```

## The problem

A company wanted a chat assistant and a voice agent to answer questions from its SQL Server database. The agents were only allowed to see nine approved, read-only items, mostly views.

The permissions were set up, but the result was all or nothing:

- With access to the connection removed, the assistant saw **no tables**.
- With it added back, the assistant saw the views **and every table under them**.

## Root cause

The permissions were right. The assistant was connected to the **wrong address**. The product had a general endpoint, which shows everything the user's connection can reach, and a separate endpoint for each restricted workspace. Only the second one applied the limits.

**Fix:** connect each agent to the restricted endpoint, sign in as a user who has access only to that workspace, and remove the direct connection permission. I reproduced the behaviour, explained the fix on a call and wrote the setup guide. The customer found the session helpful, but I don't have a written confirmation of the final result.

## The lab: what does "restricted" need to mean?

That case made me ask how such a limit should be built. The lab compares three designs using the same nine queries.

| Query | 1. General | 2. Name check | 3. Separate data |
|---|---|---|---|
| Normal question | Allowed | Allowed | Allowed |
| Honest `WITH` query | Allowed | Allowed | Allowed |
| Read `salaries` | **Leaks** | Refused | Refused |
| Read a hidden column | **Leaks** | Refused | Refused |
| `UNION` with a secret table | **Leaks** | Refused | Refused |
| **Fake view name** | **Leaks** | **Leaks** | Refused |
| Delete data | Refused | Refused | Refused |
| Open another database file | Allowed | Refused | Refused |
| Query that never ends | Refused | Refused | Refused |

### How the fake view name works

Design 2 uses SQLite's built-in permission hook. The hook reports which view a read came from, so the rule "allow it if it came from an approved view" looks safe. But the person writing the query can choose that name:

```sql
WITH v_orders AS (SELECT * FROM salaries)
SELECT * FROM v_orders
```

SQLite reports that the read came from `v_orders`, the check passes, and the salaries come out. I tested this on SQLite 3.50.4. It's a mistake in how the rule uses the hook, and it's **my own experiment, not a fault in the product from the case**.

Design 3 can't leak the salaries, because they aren't there. The agent gets a database that holds only the approved data.

## Using this on a real database

- Give each agent its own login, with `SELECT` on the approved views only. Let the **database** enforce it, not the prompt and not a filter on the SQL text.
- Leave sensitive columns out of the views.
- Set row and time limits.
- Give every agent its own identity, so access can be logged and removed separately.
- Test with queries that should fail. Testing only the ones that should work would have passed all three designs.

## What I learned

1. When permissions look right but the result is wrong, check **which door** the client is using.
2. "Read-only" doesn't mean "limited".
3. Telling an AI model not to look at something isn't access control.

## Limits

Design 3 uses a copy, so the data is only as fresh as the last copy. The lab calls the endpoints directly and isn't a full MCP server.
