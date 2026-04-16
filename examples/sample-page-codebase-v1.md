---
type: gotcha
title: Token refresh race condition
status: current
tags: [auth, session, race-condition]
source_files:
  - src/auth/session.py
  - src/auth/token_refresh.py
related:
  - modules/session-manager.md
  - decisions/auth-approach.md
pinned: false
last_reviewed: "2026-04-10T09:00:00Z"
last_source_change: "2026-04-09T14:30:00Z"
---

## Problem

When two concurrent requests both find an expired token, they each independently
trigger a refresh. The second refresh uses a revoked token and fails, causing a
spurious 401 for ~50ms while the first completes.

## Reproduction

```python
# This race is detectable with two parallel requests at token expiry:
import concurrent.futures
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    f1 = pool.submit(client.get, "/api/data")
    f2 = pool.submit(client.get, "/api/other")
# f2 may return 401 if tokens expire between f1 submitting and f1 completing
```

## Fix

The `TokenRefreshLock` in `session.py` (line 142) uses a per-session mutex.
Always go through `session.refresh_if_expired()` — never call `token_client.refresh()`
directly.

## Related

- The mutex was added in the `fix/token-race` commit (2026-04-09)
- See `decisions/auth-approach.md` for why we chose per-session locking over
  a global refresh queue
