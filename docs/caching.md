# Caching and consistency

## What a read costs

Nothing, after the first read in a process. Each process keeps one snapshot of every stored value and serves reads
from it. Decoding (JSON to Python, decryption) happens once per value per snapshot.

## How changes propagate

- Every `DIALS_LOCAL_CACHE_TTL` seconds (default 1) a read checks one key in the Django cache: the **version stamp**.
- A write bumps the stamp in `transaction.on_commit`.
- A process that sees a new stamp reloads: first from the cache, where the snapshot is stored under the new version,
  else with one query, which it then caches for the other processes.

So one change costs one query in the whole fleet, and every worker sees it within a second. A per-process cache
backend (LocMem, Dummy) cannot carry the stamp between processes; `dials.W002` warns outside `DEBUG`.

## Failure modes

| Situation | Behaviour |
|---|---|
| Cache down | Each process queries the database once per TTL and keeps serving. A warning is logged. |
| Cache back after an outage | Every process that saw the outage replaces the version stamp, so a change made meanwhile is not hidden by an old snapshot. If no process touched the cache during the outage except a command that has exited, run `dials.refresh()`. |
| Database down | The last known good snapshot is kept and retried after the TTL. A process with no snapshot yet serves defaults. |
| Table not migrated yet | Defaults are served; the query failure is contained in a savepoint so it never aborts the caller's transaction. |
| A stored value the code cannot read | Default used, error logged, shown as *Unreadable* in the admin. |
| Another thread is refreshing | The current snapshot is served without waiting. |

No query runs at import time.

## Transactions

A thread that writes a dial inside `transaction.atomic()` reads its own change back until that transaction ends.
Other threads and processes see it after commit. The shared snapshot is never written from inside a transaction, so
a long transaction cannot publish a stale view.

## Tuning

- `DIALS_LOCAL_CACHE_TTL`: raise it if your cache is slow or far away; lower it for faster propagation. It bounds the
  version checks, not the cost of a read.
- `DIALS_CACHE_ALIAS`: use a dedicated cache if `default` has a short timeout or is evicted aggressively. The snapshot
  is stored with a 24 h timeout and recreated on demand.
- `dials.refresh()` forces every process to reload, for example after rows were changed outside the API.
