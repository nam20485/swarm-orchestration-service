# swarm-orchestration-service

The orchestration listener and ACP host for the swarm pipeline (v0.2.0): a
GitHub webhook listener that turns label events into typed `PromptInfo`
envelopes and drives an agent CLI (opencode first) over the Agent Client
Protocol. No always-on agent server, no prompt-encoded state machine — the
agent decides workflow progression from live tracking state.

> Template lineage: this repository is a fork-style clone of the
> `intel-agency/agent-context` template (Decision 8 in
> [`docs/plans/completed/orchestrator-service-simplification.md`](docs/plans/completed/orchestrator-service-simplification.md)).
> The template stays the substrate from which new downstream instances are
> cloned; shared harness assets flow into this repo through the `upstream`
> remote, one reviewed merge per sync.

Guides: [architecture](docs/architecture.md) — what the service is, its
components, and how a delivery flows; [usage](docs/usage.md) — deploy,
expose via Tailscale Funnel, wire the GitHub App, trigger and observe runs.

## How it works

```text
GitHub App webhook
  | HMAC verify (X-Hub-Signature-256)
  v
POST /webhooks/github ---- transport gate: only issues.labeled by a
  |                        non-bot sender with a workflow label dispatches
  v
PromptInfo queue ---------- typed asyncio.Queue envelope, delivery-id dedup,
  |                        one FIFO consumer
  v
ACP host ------------------ one cold `opencode acp` session per envelope
  |                        (workspace as process cwd); fail-closed
  |                        permission policy; zero host-side model pins
  v
SwarmSandbox bridge ------- optional (SANDBOX_ENABLED): the sandbox provisions
                           the harness clone that becomes the session cwd
```

Every step emits events to the in-process EventStore, and `GET /events`
streams them to a dashboard over SSE. The service-level details — endpoints,
event contract, queue semantics, permission policy — live in
[`src/webhook_receiver/README.md`](src/webhook_receiver/README.md).

## Endpoints

| Path | Method | Purpose |
|---|---|---|
| `/webhooks/github` | POST | GitHub App deliveries (HMAC-verified, gated, deduped) |
| `/health` | GET | liveness probe; with `WEBHOOK_ROUTE_PROBE_URL` set, also the public route's state under `route` |
| `/events` | GET | SSE stream of the event store (dashboard concern) |

In the compose deployment Caddy exposes only `/webhooks/github` and `/health`
publicly; `/events` stays listener-local (internal network or tunnel).

## Prerequisites

- **Python 3.12+** — the service and its test suite.
- **PowerShell 7+** (`pwsh`) — repo scripts and the validation gate.
- **opencode** — required only for live dispatch: the ACP host drives
  `opencode acp` (floor 0.15.10; verified against 1.18.30). The simulator,
  the test suite, and `ACP_ENABLED=false` runs never invoke it.
- **Docker** (optional) — the SwarmSandbox bridge (`SANDBOX_ENABLED=true`)
  and the compose deployment.

## Configuration

Every knob is an environment variable parsed in
[`src/webhook_receiver/config.py`](src/webhook_receiver/config.py)
(`DIRECT_BODY_ALLOWED_SENDERS` is read live in
[`src/webhook_receiver/filters.py`](src/webhook_receiver/filters.py)):

| Variable | Default | Purpose |
|---|---|---|
| `OS_WEBHOOK_SECRET` | *(required)* | GitHub App webhook secret for HMAC verification; missing refuses to boot |
| `WEBHOOK_HOST` | `0.0.0.0` | listener bind address |
| `WEBHOOK_PORT` | `8080` | listener port |
| `WEBHOOK_MAX_BODY_BYTES` | `26214400` | larger webhook bodies are rejected with 413 |
| `WEBHOOK_LOG_LEVEL` | `info` | uvicorn and logging level |
| `WEBHOOK_EVENTS_KEEPALIVE` | `15` | idle seconds before the SSE stream emits a keepalive comment (must be positive) |
| `WEBHOOK_EVENTS_MAXLEN` | `1000` | event ring-buffer capacity — the `GET /events` replay window (every ACP `session/update` kind is an event) |
| `WEBHOOK_EVENTS_LOG_ENABLED` | `true` | durable event tail — JSONL under `ACP_TRACE_ROOT` (`<run_id>/events.jsonl` + rotated global tail), read back via `GET /runs`; independent of `ACP_TRACE_ENABLED` |
| `WEBHOOK_ROUTE_PROBE_URL` | *(empty)* | public origin in front of the listener (e.g. the tailscale funnel host) — when set, `GET <origin>/health` is fetched directly (proxy and CA variables from the environment are ignored) through the whole route on a timer, and a route that does not answer 200 is logged on every probe; empty disables the probe |
| `WEBHOOK_ROUTE_PROBE_INTERVAL` | `300` | seconds between route probes (must be positive) |
| `ACP_ENABLED` | `true` | drive opencode over ACP per envelope; `false` keeps the queue-consumer placeholder (no agent sessions) |
| `ACP_OPENCODE_BIN` | PATH, then `~/.opencode/bin/opencode` | opencode binary location |
| `ACP_FROZEN_CLIENT_DIR` | *(empty)* | frozen (dispatch-owned) opencode bundle built by [`scripts/freeze-acp-client.ps1`](scripts/freeze-acp-client.ps1): the receiver runs `<dir>/bin/opencode` after checking its SHA-256 against [`acp-client/pin.json`](acp-client/pin.json) before every dispatch, makes `<dir>/config` the only **global** opencode config directory sessions read (a clone's own project config still applies), disables the binary's own update check, and hands sessions an explicit allowlist of environment variables (`SESSION_SYSTEM_VARS` + `SESSION_CREDENTIAL_VARS` in `config.py`) instead of the inherited environment; mutually exclusive with `ACP_OPENCODE_BIN` |
| `ACP_WORKSPACE_ROOT` | `/tmp/swarm-acp-workspaces` | root for per-run session workspaces (the repo itself is never used) |
| `ACP_CLONE_ROOT` | *(empty)* | when set, the session cwd becomes `<root>/<repo name>` — the launcher-minted checkout of the envelope's repo — instead of a scratch dir; a missing checkout fails the envelope; mutually exclusive with `SANDBOX_ENABLED` (the host refuses to start with both) |
| `ACP_STEP_TIMEOUT` | `30` | seconds per protocol step (initialize, session open) |
| `ACP_IDLE_TIMEOUT` | `300` | idle watchdog: a run is killed only after this many seconds with **no** session updates — any update resets the clock; a live session is never killed on elapsed time |
| `ACP_PROMPT_TIMEOUT` | `0` | optional hard ceiling on the whole prompt in seconds; `0` (default) disables it |
| `ACP_DEFAULT_PERMISSION` | `reject` | action for unclassified permission requests: `reject` (headless-safe) or `allow_once` |
| `ACP_DENY_PATTERNS` | *(empty)* | comma-separated regexes (case-insensitive) that always reject a permission request; validated at boot |
| `ACP_DENIED_TOOLS` | *(empty)* | tools denied pre-prompt via the workspace `opencode.json` permission config (bare workspaces only — never written into an `ACP_CLONE_ROOT` checkout) |
| `ACP_TRACE_ENABLED` | `true` | spawn opencode with `--print-logs --log-level` so its own log stream reaches the host (`[harness]` lines at INFO); `false` drains stderr silently at DEBUG |
| `ACP_HARNESS_LOG_LEVEL` | `info` | one of opencode ≥ 2.0's `--log-level` choices (`all`, `trace`, `debug`, `info`, `warn`, `warning`, `error`, `fatal`, `none` — lowercase only); legacy uppercase values normalize at boot |
| `ACP_TRACE_ROOT` | *(empty)* | per-run trace artifact root for `harness.log` + `manifest.json`; empty = `logs/runs` relative to the working directory (gitignored) |
| `ACP_TRACE_KEEP_RUNS` | `50` | newest-N run directories kept, pruned when a run opens |
| `SANDBOX_ENABLED` | `false` | provision session workspaces through the SwarmSandbox API; mutually exclusive with `ACP_CLONE_ROOT` |
| `SANDBOX_API_URL` | *(required when enabled)* | SwarmSandbox API base URL; validated at boot |
| `SANDBOX_BRANCH` | `development` | branch the sandbox clones into the workspace |
| `SANDBOX_READY_TIMEOUT` | `300` | seconds to wait for the workspace to materialize host-side |
| `SANDBOX_DOCKER_BIN` | `docker` | docker CLI used for the workspace extraction |
| `DIRECT_BODY_ALLOWED_SENDERS` | *(empty, fail-closed)* | comma-separated senders allowed to dispatch the `gh-issue-tracking:direct-body` verbatim-prompt path |

Failure posture: an enabled-but-broken sandbox fails the envelope (no silent
scratch-dir fallback), and permission requests that match no configured
option are cancelled — the listener never hangs on an agent ask.

### Frozen ACP client

Unset, sessions run the operator's own opencode installation and inherit the
service's whole environment. Set `ACP_FROZEN_CLIENT_DIR` to the bundle
[`scripts/freeze-acp-client.ps1`](scripts/freeze-acp-client.ps1) builds from
[`acp-client/pin.json`](acp-client/pin.json) and they run a byte copy of the
pinned binary instead (default
`~/.local/share/swarm-orchestration-service/acp/<version>`), with updates
disabled, a global config directory holding only the committed files (none
of the operator's plugins or commands; a clone's own project config still
applies), and only the allowlisted environment variables. It is a
host-deployment feature: the Docker image ships neither the bundle nor
`acp-client/`, and compose pins `ACP_ENABLED=false`.

To upgrade opencode, do all of it in one maintenance window: update the
pin, obtain that exact binary, re-run the script, point the variable at the
new version directory, and restart the receiver. The pin is re-read from
the checkout on every dispatch, so from the moment a new pin lands there
every dispatch is refused (`does not match the pin`) until the new bundle
is built, the variable is repointed and the unit restarted — fail-closed
by design.

## Running locally

Create the venv (or let `validation.ps1 -Step python` /
`scripts/e2e-orchestration.ps1` bootstrap it):

```sh
python3 -m venv .venv
.venv/bin/pip install -r src/webhook_receiver/requirements-dev.txt
```

Export the required `OS_WEBHOOK_SECRET` (the GitHub App webhook secret — the
listener refuses to boot without it), then:

```sh
.venv/bin/python -m webhook_receiver                 # bare listener
```

With Docker, compose brings the listener plus a locked-down Caddy proxy
(Caddyfile allows only the webhook path and health probe; Caddy terminates on
`:80` or automatic HTTPS via `WEBHOOK_SITE_ADDRESS`):

```sh
cp .env.example .env                 # then fill in OS_WEBHOOK_SECRET
docker compose up --build --detach   # reads compose.yaml; secrets come from the gitignored .env
```

## Testing

```sh
pwsh -NoProfile -File ./validation.ps1                # full gate: what CI runs
pwsh -NoProfile -File ./validation.ps1 -Step python   # service suite only
.venv/bin/python -m pytest src/webhook_receiver/tests/ -q
```

The gate runs markdownlint plus a relative-link check, PSScriptAnalyzer and
gitleaks, the Pester suite over the PowerShell assets, the pytest suite for
this service (coverage >= 85 percent enforced), and the e2e orchestration
smoke below. The suite must also stay green in a stripped environment
(`env -i HOME=... PATH=/usr/bin:/bin PYTHONPATH=src .venv/bin/python -m pytest
src/webhook_receiver/tests/ -q`), which is how the CI-sim is verified.

Manual smokes (never run by validation or CI):

- `pwsh scripts/e2e-orchestration.ps1` — hermetic simulator: boots the real
  listener on loopback, drives five signed webhook scenarios, asserts the
  EventStore outcomes. Exit 0 pass, 1 fail; CI-safe, ~3 seconds.
- `PYTHONPATH=src .venv/bin/python -m webhook_receiver.acp_smoke` — one real
  opencode ACP session end-to-end (needs opencode; exit 0 on `end_turn`).
- `PYTHONPATH=src .venv/bin/python -m webhook_receiver.sandbox_probe` — live
  SwarmSandbox bridge probe (needs a running sandbox API and docker).
- `pwsh src/SwarmSandbox/scripts/e2e-sandbox.ps1` — sandbox provisioner proof
  (needs the sandbox image and docker).

CI tiering: the per-push/per-PR gate is `validation.ps1` (tier 0). A tier-1
credential-free ACP handshake against a pinned opencode binary and a tier-2
nightly credentialed end-to-end run are documented in
[`src/webhook_receiver/README.md`](src/webhook_receiver/README.md) but not
implemented.

## Repository layout

| Path | Description |
|---|---|
| [`AGENTS.md`](AGENTS.md) | operating manual for AI agents working in this repo |
| `.agents/` | durable memory, rules, and skills (inherited from the template) |
| `docs/architecture.md`, `docs/usage.md` | service guides: components and delivery flow; deploy, trigger, observe |
| `docs/plans/` | plans of record — open/parked at the top level, landed plans archived in `completed/` (incl. the simplification plan that built this service) |
| `scripts/` | repo helper scripts, incl. the e2e orchestration smoke |
| `src/webhook_receiver/` | the service: listener, queue, ACP host, sandbox bridge (see its README) |
| `src/SwarmSandbox/` | Aspire + Docker sandbox-provisioning service (see [`src/SwarmSandbox/ARCHITECTURE.md`](src/SwarmSandbox/ARCHITECTURE.md)) |
| `compose.yaml`, `Caddyfile`, `Dockerfile.webhook` | listener + digest-pinned Caddy proxy deployment |
| `spikes/acp/` | phase-0 ACP spike evidence and re-run steps |
| `validation.ps1` | build/scan/test gate mirroring CI |

## Contributing

Read [`AGENTS.md`](AGENTS.md) first: branches follow `dev/<name>`, every
change passes `validation.ps1`, and `/safe-commit` runs before committing.
Plan documents of record live under `docs/plans/` — landed plans are
archived in `docs/plans/completed/`; open or parked ones sit at the top
level (see [`docs/plans/README.md`](docs/plans/README.md)).
