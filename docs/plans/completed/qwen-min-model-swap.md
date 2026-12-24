# Plan: min Qwen model swap (option 1b)

Status: LANDED — merged 2026-12-24 as
[swarm-orchestration-service#70](https://github.com/nam20485/swarm-orchestration-service/pull/70)
(`1eb82e5`), with the template counterpart
[swarm-context#16](https://github.com/nam20485/swarm-context/pull/16) (`4b97d39`)
and the upstream base
[agent-context#29](https://github.com/intel-agency/agent-context/pull/29)
(`be9ce6b`). Post-merge CI green on both bases; branches deleted. All three
probes ran (P1, P2b, P3), the bundle was re-frozen, the receiver restarted, and a
cold ACP smoke passed. Owner confirmed 2026-12-24: **keep BOTH harnesses — ZCode
is not retired**; D2a, D3 yes, D5 comment; D4 resolved to D4-iv.
**Correction (2026-12-24, upstream `d707666`):** the Harness-tool risk below was
overstated. Automatic invocation needs a Responses-API client, and the pinned
opencode path is Chat-Completions-only, so the denies hold. See the revised row.
Date: 2026-12-24
Branch: `dev/convert-qwen` (merged and deleted)

## Decision log

| # | Decision | Owner answer 2026-12-24 |
| --- | --- | --- |
| D1 | ZCode worker `thoughtLevel` | **RESOLVED — keep `low`.** P1 PASSED 2026-12-24 (owner drove the ZCode GUI); telemetry shows `effort: "low"` on the wire |
| D2 | strip-script contract | **D2a** — preserve `swarm-*.md` frontmatter pins, strip the rest |
| D3 | non-swarm octet | **yes** — convert the four `zai-coding-plan/glm-5.2` defs; the four `opencode-go/qwen3.7-max` defs stay out of scope |
| D4 | provider + credential route | **D4-iv** — built-in catalog `alibaba-token-plan`; no custom block, no anthropic proxy (owner rejected the proxy). Proven by P2b |
| D5 | inert fallback canary | **comment** — keep the logic, document that it is inert for the Qwen pins |
| — | harness retirement (option A) | **rejected** — "not opencode, I want to keep using ZCode"; both harnesses stay |
| — | re-stamp the existing clone fleet | **declined** 2026-12-24 ("no restamp"). Existing clones keep their minted pins; only newly minted clones get the Qwen pins via the template. Do not re-propose |
Strategy context: [`qwen-migration-strategy.md`](../qwen-migration-strategy.md)
(options 1a/A/B/2, the cross-cutting items, and the probe register P1–P5).
Evidence base: read first-hand on 2026-12-24 at `cd45af6`; line references are
to that tree.

## Goal

No model selection anywhere in the dispatch or interactive-swarm path resolves
to z.ai. The king runs `qwen3.8-max`, the six swarm workers run `qwen3.8-flash`,
on **both** harnesses, and the tiering survives clone minting.

## Non-goals

Structural change of any kind. Both harnesses stay. No Python runtime change
beyond a docstring and whichever canary decision D5 lands. The Z.AI MCP trio,
the non-swarm octet (unless D3 says otherwise), the existing clone fleet, and
the historical incident docs are all out of scope — see strategy §7.

## Target pins

| Layer | Target |
| --- | --- |
| ZCode king | `91b0a8e2-0f6e-4c15-9047-77d99187a400/qwen3.8-max` (unchanged) |
| ZCode workers ×6 | `91b0a8e2-0f6e-4c15-9047-77d99187a400/qwen3.8-flash` |
| opencode king | `alibaba-token-plan/qwen3.8-max` (was `qwencloud/qwen3.8-max` — see D4) |
| opencode workers ×6 | `alibaba-token-plan/qwen3.8-flash` |
| `acp-client/config/opencode.json` | `"model": "alibaba-token-plan/qwen3.8-max"` |
| `strip-model-settings.ps1` `-PinModel` default | `alibaba-token-plan/qwen3.8-max` |
| template root `opencode.json` | `"model": "alibaba-token-plan/qwen3.8-max"`, `"small_model": "alibaba-token-plan/qwen3.8-flash"` |

`small_model` serves opencode's hidden `title`/`summary` agents, so it takes the
cheap tier. The root `model` is the session default and matches
`default_agent: swarm-orchestrator`.

## Decisions required before implementation

### D1 — ZCode worker `thoughtLevel` (blocking, probe-settled)

The six ZCode worker defs currently carry `thoughtLevel: low`. Per
`.agents/rules/zcode-config.md`, a level the model does not support rejects the
spawn outright — the repo already lost all worker spawning to
`reasoning-level-not-supported` on `GLM-5.3-Flash` + `off`. Qwen under a custom
`anthropic`-kind provider falls in the docs' "other custom models: a simple
on/off toggle, or none" row, so `low` is **not** known to be supported.

Resolution: probe P1 first. If `low` is accepted, keep it. If rejected, **omit
`thoughtLevel` from the worker defs** and record the provider default as the
cost baseline — do not guess another level. The king's `xhigh` is untouched
either way (it is already on the wire per the 2026-10-18 telemetry check).

Supporting evidence, not a substitute for the probe: Qwen Code's own capability
registry for `qwen3.8-flash` lists `efforts: [low, medium, xhigh]` with
`defaultEffort: xhigh` and `disableField: reasoning_effort`. So `low` is a valid
effort for this model at the API, which makes acceptance plausible — but ZCode's
`thoughtLevel` gate is its own per-model table, and only P1 settles it.

**The omit fallback may not be cheap — measure it, do not assume it.** The
`defaultEffort: xhigh` figure above is from **Qwen Code's** registry; it is
evidence that this model family can default heavy, not a measurement of ZCode's
custom provider, whose default is unknown. So if P1 rejects `low`, the probe must
also capture what the omitted-field spawn actually puts on the wire
(`request.body.thinking`, and any effort key) before accepting it. If that
default is heavy, the worker budget has to be set in provider config instead —
and the ZCode side needs its own equivalent or an explicit accepted-cost note.
Do not land the omit fallback silently.

### D2 — the strip script's contract (the cost decision)

Today step 1 deletes every agent-frontmatter `model:` pin, so a dispatched
clone runs one model for king and workers alike. Stamping `qwen3.8-max` under
that contract puts **every worker on max** — which contradicts the
cheap-worker tiering this plan exists to establish.

| Option | Change | Consequence |
| --- | --- | --- |
| **D2a (recommended)** | Preserve frontmatter `model:` in `.opencode/agents/swarm-*.md`; keep stripping it from the other defs | king max, workers flash, tiering survives minting. A filename filter on the existing step-1 loop |
| D2b | Delete step 1 entirely | simplest diff, but the non-swarm octet's `glm-5.2` / `opencode-go` pins then survive into clones and are dead unless D3 converts them |
| D2c | Keep stripping; stamp max | no script change, every worker on max. Rejected on cost |

D2a is correct regardless of D3. D2b becomes available if D3 converts the octet
in the same change. Either way the script's `.DESCRIPTION` header must be
rewritten — its current stated rationale ("any agent frontmatter pin would
override the dispatch pin") is exactly the behaviour we now want.

### D3 — the non-swarm octet

`researcher`, `qa-tester`, `code-reviewer`, `developer` pin
`zai-coding-plan/glm-5.2`; `orchestrator`, `planner`, `team-lead`,
`team-orchestrator` pin `opencode-go/qwen3.7-max`. Convert the four z.ai ones
with this change, or leave them for a follow-up? The four `opencode-go` pins are
a different entitlement and are not touched here either way.

### D4 — how `qwencloud` authenticates, and where its definition lives

**RESOLVED 2026-12-24 — use opencode's built-in catalog provider, not a custom
block and not the anthropic proxy.** Owner direction: no anthropic "proxy"; the
QwenCloud token plan is affordable and the owner can authenticate it.

The question "can't it use an apiKey in the provider def?" is answered by
[`opencode-v2-config-migration.md`](../opencode-v2-config-migration.md) finding 4
(proven live on v2.0.31): a **custom** provider's config `apiKey` is not a v2
credential source — it fails `provider authentication required`. v2 reads
auth.json or a **built-in** facade's env chain. Live confirmation on the frozen
2.4.3 binary: `auth.json` holds `gemini`, `kimi-for-coding`, `nvidia`,
`zai-coding-plan` — **no `qwencloud`**. That is why GLM dispatch worked (built-in
facade, stored credential) and a custom `qwencloud` pin never would.

The way out is that no custom provider is needed at all. `opencode models` on
2.4.3 lists a **built-in catalog provider** with both target models:

```text
alibaba-token-plan/qwen3.8-max
alibaba-token-plan/qwen3.8-flash
```

`opencode auth list` shows it as "Alibaba Token Plan", credential source
`ALIBABA_TOKEN_PLAN_API_KEY` (environment), and that variable is **already SET**
on this host. A built-in facade reads its env chain, so finding 4 does not apply.
`opencode auth login "Alibaba Token Plan"` is available if a stored credential is
preferred (`auth login [flags] [<target>]`, `--method`, `--answer key=value`).

| | Mechanism | Status |
| --- | --- | --- |
| **D4-iv** | built-in catalog `alibaba-token-plan/<model>` | **CHOSEN** — no custom block, no proxy, no config apiKey |
| D4-i | custom `qwencloud` block authenticates on 2.4.3 | dropped — finding 4 says no, and it is unnecessary |
| D4-ii | catalog `anthropic` baseURL override + `ANTHROPIC_API_KEY` | **rejected by owner** 2026-12-24 (no proxy) |
| D4-iii | auth.json seeding for a custom provider | unnecessary; superseded by D4-iv |

**Consequence: the opencode pins in the target table become
`alibaba-token-plan/qwen3.8-max` and `alibaba-token-plan/qwen3.8-flash`.** The
ZCode pins are unaffected — ZCode has no opencode catalog and keeps its own
custom provider `91b0a8e2-…`, whose literal stored apiKey already works for the
king. Parity stays by effect, per `lifecycle.md`'s frontmatter-mapping rule.

**One real gap remains:** `ALIBABA_TOKEN_PLAN_API_KEY` is **not** in
`SESSION_CREDENTIAL_VARS` (`config.py:71-80` carries `QWENCLOUD_TOKEN_PLAN_API_KEY`
instead). In frozen mode the dispatch session would not receive it. Adding it is
a one-line change plus a test — see Stage B.

**Still to prove (P2b):** that the catalog provider's endpoint actually serves
the owner's Global/Intl token plan. The custom ZCode block used
`token-plan.ap-southeast-1.maas.aliyuncs.com/apps/anthropic`; the catalog's
baseURL is not exposed by `auth list`. One real completion settles it. Do not
assume the `-cn` variant is equivalent — `alibaba-token-plan-cn` is a separate
provider id with its own model list.

Location, once the mechanism is settled:

- **D4a (recommended):** keep the frozen `acp-client/config/opencode.json`
  minimal (`$schema` + `model`); the provider definition comes from the clone's
  root `opencode.json`, i.e. the parent template. Stage C is then a hard
  prerequisite. Preserves `test_frozen_client_assets.py:44` and the existing
  architecture.
- D4b: put the provider block in the frozen config so dispatch is
  self-sufficient. Removes the template dependency, duplicates provider config
  in two places, and changes that test.

Pre-v2 clones with no root `opencode.json` cannot resolve the provider under
either choice. They are already broken (the strip script reports "pin not
stamped … see migration S3", `:342`); this plan does not fix them.

### D5 — the D4 fallback canary

`_FALLBACK_MODEL_SIZE = 262144` + cost ∈ {0, None} is a GLM free-tier signature.
Qwen reports a 983616-token window, so the canary goes inert. Choose: re-base on
a measured Qwen fallback signature (needs probe P5), retire it, or leave it
inert **with a comment saying so**. Silent inertness is not acceptable — it
reads as protection that is not there.

## Stages

### Stage 0 — probes (blocking, no repo edits)

- **P1 (ZCode).** Create a throwaway read-only worker def pinning
  `91b0a8e2-0f6e-4c15-9047-77d99187a400/qwen3.8-flash` with `thoughtLevel: low`,
  fully quit and relaunch ZCode (defs load at startup), spawn it on a trivial
  Glob+Grep task, then read the newest
  `~/.zcode/cli/rollout/model-io-sess_subagent_agent_*.jsonl` for
  `model.providerId`, `model.modelId` and `request.body.thinking`. **No telemetry
  at all means the spawn was rejected before any model call.** If rejected,
  repeat once with `thoughtLevel` omitted to separate the model-id question from
  the level question. Delete the throwaway def afterwards — a stray file in
  `.zcode/agents/` loads as a bogus definition.
- **P2 (opencode, resolution).** In a real clone, `opencode debug agents
  --standalone` and `opencode debug config --standalone` to confirm
  `model.providerID` / `model.modelID` resolve and which provider-key vocabulary
  2.4.3 reads. **`--standalone` is mandatory**: measured 2026-12-24, without it
  both commands attach to the background service and report the *host* config
  (`~/.config/opencode/…`), silently ignoring `OPENCODE_CONFIG_DIR`. With it, the
  only document listed was the frozen bundle's `config/opencode.json` — which
  also confirms the plan's claim that the bundle is the sole global layer in
  dispatch. Note the subcommand is `debug agents` (plural) on 2.4.3;
  `lifecycle.md`'s `opencode debug agent <name>` is stale.
- **P2b (opencode, authentication) — PASSED 2026-12-24.** Both target models
  completed for real through the frozen 2.4.3 binary with the dispatch env shape
  (`OPENCODE_DISABLE_AUTOUPDATE=1`, `OPENCODE_CONFIG_DIR=<bundle>/config`), in a
  scratch cwd, via `run --standalone --model <provider/model>`:

  ```text
  > build · qwen3.8-flash
  PROBE-OK
  > build · qwen3.8-max
  PROBE-MAX-OK
  ```

  So the built-in catalog provider authenticates from `ALIBABA_TOKEN_PLAN_API_KEY`
  in the environment and the endpoint serves the owner's plan. **D4-iv is
  confirmed; no custom provider and no anthropic proxy is needed.** Caveat: this
  exercised the `--model` override, not a stamped root pin — the same provider
  facade and credential chain, but Stage B still verifies the stamped path.
  Scratch: `/tmp/kilo/swarm-orchestration-service/probe-p2b/`.
- **P1 (ZCode) — PASSED 2026-12-24.** No headless path exists
  (`~/.local/bin/zcode` is a bash launcher for the Electron app; `--help` starts
  the desktop app, and there is no CLI under `/opt/ZCode/resources/`), so the
  owner drove the GUI: a throwaway `.zcode/agents/swarm-probe.md` pinning
  `91b0a8e2-…/qwen3.8-flash` with `thoughtLevel: low`, ZCode relaunched, one
  read-only Glob task. It spawned clean — 1 tool call, 5,923 tokens, ~5.4 s,
  `DONE:` reply intact, correct answer (18 `.md` files in `.agents/rules/`).
  Telemetry (`model-io-sess_subagent_agent_f54722d1-….jsonl`, 2 requests):

  ```json
  {"providerId":"91b0a8e2-0f6e-4c15-9047-77d99187a400","modelId":"qwen3.8-flash",
   "thinking":{"type":"enabled"},"effort":"low","dur":2147}
  ```

  **Three things settled at once:** the `<uuid>/<modelId>` def form works for a
  worker spawn (it was recorded as "unverified as a def string");
  `thoughtLevel: low` is accepted on a custom Qwen provider; and it is
  **effective**, not silently dropped — `effort: "low"` is on the wire, which
  also closes the attribution caveat `zcode-config.md` carried for the king's
  `xhigh`. D1 = keep `low`. The probe def was deleted after reading.

Stage 0 produces evidence, not commits. **D1 and D4 are settled here** — both
before any def or config edit, because both can invalidate the pin vocabulary
the later stages write.

### Stage A — ZCode workers and rules

- `.zcode/agents/swarm-{agent,analyst,implementer,researcher,reviewer,verifier}.md:5`
  → the flash pin; `:6` `thoughtLevel` per D1.
- `.agents/rules/swarm.md` — the "All worker definitions set
  `model: GLM-5.3-Flash` + `thoughtLevel: low`" sentence and its GLM-5.3
  rationale.
- `.agents/rules/zcode-config.md` — add the Qwen row to the thinking-level
  table, record the UUID form's verification result, close the two open items
  P1 settles, and keep the negative-result history intact.
- `.agents/rules/lifecycle.md` — the model-pins sentence and the frontmatter
  mapping table's ZCode column.
- `AGENTS.md` — the ZCode Configuration summary's "GLM-5.3 is `low`/`high`/`max`"
  clause.

### Stage B — opencode service side

- `src/webhook_receiver/config.py` — add `ALIBABA_TOKEN_PLAN_API_KEY` to
  `SESSION_CREDENTIAL_VARS` (`:71-80`). Without it, frozen-mode dispatch never
  receives the built-in facade's key. Add/extend the passthrough test alongside
  the existing `Z_AI_API_KEY` one (`test_acp_host.py:1442,1458`). Keep
  `QWENCLOUD_TOKEN_PLAN_API_KEY` — ZCode's custom provider still uses it.
- `.opencode/opencode.jsonc` — flip the top-level `"model"` to
  `alibaba-token-plan/qwen3.8-max`. **No custom `qwencloud` model entry is needed
  for resolution** (D4-iv: the catalog already carries both models). What is
  still needed is the **worker reasoning budget**, and its current value is
  **not yet known**: the `defaultEffort: xhigh` measured on this host comes from
  **Qwen Code's** `~/.qwen/settings.json` registry, which does not govern
  opencode's catalog. Inspect what `alibaba-token-plan/qwen3.8-flash` actually
  defaults to in opencode (the `Model` type carries `options` and an optional
  `variants` map — `@opencode-ai/sdk` v2 `types.gen.d.ts:1535-1548`), then set the
  worker tier explicitly if the default is heavy. `swarm.md:27` records thinking
  above `low` as the measured cost driver. Do not assume the custom `qwencloud`
  block's `settings.thinking` shape carries over to a catalog provider — note
  that `.opencode/opencode.jsonc` uses `providers`/`package`/`settings` while the
  SDK v2 type and the template root config use `provider`/`npm`/`options`; which
  vocabulary 2.4.3 reads is itself unverified. Remove the `zai-coding-plan`
  provider block only if D3 converts the octet; the custom `qwencloud` block
  becomes dead and can go once nothing pins it.
- `.opencode/agents/swarm-orchestrator.md:4` → `alibaba-token-plan/qwen3.8-max`.
- `.opencode/agents/swarm-{same six}.md:4` → `alibaba-token-plan/qwen3.8-flash`.
- `.opencode/agents/{researcher,qa-tester,code-reviewer,developer}.md:4` → per D3.
- `acp-client/config/opencode.json:3` → `"model": "alibaba-token-plan/qwen3.8-max"`.
- `scripts/strip-model-settings.ps1` — `-PinModel` default (`:75`), the
  `.DESCRIPTION`/`.PARAMETER` header text, the O1 references at `:19` and `:48`,
  and the step-1 behaviour per D2.
- `scripts/create-repo-agent-context.ps1:32,278` — the stage-3.5 comments naming
  the O1 pin.
- `src/webhook_receiver/acp_host.py:452` — the canary docstring's
  `zai-coding-plan/glm-5.3` reference; plus whatever D5 lands.
- Re-freeze the bundle: `scripts/freeze-acp-client.ps1` mirrors
  `acp-client/config/` into `~/.local/share/swarm-orchestration-service/acp/<version>/config/`
  and hash-checks it. Editing the committed file alone does **not** change what
  dispatch reads. The binary pin (`acp-client/pin.json`, opencode 2.4.3) is
  untouched — this is a config-only re-freeze.

### Stage C — parent template (separate reviewed PR)

`nam20485/swarm-context`: root `opencode.json` `model` + `small_model`, a
`qwen3.8-flash` entry under `provider.qwencloud.models`, and the mirrored
`.zcode/agents/` + `.opencode/agents/` swarm defs and swarm rules, word-for-word
per the parity rule. Under D4a this PR is a **hard prerequisite** for dispatch
resolving `qwencloud`.

### Stage D — tests, docs, gate

- `tests/strip-model-settings.Tests.ps1` — 8 `It` blocks (verified). The
  expected default pin `zai-coding-plan/glm-5.3` at `:48` and `:69`, the glm
  fixtures (`:35-36`, `:78`, `:92`, `:121-122`, `:142`), the glm frontmatter
  fixture (`:97`) and the `-PinModel` override (`:155-157`) all move to the
  Qwen values. Keep the `{env:Z_AI_API_KEY}` preservation assertion (`:52`) —
  the MCP trio is out of scope.
  The frontmatter test at `:88` ("strips agent frontmatter model pins so the
  stamped root pin prevails") uses a fixture named **`worker.md`**, not
  `swarm-*.md`. Under **D2a** it therefore still passes unchanged — add a new
  test with a `swarm-agent.md` fixture asserting its pin **survives**, and keep
  `:88` as the proof that non-swarm pins are still stripped. Under **D2b**
  (delete step 1) `:88` must be rewritten or removed. Either way keep its
  second assertion: a body line mentioning `model:` inline must survive, so the
  filter stays frontmatter-only.
- `src/webhook_receiver/tests/test_acp_host.py:1262-1283` — only if D5 re-bases
  or retires the canary. `:1442,1458` (`Z_AI_API_KEY` passthrough) unchanged.
- `src/webhook_receiver/tests/test_frozen_client_assets.py:44` — unchanged under
  D4a; changes under D4b.
- `.agents/memory.md` — Current Activity entry, and a superseded note on the
  entries that still cite the O1 GLM pin as current.
- `docs/plans/README.md` — index both new docs.
- Move this plan to `docs/plans/completed/` in the change that lands it, and
  repoint inbound references.

`README.md`, `docs/architecture.md` and `docs/usage.md` name no z.ai pin (verified
by search), so they need no edit.

## Post-implementation measurements (2026-12-24)

**The catalog cheap tier is already cheap — no reasoning override needed.** The
earlier concern that `qwen3.8-flash` defaults to `xhigh` came from **Qwen Code's**
registry and does not transfer to opencode's catalog. Measured on the frozen
2.4.3 binary with `run --standalone --format json`:

| Prompt | Config | reasoning tokens |
| --- | --- | --- |
| "reply OK" | none | 25 |
| bat-and-ball | none (control) | 17 |
| bat-and-ball | `provider.alibaba-token-plan.models.qwen3.8-flash.options.thinking = {type: enabled, budgetTokens: 2048, reasoning_effort: "low"}` | 15 |

The override is accepted without error but makes no measurable difference, so
it was **not** applied — the model choice alone delivers the tiering. The
authoritative v2 config shape is recorded here for future use:
`provider.<id>.models.<model>.options` / `.variants` (`@opencode-ai/sdk` v2
`types.gen.d.ts:1056-1140`, `ProviderConfig`). Note the SDK's key is **`provider`
(singular)** — `.opencode/opencode.jsonc`'s `providers`/`package`/`settings`
vocabulary is not the v2 config shape, so that block is dead twice over (wrong
location under v2 *and* wrong key).

**`cost: 0` is normal on this token plan.** Every measured completion reported
`cost: 0`. Consequence for D5/P5: a re-based canary must **not** use cost 0 as a
fallback signal — it is the steady state here, not an anomaly. Only the window
size distinguished the old GLM free fallback.

## Verification

Run in order; each step's evidence is quoted, not summarised.

1. **Stage 0 evidence** — P1's subagent JSONL showing `providerId` = the UUID and
   `modelId` = `qwen3.8-flash`, or the explicit rejection string. P2's
   `opencode debug agent` output. **P2b's real-completion result** — a resolved
   model id is not a passing credential check; quote the completion or the
   `provider authentication required` error. D1 and D4 are decided from this,
   not from the docs.
2. **Unit suites** — `pwsh -File ./validation.ps1 -Step test` (Pester, coverage
   > 85%) and `-Step python` (pytest + coverage). Both must be green with the
   updated pin assertions.
3. **Full gate** — `pwsh -File ./validation.ps1` (`-Step all`: build, scan, test,
   dotnet, python, e2e). Per the standing rule, do not start a command that may
   exceed ~1 minute in a dispatched session; run the gate in short steps or read
   CI's result for the pushed SHA.
4. **Frozen bundle — DONE 2026-12-24.** The flag is **`-Verify`**, not `-Check`.
   Before re-freezing, `-Verify` correctly failed with `config/opencode.json
   differs from …/acp-client/config` — proving the committed edit had not reached
   dispatch. Re-froze with
   `-SourceBin <bundle>/bin/opencode` (the pinned binary; PATH's opencode is a
   different version and would be refused), then `-Verify` passed:
   `frozen opencode 2.4.3 verified … (binary + 3 config file(s))`.
5. **Receiver restart + cold dispatch smoke — DONE 2026-12-24.** No in-flight
   dispatch at restart (`/health` ok, route up, no `opencode acp` child).
   `systemctl --user restart webhook-receiver.service` → active, new pid, health
   ok. Then `acp_smoke` through the real `AcpHost` with `ACP_FROZEN_CLIENT_DIR`
   set (needs `PYTHONPATH=src`; unset the ambient `ACP_CLONE_ROOT` to get a
   scratch workspace):

   ```text
   [event] agent_message_chunk: SMOKE-OK
   [event] agent_usage: used=17862, size=1000000, cost=Cost(amount=0.0, currency='USD')
   [event] agent_finished: stop_reason=end_turn, ok=True
   ```

   **Measured window is 1000000**, not the 983616 configured in the ZCode/custom
   opencode blocks — the catalog reports its own limit. Either way it is not
   262144, so the canary is inert as documented, and `cost=0.0` is confirmed
   normal on this plan.
6. **One real dispatch** — relabel a clone issue to fire an actual envelope and
   confirm `end_turn` with `ok: true`, then confirm from the session storage
   which model the king and any spawned worker actually used. A green smoke is
   not proof the worker tier resolved.
7. **Independent review** — per the merge-readiness protocol, a cold subagent
   presents raw per-criterion evidence; auto-review green means 0 unresolved
   threads and (resolved > 0 or the reviewer ran with 0 issues). Merge commits
   only.

## Rollback

Every change is a committed config or doc value. Revert the service PR, re-run
`freeze-acp-client.ps1` to restore the previous `config/` mirror, and restart the
receiver. The parent-template revert is a separate PR; clones already minted
keep whichever pin they were stamped with, so a rollback does not disturb
in-flight dispatches on old clones.

## Risks

| Risk | Mitigation |
| --- | --- |
| **Token Plan Harness tools — containment depends on the client's API shape, not the model.** Originally recorded here as an unconditional bypass ("activation: none") from a 2026-09-05 vendor reading. **Superseded**: automatic invocation requires a **Responses-API** client, and "clients that only use Chat Completions cannot trigger these tools automatically" | **Resolved — the denies hold on the pinned dispatch path.** opencode resolves `alibaba-token-plan` through `@ai-sdk/openai-compatible` on `compatible-mode/v1`, and that package ships only `/chat/completions`, so the model-side tools cannot auto-fire. Upstream `d707666` scoped the claim after a `factory-droid` P1 on [agent-context#29](https://github.com/intel-agency/agent-context/pull/29); `.agents/rules/swarm-workers.md` now names the client and its API shape. **ZCode caveat:** its `kind: anthropic` shape is *inferred*, not measured — do not extend the hard-boundary claim to it without checking. Re-check whenever the pin, provider block or catalog entry changes |
| A pin resolves but does not authenticate, killing every dispatch at the first model call | D4-iv uses a **built-in** catalog provider — finding 4 applies only to custom blocks; P2b proves a real completion before Stage B/C |
| Frozen dispatch never receives `ALIBABA_TOKEN_PLAN_API_KEY` (not in the allowlist today) | Stage B adds it to `SESSION_CREDENTIAL_VARS` plus a passthrough test |
| The catalog endpoint is the wrong region/plan for the owner's subscription | P2b's real completion; `alibaba-token-plan-cn` is a distinct provider, not a fallback |
| `thoughtLevel: low` rejects every ZCode worker spawn | P1 before any def edit; D1 fallback is to omit the field — but that leaves `xhigh`, so the budget must then be set in provider config, not silently accepted |
| Workers run at `xhigh` because the flash entry inherited max's reasoning values | Stage B writes the worker budget/effort explicitly; no "copied from max" implication |
| Workers silently run max because step 1 still strips pins | D2a; a Pester test asserts a `swarm-*.md` pin survives |
| `qwencloud` unresolved in a clone because Stage C has not landed | D4a makes Stage C a prerequisite; verification step 5 proves resolution before any relabel |
| Editing `acp-client/config/` without re-freezing | verification step 4 (`-Check`) |
| The canary reads as live protection while inert | D5 must land an explicit decision |
| `swarm-researcher` dies at spawn on a disconnected declared MCP server | out of scope here, but P3 should run before the next real swarm; strategy §7.1 |
