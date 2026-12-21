---
status: accepted
---

# One resident daemon serves hooks and MCP, and stops after every Session is idle

Hooks and MCP servers become clients of a single resident daemon that keeps the embedding model loaded, because a hook ran in a new process for every prompt and paid a model cold start each time, and each MCP server loaded its own copy. The daemon starts on demand; the request that starts it gets a lexical-only Recall instead of waiting. It exits only when every Session it serves has been idle longer than the Idle window (configurable per agent, 60 minutes by default) and no request is in flight. The Idle window is not read from the host, because hosts do not expose their prompt cache lifetime and it can change during a Session.

## Considered Options

- A login service that is always running: no degraded first request, but permanent memory use and a system setting to manage.
- The first MCP server doubling as the daemon: one process fewer, but closing that Session would stop service for all others.
- Per-process workers as before: no shared point of failure, but repeated cold starts and duplicate models.

## Consequences

- If the daemon is unavailable, every Session degrades to lexical-only results rather than failing.
- Hooks must forward the host's session id so that idleness can be tracked per Session; each MCP connection is a Session and reports every tool call as activity. A connection that only stays open does not count as activity, so an idle host cannot keep the daemon alive.
- A cross-encoder rerank was measured and not adopted: it added about 200 ms per prompt without separating relevant skills better (see [benchmark](../benchmark.md)).
