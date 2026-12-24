# Qwen migration — strategy options

Status: DECIDED and LANDED — the owner selected the **min** scope (option 1b) on
2026-12-24 and rejected option A ("not opencode, I want to keep using ZCode") and
the anthropic-proxy credential workaround. 1b merged as
[swarm-orchestration-service#70](https://github.com/nam20485/swarm-orchestration-service/pull/70)
(`1eb82e5`), with the template counterpart
[swarm-context#16](https://github.com/nam20485/swarm-context/pull/16) (`4b97d39`)
and the upstream base
[agent-context#29](https://github.com/intel-agency/agent-context/pull/29)
(`be9ce6b`). Its dev plan is now
[`completed/qwen-min-model-swap.md`](completed/qwen-min-model-swap.md). Options B
and 2 remain recorded as sequels, not work in flight.
Date: 2026-12-24
Branch: `dev/convert-qwen` (merged and deleted)
Evidence base: every claim below was read first-hand on 2026-12-24 from this
checkout at `cd45af6`, the sibling `swarm-context` checkout, the installed
ZCode/opencode/Qwen Code configuration on this host, and the shipped Qwen Code
docs mirror plus the official docs site. Line references are to those trees as
of that date. Nothing here was inferred from a provider registry's naming.

## 1. Why now

The z.ai coding plan is gone. Every model selection that resolves to
`zai-coding-plan/*` or `account:zai-individual-coding-plan/*` now fails at the
provider. The QwenCloud token plan is already credentialed on this host and is
already the queen's model on both harnesses — the workers and the dispatch
default are what still point at z.ai.

## 2. What depends on z.ai today

| Surface | Value | Role |
| --- | --- | --- |
| `.zcode/agents/swarm-{agent,analyst,implementer,researcher,reviewer,verifier}.md:5` | `account:zai-individual-coding-plan/GLM-5.3-Flash` | interactive `$swarm` workers |
| `.opencode/agents/swarm-{same six}.md:4` | `zai-coding-plan/glm-5.3-flash` | dispatch workers (stripped at mint, see §3) |
| `.opencode/agents/{researcher,qa-tester,code-reviewer,developer}.md:4` | `zai-coding-plan/glm-5.2` | non-swarm octet |
| `.opencode/opencode.jsonc` | `"model": "zai-coding-plan/glm-5.2"` + a `zai-coding-plan` provider block | dead config under v2 (§3) |
| `acp-client/config/opencode.json:3` | `"model": "zai-coding-plan/glm-5.3"` | frozen global config — live for dispatch |
| `scripts/strip-model-settings.ps1:75` | `-PinModel` default `zai-coding-plan/glm-5.3` | stamped into every minted clone |
| `swarm-context/opencode.json` (parent template) | `"model": "zai-coding-plan/glm-5.2"`, `"small_model": "zai-coding-plan/glm-4.5-air"` | what clones actually inherit |
| `.opencode/opencode.jsonc` + template | three MCP servers on `api.z.ai`, auth `{env:Z_AI_API_KEY}` | `web-reader`, `web-search-prime`, `zread` |
| `.zcode/config.example.json:8,15,22` | the same three servers, auth literal placeholder `"<Z_AI_API_KEY>"` | ZCode stores values literally, no env interpolation |
| `src/webhook_receiver/config.py:73` | `Z_AI_API_KEY` in `SESSION_CREDENTIAL_VARS` | credential allowlist |
| `src/webhook_receiver/acp_host.py:116` | `_FALLBACK_MODEL_SIZE = 262144` + cost ∈ {0, None} | D4 canary, a GLM free-tier signature |
| `~/.config/opencode/opencode.json:3` (host, outside the repo) | `"model": "zai-coding-plan/glm-5.3"` | unfrozen interactive fallback |
| `~/.config/opencode/agent/{developer,code-reviewer,qa-test-engineer}.md` (host) | `zai-coding-plan/glm-5.2` | owner's personal defs |

Already Qwen, no change needed: `.zcode/agents/swarm-orchestrator.md:5`
(`91b0a8e2-0f6e-4c15-9047-77d99187a400/qwen3.8-max`),
`.opencode/agents/swarm-orchestrator.md:4` (`qwencloud/qwen3.8-max`), and
`QWENCLOUD_TOKEN_PLAN_API_KEY` is already in `SESSION_CREDENTIAL_VARS`
(`config.py:77`) — the credential plumbing needs no edit.

Also z.ai-adjacent but a **different entitlement**: `.opencode/agents/{orchestrator,planner,team-lead,team-orchestrator}.md:4`
pin `opencode-go/qwen3.7-max`, and the template carries `opencode-go` and
`cline-pass` provider blocks. Whether those plans survive is a separate
question; they are not the z.ai coding plan.

## 3. The two-harness split, and why the queen's Qwen pin never reaches dispatch

`.agents/rules/lifecycle.md` is explicit: **"The ACP dispatch path drives
opencode."** ZCode is the harness for interactive `$swarm` runs and is the
designated sandbox client (`SANDBOX_ENABLED`, off by default). They are not
interchangeable, and a model swap on one does nothing for the other.

Model precedence, per `strip-model-settings.ps1`'s own header:

```text
built-in < global config < project config < session < agent frontmatter model:
```

The mint pipeline then does three things to a clone:

1. **Deletes every agent-frontmatter `model:` line** (step 1,
   `strip-model-settings.ps1:138-140`, regex `^model:\s*\S` inside the
   frontmatter fence, over `.opencode/agents/*.md`) — so the queen's
   `qwencloud/qwen3.8-max` and the workers' pins are all removed.
2. **Deletes top-level `model` / `small_model`** from the legacy
   `.opencode/opencode.jsonc|.json` (step 2, the pre-v2 config location).
3. **Stamps root `opencode.json` `model`** to `-PinModel`, default
   `zai-coding-plan/glm-5.3` (step 3, `:298` replace / `:324` insert).

Step 2 does not touch agent frontmatter, so a preserved `swarm-*.md` pin (D2a)
is unaffected by it — but all three steps are what "what survives minting"
actually means.

Net effect: a dispatched clone has one model selection, GLM-5.3, for the queen
and every worker alike. The per-tier design in the agent definitions does not
survive minting. This is the single most consequential fact for scoping the
migration, and it is why option 1a below does not achieve the goal.

Two further config facts:

- **This repo has no root `opencode.json`.** Under opencode v2
  (`.opencode/opencode.jsonc` is no longer a config location —
  [`opencode-v2-config-migration.md`](opencode-v2-config-migration.md) finding 1),
  the `qwencloud` provider block in `.opencode/opencode.jsonc` is inert here.
  The provider definition that dispatch actually resolves comes from the
  **clone's** root `opencode.json`, stamped by the parent template.
- **Frozen mode bypasses the host global config.** `build_session_env`
  (`acp_host.py:283-286`) sets `OPENCODE_CONFIG_DIR` to the bundle's `config/`,
  so `~/.config/opencode/opencode.json` is not read. `acp-client/config/opencode.json`
  is the only global layer, and it carries a model pin but **no provider
  definitions** — `test_frozen_client_assets.py:44` asserts its keys are exactly
  `["$schema", "model"]`.

## 4. Verified Qwen model inventory

**ZCode** — `~/.zcode/v2/config.json:496-565`, custom provider
`91b0a8e2-0f6e-4c15-9047-77d99187a400`:

| Field | Value |
| --- | --- |
| `name` | QwenCloud Token Plan |
| `kind` | `anthropic` |
| `options.baseURL` | `https://token-plan.ap-southeast-1.maas.aliyuncs.com/apps/anthropic` |
| `options.apiKeyEnv` | `QWENCLOUD_TOKEN_PLAN_API_KEY` |
| `models` | `qwen3.8-max`, `qwen3.8-flash`, `qwen3.7-max` |
| per-model `limit` | context 983616, output 131072 |

**There is no `qwen3.2-flash`.** The owner's shorthand is read as
**`qwen3.8-flash`**, corroborated independently by Qwen Code's own
`providerMetadata.qwencloud-token-plan.servedModels` (`settings.json:799,818`;
`deepseek-v4-pro-0813`,
`deepseek-v4.1-flash`, `glm-5.3`, `qwen3.7-plus`, `qwen3.8-flash`, `qwen3.8-max`,
`qwen4-max`).

**opencode** — a `qwencloud` provider block already exists in
`.opencode/opencode.jsonc` (`package: aisdk:@ai-sdk/anthropic`, baseURL
`…/apps/anthropic/v1`, `apiKey: {env:QWENCLOUD_TOKEN_PLAN_API_KEY}`) and in the
template root `opencode.json` (`npm: @ai-sdk/anthropic`, same baseURL, **no
`apiKey` option**). Both list `qwen3.8-max`, `qwen3.7-max`, `qwen3.7-plus`,
`qwen3.6-plus`, `qwen3.6-flash` — **neither lists `qwen3.8-flash`**, so a worker
pin on it needs a new model entry, copied from the existing `qwen3.8-max` shape.
The two blocks also use different key vocabularies (`providers`/`settings`/
`capabilities` vs `provider`/`options`/`modalities`); which shape 2.4.3 resolves
must be read from `opencode debug config`, not assumed.

**Qwen Code** — `~/.qwen/settings.json` already sets `fastModel` (`:15`) and
`compactionModel` (`:4`) to `qwen3.8-flash`, and `providerProtocol.qwencloud` to
`openai` (`:832-833`). The stable per-model entry is
`modelProviders.openai[]` with `id: qwen3.8-flash`: `baseUrl`
`https://token-plan.maas.qwencloudapi.com/compatible-mode/v1` (the
OpenAI-compatible endpoint, distinct from the anthropic-shaped one ZCode and
opencode use), `envKey: QWENCLOUD_TOKEN_PLAN_API_KEY`, `contextWindowSize`
1000000, and `capabilities.reasoning` = `efforts: [low, medium, xhigh]`,
`defaultEffort: xhigh`, `disableField: reasoning_effort`.

Two cautions when reading that file:

- **It is live-mutating.** The running Qwen Code session rewrites it; the
  top-level `model` block changed between two reads during this very audit
  (`model.baseUrl` went from a URL to `""`, `model.name` to `qwen3.8-flash`).
  Cite `modelProviders`, `fastModel` and `providerProtocol`, never the top-level
  `model` block, for anything a plan depends on.
- **`defaultEffort: xhigh` on the flash model** means the cheap tier is not
  cheap by default. It also shows `low` is a valid effort for `qwen3.8-flash`
  at the model API — supporting evidence for D1, but **not** a substitute for
  probe P1: ZCode's `thoughtLevel` acceptance is governed by ZCode's own
  per-model table, not by this registry.

`modelFallbacks` on this host still begins with `glm-5.4`, a z.ai model. That is
the owner's personal Qwen Code config, outside this repo, but it is the same
dead-provider class of problem and worth a separate look.

## 5. Options

Ordered by structural change, smallest first. 1 and 2 are the owner's; A and B
are intermediates.

### Option 1a — min, literal: ZCode worker pins only

Change the six `.zcode/agents/swarm-*.md` worker pins to
`91b0a8e2-…/qwen3.8-flash`. Queen untouched.

- **Cost:** six one-line edits plus rules wording.
- **Fixes:** interactive `$swarm` runs.
- **Does not fix:** webhook dispatch. Every minted clone still gets
  `zai-coding-plan/glm-5.3` stamped, and the frozen client still pins it. With
  no z.ai plan those dispatches fail at model resolution.
- **Verdict:** does not meet the stated goal. Recorded for completeness.

### Option 1b — min, corrected: both harnesses + the dispatch pin chain

Option 1a plus the opencode side: the queen and six `.opencode` worker pins moved
to the **built-in catalog** provider `alibaba-token-plan` (§7.6), the frozen
`acp-client/config/opencode.json` pin, the strip script's `-PinModel` default,
`ALIBABA_TOKEN_PLAN_API_KEY` added to `SESSION_CREDENTIAL_VARS`, and the parent
template's root `opencode.json`. Both harnesses kept, no structural change.

- **Cost:** one service PR + one parent-template PR. Touches
  `strip-model-settings.ps1` and its 8-test suite.
- **Fixes:** interactive swarms and webhook dispatch, on both harnesses.
- **Does not fix:** the Z.AI MCP dependency (§7.1), the inert canary (§7.2), the
  non-swarm octet (§7.3), the existing clone fleet (§7.4).
- **Risk:** the credential route is resolved (§7.6, built-in catalog provider),
  leaving one unknown with a catastrophic failure mode — ZCode `thoughtLevel`
  support on a custom Qwen model (§6, probe P1). P2b still has to prove the
  catalog endpoint serves the owner's Global/Intl plan.
- **Verdict:** owner-selected and landed. Dev plan:
  [`completed/qwen-min-model-swap.md`](completed/qwen-min-model-swap.md).

### Option A — intermediate: opencode-only consolidation

Retire ZCode. Delete `.zcode/agents/` and `config.example.json`, drop the
ACP-client parity rule from `lifecycle.md`, and repoint `swarm.md`,
`swarm-workers.md`, the `swarm` skill (whose `compatibility:` line currently
reads "Requires the ZCode Agent harness") and `swarm-plan` at opencode. Then do
1b's opencode half.

- **Cost:** 1b minus the ZCode half, plus a rules/skill rewrite and a
  `.gitignore` whitelist cleanup.
- **Buys:** removes the two-harness mirror-drift tax permanently, and removes
  the ZCode `thoughtLevel` risk entirely — opencode has no agent-level reasoning
  field, so there is no unsupported-level spawn rejection to discover.
- **Loses:** the interactive `$swarm` harness the skill is written for, and the
  designated sandbox client. The sandbox bridge would need a new client or
  retirement.
- **Verdict:** **REJECTED by owner 2026-12-24** — "not opencode, I want to keep
  using ZCode." Both harnesses stay; the mirror-drift tax is accepted. Recorded
  so the option is not re-proposed as a saving. It remains the cheapest durable
  end-state if ZCode is ever dropped, and it would delete the `thoughtLevel`
  risk class (§6) with it.

### Option B — intermediate: additive Qwen Code ACP client

Keep opencode dispatch live. Add `qwen --acp` as a second driven client behind a
knob, port the roster to `.qwen/agents/`, prove it with `acp_smoke` and one real
dispatch, then cut over and retire opencode.

This is the path `lifecycle.md`'s own **ACP client parity rule** already
prescribes: additive (never breaks the client already driven) and mirrored
(same roster and intent, native format).

- **Feasibility:** confirmed. The shipped docs mirror
  (`integration-zed.md`) registers Qwen Code as `command: qwen`,
  `args: ["--acp"]`. Subagent definitions live at `.qwen/agents/` (project) and
  `~/.qwen/agents/` (user), frontmatter `name`, `description`,
  `model: inherit | fast | <modelId> | <authType>:<modelId>`, `approvalMode`,
  `tools`, `disallowedTools`. `model: fast` already resolves to `qwen3.8-flash`
  on this host, so the worker tier maps natively.
- **Cost:** a new freeze/pin story for the qwen binary, a second spawn path, a
  second trace tap, a second permission surface, and the roster port. Several
  PRs.
- **Buys:** de-risks option 2 — the cutover happens only after a real dispatch
  succeeds, and rollback is a knob.
- **Verdict:** the recommended route to option 2, not a competitor to it.

### Option 2 — full conversion (owner's)

Qwen Code Desktop replaces ZCode; `qwen --acp` replaces opencode as the driven
client; everything between is converted to Qwen Code — subagent definitions,
instruction files, rules, skills, launcher, frozen client.

Feasible, but this is a **runtime port, not a config change**. The receiver is
opencode-shaped in load-bearing ways:

| Seam | Today | What a port must resolve |
| --- | --- | --- |
| In-turn children | `OPENCODE_FLAGS=codemode_agents` + the `agent()` global (`acp_host.py:289`); Decision 15's reviewers/verifiers depend on it | Qwen Code's `agent` / `create_sub_session` semantics differ; the state map's `execute` + `Promise.allSettled` row is opencode Code Mode syntax |
| Turn-bounded doctrine | Decisions 12–14 forbid background execution because opencode auto-backgrounds long commands and dispatch cannot read the output file | Qwen Code has real background tasks, notifications and `qwen serve`; the doctrine must be **re-derived**, not translated |
| Binary freeze | `resolve_opencode_bin` + `acp-client/pin.json` SHA-256 + `OPENCODE_DISABLE_AUTOUPDATE` + `OPENCODE_CONFIG_DIR` | a qwen pin, hash check, update-disable and config-dir story |
| Trace tap | `--print-logs --log-level <choices>` (`_HARNESS_LOG_LEVELS`) | qwen's logging flags and level vocabulary |
| Idle watchdog | heartbeat = any `session/update` or harness stderr line | qwen forwards shell heartbeats to ACP clients (`tools.shell.heartbeatIntervalMs`, default 10000) — better signal, different mapping |
| Permission belt | `acp_denied_tools` writes an opencode workspace `permission` block | qwen uses `approvalMode` + settings permission rules |
| Mint pipeline | `strip-model-settings.ps1` strips opencode frontmatter | with `model: fast` there may be nothing to strip; the stage's contract changes |

- **Risk:** re-opening the stall class the repo spent Oct–Nov closing. The
  state map, the standing mechanics and the drift-guard tests are all keyed to
  opencode behaviour that was measured, not assumed.
- **Verdict:** do it via B, after 1b stops the bleeding. Not a single change.

## 6. The blocking risk in option 1

`.agents/rules/zcode-config.md` records two facts that collide:

1. `thoughtLevel` "only takes effect together with a specific `model`, and the
   value must be a level that model supports." The per-model table covers GLM,
   GPT, Claude, Kimi and DeepSeek; **"other custom models: a simple on/off
   toggle, or none — per model config."** A Qwen model under a custom
   `anthropic`-kind provider is exactly "other custom model".
2. The repo has already lived through the failure: `thoughtLevel: off` on
   `GLM-5.3-Flash` rejected **every** worker spawn with
   `reason=reasoning-level-not-supported`, and no subagent telemetry was written
   at all.

So `thoughtLevel: low` on `91b0a8e2-…/qwen3.8-flash` may block all six workers.
The same rules file also records the `<uuid>/<modelId>` def form as
**unverified as a def string**: the queen uses it and 2026-09-14 telemetry
resolves `providerId` to that UUID with `modelId qwen3.8-max`, but those requests
predate the def's `thoughtLevel` field, so the provider's own default equally
explains them.

Both unknowns are settled by the one-worker probe the rules file already
prescribes — a throwaway read-only spawn, then read the newest
`~/.zcode/cli/rollout/model-io-sess_subagent_agent_*.jsonl`. **The probe runs
before the six defs are edited.** If `low` is rejected, the fallback is to omit
`thoughtLevel` entirely and accept the provider default, not to guess another
level. ZCode loads definitions at app startup, so a relaunch is part of the
probe.

## 7. Cross-cutting items (independent of the option chosen)

### 7.1 Research tools: the Z.AI MCP trio, and the Qwen-native answer

`web-reader`, `web-search-prime` and `zread` authenticate against `api.z.ai`
with `{env:Z_AI_API_KEY}`. That is a DevPack entitlement, separate from the
coding plan; whether the key still authenticates is **unverified**. They were
already observed failing to connect
([`harness-trace-parity.md`](harness-trace-parity.md) Q8: three
`server unavailable … status=failed` WARNs per session).

This is load-bearing for `swarm-researcher`: it declares
`mcpServers: [web-reader, web-search-prime, zread]`, and per the ZCode docs a
declared server that is not connected **fails the invocation immediately**. The
researcher is the worker most likely to die at spawn, in every option.

**Qwen Code's builtins remove most of this dependency** (official docs, fetched
2026-12-24; not yet exercised on this host):

| Need | Qwen Code builtin | Notes |
| --- | --- | --- |
| Web search | `web_search` | Backed by the DashScope Responses API (server-side search), or the Qwen MCP search service for subscription sessions. On QwenCloud standard/token plans it uses the **existing model credentials — no separate search API key**. Third-party providers cannot back it. |
| Read a result page | `web_search`'s `webExtractor` | `tools.webSearch.webExtractor`, default true, billed separately by DashScope |
| Fetch a URL | `web_fetch` | Args `url`, `prompt`, `format`; no separate key documented |
| Read a public GitHub repo | **no builtin equivalent** | `zread`'s job. Exa's `get_code_context_exa` / `crawling_exa` partly cover it; otherwise `gh` |

Config block is `tools.webSearch` — `enabled` (env `ENABLE_WEB_SEARCH`), `model`
(`WEB_SEARCH_MODEL`, e.g. `qwen3.8-flash`), `webExtractor`, `timeoutMs` (default
120000, max 600000), `allowedHosts`, `maxPerSession` (default 200). The legacy
top-level `webSearch` block was **removed**. The docs state bare mode and safe
mode always disable it, and do **not** explicitly confirm ACP/headless
availability — a probe item for option B.

These are Qwen Code builtins. They do not exist in opencode or ZCode, so they
answer options A/B/2, **not** option 1. Under 1b the trio stays configured and
the entitlement question stays open.

### 7.2 The D4 canary goes inert

`_FALLBACK_MODEL_SIZE = 262144` with cost ∈ {0, None} is the signature of
opencode's authless free-tier fallback (the 2026-10-23 charlie68 incident). The
Qwen provider blocks configure a 983616-token context limit (ZCode registry and
both opencode `qwencloud` blocks); Qwen Code's own registry says 1000000. Either
way the size opencode would report in `usage_update` is not 262144, so the size
test never matches and the canary never fires. It becomes inert rather than
wrong. Decide: re-base it on a measured Qwen fallback signature, retire it, or
leave it inert with a comment. Leaving it silently inert is the worst of the
three — it reads as protection that is not there.

### 7.3 The non-swarm octet

Four defs on `zai-coding-plan/glm-5.2`, four on `opencode-go/qwen3.7-max`. They
are not part of the swarm roster but they are loaded by the same harness, and
`default_agent` is `swarm-orchestrator` so they are only reached when named.
Owner decision: convert with 1b, or follow up.

### 7.4 The parent template and the clone fleet

Swarm-surface edits land in `nam20485/swarm-context` so they stamp into clones
(`lifecycle.md`). Existing clones under
`~/src/github/nam20485/dynamic_workflows` keep their minted pins until
re-stamped; an in-flight dispatch on an old clone stays on GLM. Re-stamping the
fleet is a separate, owner-gated action.

### 7.5 Historical docs stay as written

`docs/plans/charlie68-incident-followups.md`, `docs/runs/*`,
`rev2-state-map-design.md` and `.agents/memory.md` record GLM pins as the
evidence of what actually happened. They are incident records, not
configuration. Rewriting them would destroy the provenance the repo's own
practices rule depends on. New decisions get new entries; old ones get a
superseded note where they are still cited as current.

### 7.6 The credential route for a custom provider (unproven dependency)

`zai-coding-plan` is a **built-in** opencode provider; `qwencloud` is a
**custom** one. That distinction is load-bearing, because
[`opencode-v2-config-migration.md`](opencode-v2-config-migration.md) finding 4
records a live negative result on v2.0.31:

> **Config `apiKey` is not a v2 credential source.** A custom provider block
> with a literal, verified-valid key still fails with `provider authentication
> required`; v2 takes credentials from auth.json (`/connect`,
> `opencode auth login`) or the provider facade's env chain
> (`Auth.optional(options.apiKey)` is reserved for the built-in facades).

So GLM dispatch worked partly because it rode a built-in facade's env chain
(`ZAI_CODING_PLAN_OPEN_AI_API_KEY` / `Z_AI_API_KEY`). Moving the pin to a custom
`qwencloud` block may resolve the model id and **still fail authentication**.
The template block clones inherit has no `apiKey` at all
(`swarm-context/opencode.json:52-54`), and `.opencode/opencode.jsonc:57`'s
`{env:QWENCLOUD_TOKEN_PLAN_API_KEY}` is exactly the form finding 4 says does not
authenticate.

Finding 4's proven workaround: override the **catalog `anthropic`** provider's
`options.baseURL` to the token-plan endpoint and pass the key via
`ANTHROPIC_API_KEY` in the receiver env — the facade sends `x-api-key`, which the
endpoint accepts (verified 200 with a real completion). Note this changes the
selection vocabulary from `qwencloud/<model>` to `anthropic/<model>`, so every
pin in §5 would need that prefix instead. `ANTHROPIC_API_KEY` is already in
`SESSION_CREDENTIAL_VARS` (`config.py:79`), so the env channel needs no edit.
The alternative is auth.json seeding (migration S2, still an open owner
decision); opencode's data directory is still shared in frozen mode, so
auth.json is reachable.

**Caveat on both sides:** finding 4 was proven on **v2.0.31**; the frozen pin is
**2.4.3** (`acp-client/pin.json`). Neither "it still fails" nor "it is fixed
now" may be assumed. This is probe **P2b**, and it runs before the Stage B/C
edits — not at verification step 5, which would catch it after four stages of
work.

**RESOLVED 2026-12-24 — neither workaround is needed.** Owner direction: no
anthropic proxy; the token plan is affordable and the owner can authenticate it.
Live checks on the frozen 2.4.3 binary then showed the way out:

- `auth.json` holds `gemini`, `kimi-for-coding`, `nvidia`, `zai-coding-plan` —
  **no `qwencloud`**. GLM dispatch worked because it rode a built-in facade with
  a stored credential; a custom `qwencloud` pin never had a credential source.
- `opencode models` lists a **built-in catalog provider** carrying both target
  models: `alibaba-token-plan/qwen3.8-max` and `alibaba-token-plan/qwen3.8-flash`
  (`alibaba-token-plan-cn` is a separate provider with its own list).
- `opencode auth list` shows it as "Alibaba Token Plan", credential source
  `ALIBABA_TOKEN_PLAN_API_KEY` (environment) — and that variable is already SET
  on this host. A built-in facade reads its env chain, so finding 4 does not
  apply. `opencode auth login "Alibaba Token Plan"` is available if a stored
  credential is preferred.

So the opencode pins become `alibaba-token-plan/<model>`; the anthropic-proxy
option is **rejected**, and the custom `qwencloud` block becomes dead config.
ZCode is unaffected — it has no opencode catalog and keeps its own custom
provider `91b0a8e2-…`, whose literal stored apiKey already works for the queen.
Two consequences for the min plan: `ALIBABA_TOKEN_PLAN_API_KEY` must be added to
`SESSION_CREDENTIAL_VARS` (it is not there today, so frozen dispatch would not
receive it), and P2b must still prove the catalog endpoint serves the owner's
Global/Intl plan rather than a different region.

## 8. Recommendation

1. **1b now** — stops dispatch failing on a dead provider. Probe-first: P1 for
   the ZCode reasoning level (§6) and P2b for the custom-provider credential
   route (§7.6). Either can change the pin vocabulary, so both precede edits.
2. **Decide A explicitly** — if the ZCode sandbox is not wanted, consolidating
   on opencode is cheaper than maintaining the mirror, and it deletes the
   `thoughtLevel` risk class. 1b does not foreclose A.
3. **B as the route to 2** — additive Qwen ACP client, proven by `acp_smoke` and
   one real dispatch before any cutover. The Qwen-native `web_search` is a
   genuine argument for 2: it removes the Z.AI MCP dependency and the
   researcher's fragile `mcpServers` declaration in one move.
4. **2 last**, with the state map's standing mechanics re-derived against
   measured Qwen behaviour rather than ported by analogy.

## 9. Open probes

| # | Question | Cheapest discriminator |
| --- | --- | --- |
| P1 | Does `91b0a8e2-…/qwen3.8-flash` spawn as a ZCode worker def, and is `thoughtLevel: low` accepted? **BLOCKED 2026-12-24 — needs the ZCode GUI**; `~/.local/bin/zcode` launches the Electron app and no headless CLI exists | one throwaway read-only spawn + newest subagent JSONL; no telemetry = rejected before any model call |
| P2 | Does `alibaba-token-plan/qwen3.8-flash` resolve in a clone, and how are per-model thinking options declared on a **built-in catalog** provider? | `opencode debug agent swarm-agent` / `opencode debug config` in a real clone |
| P2b | Does the built-in catalog endpoint serve the owner's Global/Intl token plan? **PASSED 2026-12-24** — both `alibaba-token-plan/qwen3.8-flash` and `/qwen3.8-max` returned real completions through the frozen 2.4.3 binary with the dispatch env shape | `run --standalone --model <provider/model>` in a scratch cwd; evidence in the min plan's Stage 0 |
| P3 | Does `Z_AI_API_KEY` still authenticate the three DevPack MCP servers? | one MCP call per server, or read the session's `server unavailable` WARNs |
| P4 | Does builtin `web_search` work in a `qwen --acp` session on the token plan? | one `qwen --acp` smoke with a search prompt (option B) |
| P5 | What does a Qwen fallback resolution actually report for window and cost? | read `usage_update` from a deliberately unpinned session (for §7.2) |
