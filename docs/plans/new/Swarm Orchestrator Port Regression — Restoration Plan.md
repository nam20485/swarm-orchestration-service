# Swarm Orchestrator Port Regression — Restoration Plan

Status: **PROPOSED (2026-12-30)** — owner decision pending. Analysis + options only;
no code, definition, rules or state-map change is made by this document.

Branch: `dev/swarm-orchestrator-port-restoration` off `development`.

## Scope boundary

This plan fixes **who executes dispatched work**. It is deliberately decoupled from
[`Swarm Free-Pool Model Selection & Roster Guide.md`](Swarm%20Free-Pool%20Model%20Selection%20%26%20Roster%20Guide.md),
whose §3 (lines 50–56) raised the observation while proposing a model-roster change.

Out of scope here: model pins, provider shims, free-pool arithmetic, and the sibling
[`Quota Resilience & Execution Guardrails — Planning Handoff.md`](Quota%20Resilience%20%26%20Execution%20Guardrails%20—%20Planning%20Handoff.md).
The guide's §3 is a *quota* argument for a change that is, structurally, a **role**
change. Separating them keeps each reviewable on its own evidence.

Evidence classes below follow `AGENTS.md`: **read** (a `path:line` inspected for this
plan), **measured** (a command or run id named), **inferred** (reasoning stated).

## 1. Provenance — two different things, not one regression

### 1a. The regression: the build-work bright line was lost in the port

The pre-port orchestrator states the rule absolutely
(**read**: `.zcode/agents/swarm-orchestrator.md:10`):

> "You are the swarm orchestrator. You plan, delegate, and record verdicts —
> **you never implement**, and you never invent a verdict."

and routes build work unconditionally (**read**: same file `:39`):

> `| Any file edit or build | swarm-implementer |`

The opencode port replaced the absolute clause with a conditional default
(**read**: `.opencode/agents/swarm-orchestrator.md:38`):

> "…and as the default (primary) agent you **also execute dispatches yourself
> whenever one session can finish the job**."

reinforced at `:42`:

> "A dispatch that one session can finish (every `/gh-issue-tracking-init` run is one
> of these) you finish yourself — do not swarm it; escalate to workers only when the
> work is genuinely large or parallelizable, or the dispatch explicitly directs a swarm."

**The port kept the worker table verbatim** (**read**: same file `:67` — still
`| Any file edit or build | swarm-implementer |`), and the shared rules still carry it
(**read**: `.agents/rules/swarm.md:21`). So the ported definition contradicts itself:
the prose says do it yourself, the table says delegate any edit.

The dispatch state map then resolves the contradiction toward solo
(**read**: `src/webhook_receiver/prompt_builder.py:115-118`):

> "implementation:ready (on a story) — implement THIS story: read it and its epic,
> branch, code, tests, validation, PR (publish & verify below). One story per run."

No delegation directive — while the very next row mandates a five-child fan-out
(**read**: `:120-156`, three `swarm-reviewer` + two `swarm-verifier` from one `execute`
call with `Promise.allSettled`).

**Measured**: `git log -S "also execute dispatches yourself" -- .opencode/agents/swarm-orchestrator.md`
returns exactly one commit — `5d69529` "port the swarm roster to opencode: king
default + worker subagents". The clause arrived with the port.

**Classification (inferred from the above):** an *unreconciled generalization*. A solo
exception justified for a genuinely single-session job was written as a general
default, and it swallowed the one dispatch that is unambiguously "any file edit or
build". This is not a recorded decision to make the queen build stories.

### 1b. The decision reversal: tracking-init solo was deliberate

**Read**: `.agents/memory.md:79` records an explicit owner decision dated 2026-09-16:

> "runs dispatches himself — **init skill is a solo run, never swarmed**; escalates to
> subagent swarms only for genuinely large work"

**Read**: the superseding owner direction (2026-12-30) is recorded in the project memory
topic `project/swarm-delegation-restoration-scope.md`: the queen owns every dispatch and
executes none of its task-level work, **including `gh-issue-tracking-init`**, at
**stage-batch** grain. That topic is the citable source for this reversal and for the
grain decision restated in §6; it also records the decoupling from the free-pool guide
and the out-of-scope background-spawn restoration.

That is a **decision reversal, not a regression**. Calling it a regression would
mislabel a deliberate choice as a defect. `.agents/memory.md:79` must be updated to
record the superseding decision rather than left asserting the opposite of the new rule.

## 2. Root cause — identity versus protocol

This is why the owner and other agents have disagreed about whether the behavior
"already exists". Both are describing different layers.

**Read**: `.zcode/agents/swarm-orchestrator.md:3` — the original description says the
role is:

> "Intended to be **adopted by the primary session via the swarm skill**; as a subagent
> it cannot spawn workers."

**Read**: `.opencode/agents/swarm-orchestrator.md:2` — the port dropped that clause and
substituted "…**Default agent for dispatch sessions**" plus "when it earns it".

So the activation model flipped from *skill-adopted* to *always-on default with a
judgment gate*:

- **Being the queen (identity)** is automatic on opencode — `default_agent: swarm-orchestrator`.
- **Running the goal loop (protocol)** is not. It arrives via the `$swarm` skill, or via
  a state-map row that explicitly mandates fan-out.

`$swarm` cannot be invoked by an opencode dispatch as-is (**read**:
`.agents/skills/swarm/SKILL.md`): its `compatibility:` requires the ZCode harness, its
Preflight demands interactive **Full access (Shift+Tab)** or pre-granted commands, and
Start step 3 reads the **ZCode** definition. A headless dispatch can satisfy none of those.

Three entry points, three behaviors (**read**: `prompt_builder.py`):

| Entry point | What the queen receives | Resulting behavior |
|---|---|---|
| `$swarm` skill (interactive, ZCode) | goal-loop protocol installed by the skill | full loop: waves, background spawns, budget, cold verifier per round |
| rev2 label dispatch | `_REV2_STATE_MAP` — a state row (`:109-156`) | only what the row mandates; solo on `implementation:ready` |
| direct-body dispatch | the issue body **verbatim** (`:338-341`); for tracking-init that body is just `/gh-issue-tracking-init` | whatever the body says — no map, no protocol |

**Read**: `build_orchestration_prompt` (`:324`) returns the body at `:338-341` *before*
reaching `_workflow_prompt` at `:346`. The `_WORKFLOW_TEMPLATE` line "then run the swarm
to implement it" (`:280-286`) is therefore **never received by a direct-body dispatch** —
it belongs to the workflow-template path only. An earlier draft of this plan cited it as
the direct-body instruction; that was wrong.

**Inferred:** `implementation:ready` runs solo because the queen holds the *identity*
without the *protocol*, and that row does not supply it. A definition saying "decompose
when it earns it" is not the queen choosing solo — the protocol never arrived.

**Consequence for tracking-init (inferred):** its dispatch body is only
`/gh-issue-tracking-init`, so no state-map row can direct how the hierarchy gets built.
`gh-issue-tracking:init-success` (`:109-113`) runs *after* the hierarchy exists — it finds
the next unimplemented unit and applies `implementation:ready`. Delegation of the
creation work must therefore be directed by the **skill**
(`.agents/skills/gh-issue-tracking-init/SKILL.md`) and the queen's definition, not by
editing that row.

### 2a. Correction: background spawning was not simply "made synchronous"

An earlier reading of this port described it as converting background spawning to
synchronous. That is imprecise, and the correction matters for the idle risk below.

**Read**: `prompt_builder.py:202-213` — the standing mechanic says child sessions start
ONLY from `execute` + `agent(task, { agent, schema, label })`, which **waits**, and
explicitly *not* from the `task` tool, which:

> "returns at once and runs the child in the background, so a turn that ends before
> that child finishes loses its result. This map overrides any agent definition or rule
> that says to spawn workers through that tool."

So opencode **does** background children. The problem is not a missing capability — it
is that backgrounding plus ending the turn **loses the result** under the dispatch
model. The map therefore mandates the blocking `execute` path.

Meanwhile the ported definition's prose still reads as if `task` were synchronous
(**read**: `.opencode/agents/swarm-orchestrator.md:53` "when the task returns"; `:58`
"Never end a turn with an open round and unrecorded work"), where the ZCode original
permits it (**read**: `.zcode/agents/swarm-orchestrator.md:25` `run_in_background: true`
with completion notifications; `:30` "Ending a turn while background workers run is
safe only because pending `record-task` entries plus this contract make continuation
event-driven").

**Inferred:** the def prose and the shipped map disagree about the spawn mechanic, and
the map wins. Restoring delegation does not require restoring background spawning —
but it does inherit the blocking-wait exposure in §5.

## 3. Option A — restore the delegation rule

Make the queen delegate task-level work on every dispatch, and make the
`implementation:ready` row say so.

**Mechanism.** Reuse the standing child-session mechanic (**read**:
`prompt_builder.py:202-213`) — `execute` + `agent(task, { agent: "swarm-implementer",
schema, label })`, the same shape Decision 15 already ships for reviewers and verifiers.
No new runtime capability is required.

**Invariant to restore:** *the queen owns every dispatch and executes none of its
task-level work.* She orients, decomposes, delegates, judges, records, and applies
labels and PR state. "Never implement" does **not** mean "never runs the dispatch" —
the depth-1 constraint (**read**: `.opencode/agents/swarm-orchestrator.md:44`) keeps her
the primary session.

**Precedent to reuse, not a new pattern.** Three sibling orchestrator definitions in the
same directory already carry exactly this rule (**read**):

- `.opencode/agents/orchestrator.md:9`
- `.opencode/agents/team-lead.md:9`
- `.opencode/agents/team-orchestrator.md:9`

all: `edit: deny # never implement — delegate file changes to subagents`. The swarm
queen is the only orchestrator in the repo that implements.

### Strengths

- Fixes the observed behavior directly, at the surface that actually drives dispatch.
- Small and reversible: a row edit, a clause edit, and a cross-copy sweep.
- Reuses two proven things — the Decision-15 fan-out mechanic and the sibling-def rule.
- No new skill and no Agent Skills spec validation.
- Lands independently of the owner-gated D endpoint.

### Weaknesses

- Fixes the **dispatch path only**. `$swarm` and direct-body still resolve differently.
- Leaves the byte-parity twin in place: every future row edit remains a two-file edit.
- Per-row patching lets the next row regress the same way — the general default in the
  def is scoped, not removed, so a future row that forgets to direct delegation inherits
  the same ambiguity.
- Does not resolve identity-versus-protocol (§2).
- **Not confined to this repo.** An earlier draft claimed A needs no parent-template
  mirror; that was wrong — see the required work below.

### Required work: parent-template landing (not optional)

**Read**: `.agents/rules/lifecycle.md:92-93` — "Swarm-surface edits land in the **parent
template** (so they stamp into clones) and sync down here via the reviewed-PR" path.
`:100` and `:102` record the swarm definitions as "parent template + this repo,
byte-identical / mirrored".

Option A edits `.opencode/agents/swarm-orchestrator.md` and `.agents/rules/swarm.md` —
both swarm surfaces. A **must** therefore land the same edits in `nam20485/swarm-context`
and sync them here through a reviewed PR. Editing only this repository would leave every
newly stamped clone carrying the old solo-execution rules — the very defect this plan
removes. Budget the parent-template PR as part of A, not as a follow-up.

### Risks

- **Idle watchdog.** A build child is far longer than the review fan-out. Exposure
  already documented (**read**: `docs/plans/rev2-state-map-design.md:667-668`): "a child
  that emits nothing for `ACP_IDLE_TIMEOUT` (900 s) still trips the idle watchdog."
  Default is 300 (**read**: `src/webhook_receiver/config.py:177,337`); the live run used
  900 (**measured**: run `7ad18141`, `rev2-state-map-design.md:37`).
- **Commit/PR ownership.** `/safe-commit` is mandated by `AGENTS.md` and
  `.agents/rules/source-control.md`, but `swarm-implementer` carries `skill: deny` and
  `external_directory: deny` (**read**: `.opencode/agents/swarm-implementer.md`), so the
  gate is unreachable for it. Ownership must be resolved explicitly, not assumed.
- **Permission re-justification.** The grants at `:9` (`edit`) and `:28` (bash) are
  justified *by* solo execution. Do **not** copy `edit: deny` from the siblings: the
  queen still needs bash for `gh`, labels, PR state and `swarm-state.ps1`, and `edit`
  for the Wave-design co-tenancy pre-land exception. The grants may stay; their
  justifying comments must be rewritten.

## 4. Option B — the D re-home (`/orchestrate-swarm`)

Already planned, not a new proposal:

- **Read**: `docs/plans/skill-plan.md` — "Option A selected", every open question
  answered by the owner, revised 2026-09-25.
- **Read**: `docs/plans/rev2-state-map-design.md:448-459` — "Stage 5 — D endpoint:
  `/orchestrate-swarm` skill (**owner-gated start**)". Done-when: "one interactive
  `$swarm` run and one dispatch run both resolve the SAME map copy."

### Correction to an earlier claim in this analysis

An earlier turn of this investigation claimed the re-home would make the protocol arrive
with the dispatch, so the queen would delegate by default. **That was wrong**, and the
primary sources say so:

- **Read**: `rev2-state-map-design.md:64-67` — D's purpose is "the map moves into the
  skill … **one canonical copy read by every entry point** (dispatch, `$swarm`, the
  skill)". It moves the map; it does not rewrite the rows.
- **Read**: `docs/plans/skill-plan.md` — the skill's scope is a natural-language front
  door (capabilities / how-to / initiate / status), and it is explicitly "**not** folded
  into the `swarm` skill: swarm stays focused on goal-driven delegation; this skill is
  the front door to the service."

**Inferred:** if `implementation:ready` still reads "branch, code, tests, validation,
PR", re-homing it into a skill changes nothing about who executes. **B does not fix the
regression alone.** A and B are complementary, not competing.

### Strengths

- Permanently removes the byte-parity twin — one canonical map, no transcription guard.
- One map copy resolved by dispatch, `$swarm` and the skill alike, which removes the
  "which surface is authoritative" ambiguity that produced this disagreement.
- Fully pre-planned with every open question already answered; no design work left.
- Makes A's fix apply to every entry point at once, rather than to dispatch only.

### Weaknesses

- Does not change row content, so it is not a fix for this regression on its own.
- Much larger surface: a new skill directory, Agent Skills spec validation, a
  parent-template mirror under the parity rule, and a receiver-prompt shrink.
- Owner-gated start; it cannot be scheduled by this plan.
- Depends on the sibling `../workflow-launch2/plan_docs` slug store
  (**read**: `docs/plans/skill-plan.md`, declared `compatibility:`).
- Folding the map in extends `skill-plan.md` beyond its selected front-door scope, so
  that plan needs an explicit scope amendment rather than a silent absorption.

### Risk

**Read**: `rev2-state-map-design.md:470` — the D6 reconciliation already rules that
direction work "rides Stage 3's map (rows + contracts), NOT a separate `prompt_builder`
rewrite; **two sequential prompt rewrites would rework each other**." Doing B first and
A second would be exactly that anti-pattern.

## 5. Recommendation — A now, B as the planned follow-up

**A is the fix; B is the durable home.** They are complementary, and the ordering is the
one the existing plan already endorses.

Make A's edit **in the map constant**. That is precisely what the constant was designed
for (**read**: `prompt_builder.py:86`):

> "One constant so the future D re-home into the `/orchestrate-swarm` skill is a move,
> not a rewrite."

So B later carries the fix forward automatically, and no work is thrown away. Doing B
first would leave the regression live for the whole duration of an owner-gated skill
build, and would invite the two-rewrite rework the design doc warns against.

**Decisions surfaced for the owner, not pre-decided here:**

1. **Branch/commit/PR ownership.** Recommended: the queen keeps branch, commit, PR and
   labels (she can run the mandated `/safe-commit`); the worker owns edit, test and
   validation evidence. The alternative — granting the implementer skill access — is a
   least-privilege widening and should be a separate decision.
2. **Scope of the queen's `edit: allow`.** Keep for the co-tenancy pre-land exception,
   or narrow. Either way the `:9` and `:28` comments must stop citing solo execution.
3. **Whether the tracking-init reversal is recorded** in `.agents/memory.md:79` as a
   superseding decision (recommended) rather than edited in place.

## 6. Change surface for Option A — eleven copies across five files

Found by sweeping the dot-directories **explicitly**. A first repo-wide `*.md` grep
returned a single match — a false negative, because ripgrep skips hidden directories by
default. A fix touching only the definition and `swarm.md` would have addressed copies
1–6 and left **five** (7–11) asserting the opposite, and the gate would still have
passed: lint checks form, not cross-file agreement.

| # | Location | What it asserts |
|---|---|---|
| 1 | `.opencode/agents/swarm-orchestrator.md:2` | `description:` frontmatter — "executes dispatches herself when one session suffices". **Load-bearing for routing**, not prose |
| 2 | `.opencode/agents/swarm-orchestrator.md:9` | `edit: allow` comment — solo dispatches executed by the queen |
| 3 | `.opencode/agents/swarm-orchestrator.md:28` | bash catch-all comment — "The queen runs dispatches herself" |
| 4 | `.opencode/agents/swarm-orchestrator.md:38` | role clause — the conditional solo default |
| 5 | `.opencode/agents/swarm-orchestrator.md:42` | "you finish yourself — do not swarm it" |
| 6 | `.agents/rules/swarm.md:27` | "the queen, who also runs dispatches herself on that harness" |
| 7 | `.agents/rules/lifecycle.md:104` | clone-level table row — "runs dispatches herself" |
| 8 | `.agents/rules/lifecycle.md:106-113` | ACP dispatch paragraph — "executes solo dispatches herself" (`:108`) |
| 9 | `.agents/memory.md:60` | port record — "since he runs dispatches himself" |
| 10 | `.agents/memory.md:79` | the 2026-09-16 decision being reversed (§1b) |
| 11 | `docs/plans/dispatch-in-live-checkout.md:3-11` | **the living spec** for the dual agent environments — "The swarm-agent **runs dispatches himself** (the init skill is a solo run — *not* swarmed)". Found by review, not by the first sweep: that sweep covered the dot-trees but excluded `docs/` |

Plus the dispatch surface and its guards:

| Location | Change |
|---|---|
| `src/webhook_receiver/prompt_builder.py:115-118` | `implementation:ready` row directs delegation via `execute` + `agent()` |
| `src/webhook_receiver/prompt_builder.py:109-113` (`init-success`) | **not a tracking-init target** — this row runs *after* the hierarchy exists and cannot direct its creation (§2). Left unchanged unless the next-unit selection itself needs review |
| `docs/plans/rev2-state-map-design.md` §2 fenced block | **byte-parity twin** — must move in lockstep |
| `src/webhook_receiver/tests/test_prompt_builder.py:226,231` | `TestMapByteParity` — the guard that enforces the twin |
| `src/webhook_receiver/tests/test_prompt_builder.py:254` | `implementation:ready` row test |
| `.agents/skills/gh-issue-tracking-init/SKILL.md` + the queen's definition | tracking-init stage-batch delegation — the dispatch body is only `/gh-issue-tracking-init`, so the skill and the definition are where it must be directed (§2) |
| `nam20485/swarm-context` (parent template) | the same swarm-surface edits, synced here via a reviewed PR — required by `lifecycle.md:92-93` (§3) |
| `docs/plans/dispatch-in-live-checkout.md:3-11` | living spec — record the superseding decision and link to it (copy 11) |

**Tracking-init grain: stage batches** (**read**: owner decision 2026-12-30, recorded in
`project/swarm-delegation-restoration-scope.md` item 3 — the same source cited in §1b).
The skill already decomposes
into nine orchestration steps over eleven operation scripts (**read**:
`.agents/skills/gh-issue-tracking-init/SKILL.md:221-245` and `scripts/`). Batch by stage —
for example labels + milestones + project, then issue creation, then linking + fields +
dependencies — with one worker composing and running a single driver script per batch.

This **preserves** the skill's existing batching rule (**read**: same file `:281`,
"Compose a single orchestration script (never one op per LLM turn)"). Per-operation
fan-out would collide with it; stage batches do not. That rule stays intact.

## 7. Single authoritative statement

One authoritative statement of the invariant; every other mention links to it rather
than restating it. The eleven copies above are the sweep list, and the **done-check is the
cross-copy sweep, not a green gate** — a self-contradicting tree passes lint.

Note which surfaces lint actually covers (**read**: `.markdownlint-cli2.jsonc`): globs
are `README.md`, `AGENTS.md`, `.agents/memory.md`, `.agents/rules/**/*.md`, `docs/*.md`.
So items 6–10 are linted; `docs/plans/**` — including this document, the byte-parity
twin, and copy 11 (the living spec) — is **never** linted by the build step.

## 8. Verification

For the implementation PR (not this doc-only change):

1. `pwsh ./validation.ps1` — the full gate; the python branch carries the map tests.
2. `TestMapByteParity` green — the constant and the design doc's §2 block agree
   byte-for-byte.
3. `markdownlint-cli2` invoked **directly** on every edited plan doc, including
   `docs/plans/rev2-state-map-design.md`. The build step will not reach them.
4. Re-run the cross-copy sweep over `.opencode/`, `.zcode/`, `.agents/`, `AGENTS.md`
   **and `docs/`** explicitly — the first sweep omitted `docs/` and missed the living
   spec (copy 11). Zero surviving copies of the solo-execution claim.
5. **Idle probe before landing.** Dispatch a scratch story and record whether child
   tool-call events keep the ACP stream alive under `ACP_IDLE_TIMEOUT`. The exposure is
   documented (`rev2-state-map-design.md:667-668`) but untested for a build-length child.
   If it trips, open a follow-up; do not silently raise the timeout.
6. Label every load-bearing claim in the PR by evidence class.

### Note — choose the dispatch probe's target clone deliberately

Step 5 says "dispatch a scratch story". **Dispatch works today** — owner-confirmed
2026-12-30 into stamped `gap-miner` clones. This note is about *choosing the probe's
target*, not about a broken dispatch path.

**Read**: `scripts/strip-model-settings.ps1:10-11` documents opencode's precedence —
`built-in < global config < project config < session < AGENT FRONTMATTER model:`. The
frozen bundle supplies the **global** layer; the clone supplies the **project** layer and
its agent defs the top layer. The clone's own pins therefore decide what serves.

**Measured 2026-12-30** across the 57 `gap-miner-v2-*` clones under `ACP_CLONE_ROOT`
(`~/src/github/nam20485/dynamic_workflows`): all 57 carry `.opencode/agents/`, but only
**3** carry a `swarm-orchestrator.md` at all —

| Clone | Queen def pin | Project pin |
|---|---|---|
| `gap-miner-v2-xray45` | `alibaba-token-plan/qwen4-max` | same |
| `gap-miner-v2-romeo37` | `anthropic/qwen3.8-max` | same |
| `gap-miner-v2-charlie68` | *(no `model:` line — stripped)* | — |

`xray45` carries the full current roster (queen `qwen4-max`, all six workers
`qwen3.8-flash`) and is the clone the Decision-15 probe used. **Use it, or another clone
whose def and project pins are both live.**

The other 54 are disposable test debris, not dispatch targets: 51 carry a project-level
`zai-coding-plan/glm-*` pin (36 × 5.2, 10 × 5.1, 4 × 5, 1 × 5.3) whose plan the owner
retired, and 4 each `qwencloud/qwen3.8-max` and `anthropic/qwen3.8-max`. Choosing one of
those as the probe target would test the wrong thing.

**The real risk is silent substitution, not a hard failure.** A pin-stripped clone such as
`charlie68` does not die at the provider — with no selection at any layer it falls through
to opencode's builtin free default (`opencode/flint-40b-free`), which runs but is not the
intended model and has 503'd under dispatch load. A probe landing there can return
`ok=True` while measuring the wrong model.

**Before running step 5**, record which clone and which pins the probe used, so the result
is attributable to the intended roster. Do not re-stamp the fleet — the owner declined a
fleet re-stamp; existing clones keep their minted pins.

Background-spawn restoration is **out of scope**; §2a records why the blocking `execute`
path is mandated, and the probe above is the measurement that decides whether a
follow-up is needed.

## 9. Out of scope

- The free-pool guide's roster, shim, provider and quota work (§1–§2, §4–§5 of that doc).
- Restoring background/event-driven spawning.
- Model pins or tier changes for any agent. Dispatch works today into stamped clones; the
  only pin-related care this plan needs is choosing a live-pin target for the probe
  (§8 note). That is target selection, not a pin change this plan makes.
- The sibling quota-resilience handoff's loop-guard and cold-cache problems.
- Retiring the deprecated dispatch labels from `filters.py`.

## 10. Source control

Per `.agents/rules/source-control.md:65-75`: one branch per fix
(`dev/swarm-orchestrator-port-restoration`), a PR per branch, a milestone and a Projects
v2 board assignment on every PR, review requested before merge. The merge gate
(`:28-54`) requires an independent verifier subagent presenting raw evidence per
criterion, a green CI conclusion read as its own standalone command, merge-commit-only
head updates, and approval from a WRITE-access collaborator.

This document is PR 1. The restoration itself is PR 2, after the owner settles the three
decisions in §5.
