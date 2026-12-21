# Share one daemon between hooks and MCP

A hook runs in a new process for every prompt. Loading the embedding model each time is slow, and every MCP server used to load its own copy. The resident daemon loads the model once and answers every hook and every MCP `recall_skills` call. See [ADR 0002](adr/0002-shared-resident-daemon.md) for the reasoning.

## What it holds

- The loaded embedding model, shared by every Session it serves.
- A list of Sessions with the time of their last activity.

It stores no task text and no Recall. It listens on `127.0.0.1` on a random port.

## State file and token

The daemon keeps its state under `SKILL_ROUTER_STATE`, which defaults to `~/.skill-router`.

| File | Purpose |
| --- | --- |
| `daemon.json` | Port, a random token, the process ID and the code version. Written with owner-only permissions. |
| `daemon.lock` | An OS lock that makes sure only one daemon runs. The OS releases it if the process dies. |

Clients read `daemon.json`, then check the daemon before sending anything else: the client sends a random nonce and the daemon must answer with an HMAC of it keyed by the token. Only then does the client send the token and the request. A stale state file whose port another process now holds therefore never receives the token or task text. A request with the wrong token is refused. The daemon removes `daemon.json` when it exits.

## Start on demand

You do not start the daemon yourself. When a hook or an MCP server finds no running daemon, it starts one in the background and does not wait for it. That first prompt gets a lexical-only Recall. Lexical-only confidence is capped at 0.5, so the Assist Shortlist stays empty for that prompt. The daemon loads the model while the Session continues, and later prompts get the full Recall.

Run `skill-router daemon` with no flags to run it in the foreground.

Set `SKILL_ROUTER_DAEMON=off` in the hook's or MCP server's environment to skip the daemon. The hook then recalls in a short-lived child process that loads the model itself within the hook deadline; if that is too slow, the Recall is lexical-only. The MCP server then runs the full Recall in its own process. The `recall` CLI command never uses the daemon.

## Idle window

The daemon exits when every Session it serves has been idle longer than its Idle window and no request is in flight. With no Session yet, it exits after the default window.

A hook Session is identified by the host's session ID. Each MCP connection is its own Session and reports every tool call as activity. A connection that only stays open does not count, so an idle host does not keep the daemon running.

The Idle window is set per agent with the `idle_minutes` setting. The default is 60 minutes. Valid values are 1 to 1440. It is independent of any host's prompt cache lifetime, because hosts do not expose that value and it can change during a Session.

```console
skill-router config --set '{"idle_minutes":{"claude":30}}'
skill-router review apply OP
```

Replace `OP` with the operation ID from the preview.

The hook sends the host's session ID with each prompt, so idleness is tracked per Session.

## Check and stop it

```console
skill-router daemon --status
skill-router daemon --stop
```

`--status` prints the process ID, code version, uptime, number of Sessions and requests in flight. If no daemon is running, it prints `{"running": false, ...}`. `status` for a Role also reports the daemon. See [Hooks](hooks.md#replace-the-hosts-catalog).

## Updates

Each daemon records a version derived from the installed code. When a client finds that the daemon's version differs, it asks the old daemon to stop and falls back to a lexical-only Recall for that request. The next prompt starts a new daemon.

If the daemon is unavailable for any reason, every Session degrades to lexical-only results instead of failing.
