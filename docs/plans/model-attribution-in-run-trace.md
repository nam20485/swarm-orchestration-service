# Plan: surface the served model in the run trace

Status: IMPLEMENTED — commit `9ddf152` on `dev/model-attribution-trace`, 2026-12-25.
Option 1 achieved with `model_source: "observed"`, via the client's ACP protocol API
rather than its HTTP port; see the implementation note under Option 1.
Date: 2026-12-24 (proposed), 2026-12-25 (implemented)
Trigger: the Qwen pin migration trial could not be attributed to a model from its
own output, three separate times, and the owner recalled the old system printing it.

## Problem

**A dispatch run never records which model served it.** Neither `harness.log` nor
`manifest.json` nor the event stream names a provider/model. A run's model can
only be *inferred* from the verified pins, which is not the same as observing it —
and that gap is exactly what made the trial's attribution unprovable.

## Evidence (all measured 2026-12-24)

**The predecessor did surface it — once, from the session banner.**
`~/src/github/nam20485/orchestrator-service`:

| File | Behaviour |
| --- | --- |
| `webhook_receiver/run_stream.py:98` | a line starting `> orchestrator` became event kind `model` |
| `webhook_receiver/run_narrative.py:149` | rendered `Model: {detail}` |
| `webhook_receiver/filters.py:18` | `message=stream .*modelID=` was **filtered out** as noise category 4, "per-call provider/model restatement" |

So the old system printed the model **once per session**, from the
`> <agent> · <model>` banner, and deliberately suppressed the per-call
restatement — its header notes ~73% of a raw run log was that repetition.

**The current service has neither.** `grep modelID|"model"` across
`src/webhook_receiver/*.py` returns zero matches.

**It is not server-side filtering — the payload is absent.** `acp_host.py:24` and
`:58` document the stream as unfiltered ("nothing is filtered server-side — the UI
filters"; "redacted but otherwise unfiltered"). Trial run
`c3edd8e886b64c6abcbf6be2ae8c5b65`'s `harness.log` held 85 lines, and its only
model-bearing line was:

```text
event.type=model.updated  event.data={}
```

**Raising the log level is a dead end — probed, not assumed.**
`run --standalone --print-logs --log-level debug` against the frozen bundle config
still produced `model.updated` with `event.data={}`. Do not re-run this hoping for
a different result.

**Two independent causes compose:** the ACP port dropped the banner-derived
`model` event, *and* the ACP-side event that would replace it arrives empty.

## Options, in order of directness

### Option 1 — observe it from the client's own API (preferred)

The frozen client's own `cli starting` line in `harness.log` shows it runs
`serve --stdio --port <n>`, so an HTTP API is listening. If a session endpoint
exposes the resolved provider/model, that is an **observed** value, not an
inference.

Work: identify the endpoint and its response shape from the installed client (not
from guesswork), query it once per session after `session/new`, and record
`provider_id` / `model_id` into `manifest.json` plus one trace event.

Risk: the port and route are internal to the driven client and may change between
pins; the freeze exists precisely because that surface drifts. Guard with a
graceful absence rather than a hard failure.

**Implementation note (2026-12-25, measured).** Landed as Option 1 with
`model_source: "observed"`, but the observation comes from the client's **ACP
protocol** API — the `session/new` response's `configOptions`, the `model`-category
select's `currentValue` (wire shape `provider/model`) — not from its HTTP API. The
HTTP lead above does not survive contact: the frozen client runs
`serve --stdio --port 0`, binding an ephemeral port that is **not discoverable** (a
`/proc/<pid>/fd` → `/proc/net/tcp` scan returned `[]`). The protocol reports the same
resolved model directly, so no port discovery is needed.

Evidence, all against the frozen opencode 2.4.3 bundle:

- **Agreement** — cold `acp_smoke` run `6e73735416e54ffebfc26fa6daf1b4f0` recorded
  `alibaba-token-plan/qwen4-max` with `model_source: observed`, equal to the
  independent `run --standalone` banner `> build · qwen4-max`.
- **Divergence (acceptance)** — scratch workspace with **no** `opencode.json`, frozen
  config pinning `qwen4-max`; a session-level `session/set_config_option` override to
  `alibaba-token-plan/qwen3.8-flash` moved the reported value to the **override**, and
  the prompt served on it (`stopReason=end_turn`). A config-copier reports `qwen4-max`
  and fails. The client pushes **no** `config_option_update`, so the value must be
  read from the `set_config_option` response.
- **Negative control** — the agreement comparator returns `False` for a deliberately
  wrong expectation and for an absent value, `True` only for a match.

Reproduce with `spikes/acp/model_attribution_probe.py`. Scope limit: the record is the
**session-start** observation, per "one trace event at session start" below; an
override applied after start does not rewrite it.

Probe hardened in the PR #77 review (2026-12-28), original evidence above unchanged:

- Divergence now runs THROUGH `AcpHost`: a probe-side seam applies the real
  `session/set_config_option` right after `session/new`, before the host's
  session-start read (`opencode acp` has no `--model` flag — measured on the
  frozen 2.4.3 bundle), the host sends the prompt, and the check reads THAT
  run's `manifest.json` + `agent_model` event. A host recording the configured
  pin now fails the probe.
- Scratch is a fresh private `mkdtemp` directory (0700, exclusive) under
  `~/.cache` — never a predictable shared `/tmp` tree.
- Re-measured 2026-12-28, all PASS: agreement `qwen4-max` (run
  `3a74cf00ea8240d69e933b7c4edfe134`); divergence manifest
  `alibaba-token-plan/qwen3.8-flash`, prompt served (`ok=true`, `end_turn`, run
  `52e73c1346cd41cc958431ec8f4c7eb3`); negative control red.

**Fallback measurement (2026-12-28, PR #77 review follow-up).** The review asked
whether the session-start report can name a model that does not serve — the
2026-10-23 incident class. `spikes/acp/model_fallback_probe.py` injects the two
failure shapes against the frozen 2.4.3 bundle (scratch `fb-probe-722rhbrr`,
`verdict.json` + per-case `harness.log` retained):

| Case | Configured pin | Reported at session/new | Prompt | Verdict |
| --- | --- | --- | --- | --- |
| no-creds (`ALIBABA_TOKEN_PLAN_API_KEY` withheld) | `alibaba-token-plan/qwen4-max` | `kimi-code-plan-cn/k3.2-flash` | `RequestError: provider authentication required` | FAILS-OUTRIGHT+REPORT-MOVED |
| bogus-pin (workspace pins a nonexistent model) | `alibaba-token-plan/no-such-model-probe` | `kimi-code-plan-cn/k3.2-flash` | same | FAILS-OUTRIGHT+REPORT-MOVED |

Measured conclusions:

- 2.4.3 DOES fall back when the configured pin cannot resolve/authenticate —
  to a model from another credentialed provider in the shared opencode data
  dir (here `kimi-code-plan-cn/k3.2-flash`, whose subscription is dead).
- The session-start report NAMES THE FALLBACK, not the configured pin: the
  `observed` label is faithful to resolution under both failure shapes.
- When the fallback cannot serve, the run dies loudly (the host surfaces
  `agent_finished ok=false`); no silent serving on an unnamed model was
  observed. The D4-era authless free-tier signature (262144 window) was not
  reproduced on 2.4.3.
- Operational consequence: a dispatch whose pin credential is missing, or whose
  clone pin is typo'd, resolves to the dead fallback and fails — and the
  manifest now names it, turning the old unattributable dead run into a
  one-line diagnosis.
- Residual, unmeasurable without provider cooperation: a provider-side model
  switch AFTER a successful session start. No evidence it exists; the record
  remains scoped to session start.

No host change followed: the warn-on-contradiction mitigation considered in
review was conditional on the report lying, which the probe disproved for the
tested shapes. The D4 canary stays inert per D5; its re-base-or-retire decision
is tracked in [#79](https://github.com/nam20485/swarm-orchestration-service/issues/79).

### Option 2 — record the resolved pin at session start (fallback)

Resolve the effective model from the config chain the service already controls
(frozen global config, clone root `opencode.json`, agent frontmatter, per
`strip-model-settings.ps1`'s documented precedence) and record it once.

**Must be labelled as the resolved pin, not an observed served model.** It is
still inference — a session can fall back — so the field name and the UI wording
have to say so. This is strictly better than today's silence, but it does not
close the attribution gap the way Option 1 does.

### Not an option

Un-filtering the harness stream. Nothing is filtered; the data was never emitted.

## Shape of the change

- One new field pair in `manifest.json` (`model_provider`, `model_id`), plus
  `model_source: "observed" | "resolved-pin"` so a reader can never mistake one
  for the other.
- One trace event at session start, mirroring the predecessor's `Model: …`
  narrative line. Per-call restatement stays out, as the predecessor decided.
- The ops console shows it beside the run, labelled with its source. The console's
  live-data contract still holds: no fixture fallback, and an absent value reads
  as absent, not as a guess.

## Verification

The criterion must **distinguish observing the session from copying its config**.
A test that only varies the pins cannot do that: an implementation that merely
reads `opencode.json` and writes it into the manifest would pass every
pin-varying check while labelling config as observation. (Raised in review on
PR #74 — the original criterion 2 here had exactly that hole.)

1. **Agreement with an independent observation.** A cold `acp_smoke` against the
   frozen bundle records a model, and that value equals one observed by a
   *different* mechanism — `run --standalone` in default format prints
   `> build · <model>`, or the client's HTTP session endpoint. Two independent
   paths agreeing is the positive control.
2. **Divergence test — the one that actually discriminates.** Force the session
   onto a model that **differs from every configured pin** (a session-level
   override via ACP `session/set_config_option`; `opencode acp` has no `--model`
   flag — measured on the frozen 2.4.3 bundle), leaving the clone's
   `opencode.json` and the frozen config untouched. The recorded value must
   follow the **override**, not the pin.
   - An observer passes: it reports the overridden model.
   - A config-copier fails: it reports the pin.
   This is the acceptance criterion. Without it the feature is not proven.
3. **Negative control on the probe itself.** Show the check can fail: run it
   against a deliberately wrong expected value and confirm it reports a
   mismatch. A green that cannot go red is not evidence.
4. **Source labelling.** With Option 2 (resolved pin) the manifest must say
   `model_source: "resolved-pin"`, and the divergence test in step 2 is then
   *expected to fail* — that failure is the honest signal that the fallback does
   not observe, and it must be reported as such rather than hidden.
5. `validation.ps1` all steps; coverage floor held.

## Out of scope

Per-tool-call model restatement (the predecessor filtered it as noise for good
reason), any change to the pin chain itself, and the ZCode harness — its telemetry
already carries `model.providerId` / `model.modelId` in
`~/.zcode/cli/rollout/model-io-*.jsonl`, so it does not have this gap.

**Scope of the record (PR #77 review wording):** the recorded model is the
dispatched session's primary model at session start. Child sessions — swarm
workers spawned via `agent()` (Decision 15) on their own pins — are not
attributed in the parent run's record; tracked in
[#78](https://github.com/nam20485/swarm-orchestration-service/issues/78).

### Child-session attribution — investigated, limitation documented (#78)

**Measured 2026-12-30** with `spikes/acp/child_session_probe.py` against the frozen
2.4.3 bundle (scratch `child-session-probe-02cz0o_p`, run
`ccfaac83878e4c68b0d432fdc71371c6`). A parent spawned one child via Code Mode
(`execute` + `agent()`); a recorder captured every `session/update`'s session id.

- **Children do not surface over ACP.** All 19 notifications carried the parent's
  single id `ses_d36b23b54ffegCM3BJAlCZ6Nw0`. The child demonstrably ran — an
  `execute` tool call occurred and its `CHILD-OK` marker reached the parent's
  output — so this is a real negative, not a child that never started. The
  comparator passed its own two-way control (one id → not surfaced, two → surfaced).
- **The harness log names no sessions.** At `info` it holds watcher noise plus
  `provider.updated` / `model.updated`; the empty `model.updated` payload and the
  debug-level dead end recorded above are unchanged.
- **`HostClient.session_update` (`acp_host.py:372`) receives `session_id` but never
  records it**, so events carry only `run_id` regardless.

**The limitation, stated precisely:** the parent's ACP stream cannot name a
worker's model. This is *not* a claim that worker models are unobservable.

**A reachable route exists and was declined.** The client's own SQLite store
(`~/.local/share/opencode/opencode.db`, table `session_v2`) records the child:
`parent_id` = the parent, `agent='probe-child'`,
`model={"id":"qwen3.8-flash","providerID":"alibaba-token-plan"}`, tokens 6/6 —
while the parent row's `agent`/`model` are NULL, so the ACP `configOptions`
observation above remains the right route for the primary session.
`build_session_env` sets `OPENCODE_CONFIG_DIR` but not `XDG_DATA_HOME`, so the
frozen client writes to that shared default data dir.

**Owner decision 2026-12-30: document the limitation, do not implement the store
route.** The governing reason is contractual, not merely operational: **ACP is the
contract.** The client's SQLite schema is an implementation detail behind that
contract, not part of its API surface, so reading it would couple the service to an
uncontracted internal — exactly what the version freeze exists to insulate us from.
A freeze pins the *binary*; it cannot pin a schema the vendor never promised. The
operational risks are consequences of that and secondary: the schema is mutable and
unprotected, and the db is shared by every opencode session on the host, so
attribution would need strict `parent_id` + workspace scoping to avoid claiming
another run's children.

The store route is therefore **out of contract, not disproven** — it demonstrably
works today. Re-opening it needs either an upstream ACP surface for child sessions,
or an explicit owner decision to accept an uncontracted dependency.

This corrects a stale claim that `opencode.db` was dead for 2.4.3 with no
`session_message` table: measured, `session_message` has 19,675 rows and
`session_v2` has 800. `cost` is 0.0 on this token plan; token counts are the
usable signal.

Reproduce with `spikes/acp/child_session_probe.py`.
