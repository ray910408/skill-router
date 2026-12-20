# Host probes and development checks

Run the probes only with trusted local CLI installations. Each probe uses disposable files. The Codex and Claude Code probes send synthetic requests to loopback model fixtures. No live model credentials are required.

```sh
python -m skill_router probe
python -m skill_router probe --agent codex
python -m skill_router probe --agent claude
python -m skill_router probe --agent cursor
```

Each check returns `true` or `false` for observed behavior and `null` for unavailable evidence. An exit status of zero means the probe ran without an operational error. Inspect the individual checks before enabling an integration.

| Windows host | Submission and catalog | Explicit selection | Cleanup |
| --- | --- | --- | --- |
| Codex CLI 0.177.3 | Both duplicate names appeared in the app-server inventory. All four turns included the submit hook context. | A unique name expanded. A duplicate name alone expanded neither version. Structured skill input with a path selected the user and repository versions separately. | Temporary profile removed |
| Claude Code 2.1.332 | A plain prompt included the personal and additional directory descriptions with no bodies. All three prompts included the hook context. | `/sr-p0-twin` expanded the personal copy. `/extra:sr-p0-twin` selected the additional directory. The same-name project copy did not appear. | Temporary profile removed |
| Cursor Desktop 2.6.19 | The CLI advertised `--add-mcp`. Only CLI metadata and a fixture layout were checked. | No interactive selection observed | Temporary files removed |

The fixtures verify input to the model. They cannot establish that a model will follow suggestions, select a particular MCP tool or finish a task. The probes leave existing profiles and the native catalog intact.

See the [host request measurements](host-measurements.md) for the native, MCP, Hook and compact catalog comparisons. Codex clients can check `mcpServerStatus/list` before sending the first task. An early hook hint can arrive while the tools are still loading.

## Reproduce the checks

```sh
python -m pip install -e ".[dev,dashboard,mcp,semantic,jev]"
python -m pytest -m "not host"
ruff check .
ruff format --check .
```

Set `SKILL_ROUTER_HOST_TESTS=1` before running `python -m pytest -m host`. Missing hosts are skipped. For real ONNX tests, install the pinned [model files](models.md) and set `SKILL_ROUTER_MODEL_TESTS=1`. SDK transport tests use mock responses. Do not include credentials, local reports, model weights, skill bodies or private profile paths in Git.
