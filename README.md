# Support engineering case studies

Six problems from my work as a support and escalation engineer. Each one is rebuilt as a small lab that you can run, break and fix.

## Main case studies

| Case study | The short version | Skills |
|---|---|---|
| [Single sign-on](sso-lab/) | The login succeeded, but the app timed out. The code had gone to the wrong application | OpenID Connect, OAuth, SAML, Python |
| [Certificate chain](certificate-chain-lab/) | The file had every certificate, and Java still sent the wrong one | TLS, PKI, OpenSSL, Java |
| [Connection pool](connection-pool-lab/) | Pooling was on, but the database had more sessions than the limit | Java, concurrency, thread dumps |

## Shorter ones

| Case study | The short version | Skills |
|---|---|---|
| [AI agent data access](ai-data-access-lab/) | The permissions were right, but the agent used the wrong door | Access control, SQL, AI agents |
| [SQLite locking](sqlite-locking-lab/) | One error message, three causes, three fixes | SQLite, transactions, Python |
| [Cleanup query](cleanup-query-lab/) | Missing brackets turned a batched delete into one huge delete | SQL, query plans, indexes |

Each write-up covers the problem, the root cause, the fix and what I learned. Every lab checks its own results and exits with an error if they change.

## About the cases

They are based on real work, with customers, products and internal details left out. All the code was written new for this repository. It contains no customer data and no code from any employer. Keys and passwords in the labs are generated or made up for the lab.

I used AI assistance to build the labs and write-ups.
