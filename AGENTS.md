# AGENTS.md

## Repository identity

This repository — **`swarm-orchestration-service`** — is the **orchestration service**: a GitHub webhook listener whose accepted deliveries feed a typed `PromptInfo` queue and an ACP host that drives agent CLIs (opencode first), with SwarmSandbox provisioning the execution environments (plan of record, all phases landed: [`docs/plans/completed/orchestrator-service-simplification.md`](docs/plans/completed/orchestrator-service-simplification.md); see [`README.md`](README.md) for the service itself). It is a **fork-style clone** of the swarm-context template (`intel-agency/agent-context`): the template remains the substrate from which downstream instances are cloned, so when the user refers to "the template", "a downstream clone", or "an instance", treat it as a repo seeded from that one; this repo merges `upstream/development` on demand, each sync a reviewed PR. The `.agents/` system below is inherited from the template and stays the single source of truth for project-specific decisions, conventions, and history.

## Memory and Rules

This project uses a dynamic memory and rules system under the `.agents/` directory — the **single source of truth** for project-specific decisions, conventions, and history.

**ALWAYS consult `.agents/` before starting work** — do not assume; look it up.

### Memory

Memory is the project's durable context, located at `.agents/memory.md`. It has four sections:

- **Current Activity** — the active project and its in-progress work items. Move items to Completed when done.
- **Completed Work Items** — finished work, organized by project.
- **Decisions** — design decisions, trade-off choices, and their rationale.
- **Remember To Do** — deferred tasks and future changes to plan when current work is done.

### Rules

Rules dictate coding conventions, tools, validation, testing, source control, delegation, and work practices. Files live under `.agents/rules/`, one per subject:

- **Tools**: [`.agents/rules/tools.md`](.agents/rules/tools.md) — MCP server inventory, tool-selection decision points, and credential wiring. Core rules: `Z_AI_API_KEY` must hold the **full header value** `Bearer <api-key>`, because opencode substitutes the env var verbatim into `Authorization`; and per-run scratch is namespaced by repo slug under `/tmp/kilo/<repo-slug>/`, never loose in `/tmp/kilo/` — a stale driver hardcodes one repo and silently mis-targets a GitHub-mutating run. Sequential-thinking and the memory knowledge-graph were **discontinued 2026-09-12**: do not call or re-add them.
- **Validation**: [`.agents/rules/validation.md`](.agents/rules/validation.md) — the mandatory validation gate and test floor for every change. Core rules: validation is `build` → `scan` → `test` run by a maintained `validation.ps1`/`validation.sh` that mirrors CI, and **if that script does not exist you create it and commit it as its own change first** rather than skipping validation; coverage stays **> 85%** at all times. Two Pester 5 traps there fail silently rather than loudly (one `BeforeAll` per `Describe`; no markdown backticks inside a double-quoted here-string).
- **Source Control**: [`.agents/rules/source-control.md`](.agents/rules/source-control.md) — commit gates, the merge gate, PR requirements, and review-thread resolution. Core rules: always run the `/safe-commit` skill before committing, and `validation.ps1` before the commit itself; **merge only on an explicitly-read green CI conclusion** (`conclusion == success`) issued as its own standalone command — never chained after `gh run watch` or a status query, because a query that prints "failure" still exits 0 — and delete a merged branch only after post-merge CI on the base is green. Every pull request gets **a milestone and a Projects v2 board assignment**, and all review comments are replied to and marked RESOLVED via GraphQL before merging. **PR merge readiness protocol (MUST ALWAYS BE FOLLOWED, owner 2026-11-20)**: out-of-date heads update with a **merge commit only** (`gh pr update-branch` — never rebase a PR head); readiness is verified by an **independent subagent presenting raw evidence per criterion — never self-checked**; auto-review green = `0 unresolved AND (>0 resolved OR Kilo ran AND found 0 issues)`.
- **Delegation**: [`.agents/rules/delegation.md`](.agents/rules/delegation.md) — when to delegate and how to brief a delegate. Core rule: a delegate starts cold and cannot see your session, so every non-trivial task input carries four elements — **Goal / Context / Constraints / Done when** — with Constraints *naming* the governing `.agents/rules/` file instead of restating it. Orchestration picks the smallest layer that fits (`orchestrator` / `team-lead` / `team-orchestrator`).
- **Practices**: [`.agents/rules/practices.md`](.agents/rules/practices.md) — orientation, planning, investigation, and change discipline. Core rules: never guess at a root cause — investigate first-hand logs, code, and output, and do not start a solution until the cause is decisively found; orient via `.agents/memory.md`, existing plans, and `git status`/`git log` **before any work**. On a failing command, diagnose before retrying (max 3 informed attempts, then search the web). ~5 discovery calls without a hypothesis is drift: act from the most concrete anchor.
- **Coding Style**: [`.agents/rules/coding-style.md`](.agents/rules/coding-style.md) — coding conventions including Simplicity First and Goal-Driven Execution. Core rule: write all scripts in cross-platform PowerShell (`pwsh`) unless a task specifically requires another language.
- **Skills**: [`.agents/rules/skills.md`](.agents/rules/skills.md) — skill creation conventions. Core rules: all skills must be strictly compliant with the [Agent Skills spec](https://agentskills.io/specification) — always review the current spec before creating or modifying any skill; and prefer scripts under `scripts/` over prose steps for any repeatable operation so the skill produces deterministic output across runs.
- **Scripts**: [`.agents/rules/scripts.md`](.agents/rules/scripts.md) — repo-root `scripts/` inventory (auth helpers, `import-labels.ps1` for label sync, `query.ps1` as the canonical PR review-thread manager, dispatch-issue creator, permission verifier, remote-index regenerator) and the new-app launch pipeline, whose entry point `create-repo-agent-context.ps1` seeds a template clone from the `plan_docs/` slug store still held in the sibling `workflow-launch2` checkout. Read each script's header + `param()` block for authoritative docs.
- **Repository & Clone Lifecycle**: [`.agents/rules/lifecycle.md`](.agents/rules/lifecycle.md) — the approved map of who seeds whom: **this repo is the lifecycle owner** (launcher, receiver, ACP host, SwarmSandbox solution, `$swarm` system; `isTemplate: false`), `nam20485/swarm-context` is **the parent template / clone stamper** (pruned to "agent-context base + swarm surfaces"; clones stamped from it carry `.zcode/` + swarm rules + `$swarm` skills), `intel-agency/agent-context` is the parent's upstream base (the stamper **before** the 2026-09-23 flip — why every pre-flip `gap-miner-v2-*` clone has no `.zcode/`), and `workflow-launch2` is the plan-docs slug store (with stale launcher copies — never run from there). Includes the envelope path, the ACP-client parity rule (clients additive + config-mirrored — opencode and ZCode both, the sandbox runs ZCode), and the agent-definition directory map.
- **Agent-Instructions Modules**: [`.agents/rules/ai-instructions-modules.md`](.agents/rules/ai-instructions-modules.md) — lookup tables for `nam20485/agent-instructions` workflow assignments and dynamic workflows, stored at `local_ai_instruction_modules/` (hard-coded path; refreshed by `scripts/update-remote-indices.ps1`).
- **Kilo Code Docs**: [`.agents/rules/kilo-code-docs.md`](.agents/rules/kilo-code-docs.md) — consult the official Kilo docs site for any question about, or instruction to configure/setup, the Kilo Code CLI or IDE extension. Access points: full-docs LLM dump at `https://kilo.ai/docs/llms.txt` and per-page raw Markdown at `https://kilo.ai/docs/api/raw-markdown?path=<url-encoded-path>`.
- **Qwen Code Docs**: [`.agents/rules/qwen-code-docs.md`](.agents/rules/qwen-code-docs.md) — consult the official Qwen Code docs for any question about, or instruction to configure/setup, Qwen Code usage, features, or settings. Access points: markdown `llms.txt` index at `https://qwenlm.github.io/qwen-code-docs/llms.txt` (index only, no full dump) and per-page raw Markdown at `https://raw.githubusercontent.com/QwenLM/qwen-code/main/docs/<path>.md`.
- **Rules-Loading Metrics**: [`.agents/rules/rules-metrics.md`](.agents/rules/rules-metrics.md) — the canary harness answering whether agents actually read the rule files this TOC points at. Core rules: **no `.agents/rules/*.md` is ever loaded as context** (only `.agents/skills/` is scanned as a skills root), so this TOC is progressive disclosure by convention only — every rule file carries a `canary: <colour>-<animal>-<n>` token in its body and *nowhere in its preview*, and the two unreferenced decoy tokens must never appear in agent output; any session that has seen the registry (`~/.qwen/metrics/canary-registry.json`) or the tokens certifies nothing (`scripts/rules-metrics.ps1 -ExcludedSession <id>`).
- **ZCode Configuration**: [`.agents/rules/zcode-config.md`](.agents/rules/zcode-config.md) — **never derive ZCode config syntax** (agent-def frontmatter, model pins, MCP server blocks); use the docs, a shipped template, or a known-good example. Official docs: `https://zcode.z.ai/en/docs/<slug>` — the three pages that govern this repo's `.zcode/` surfaces are `subagents` (definition frontmatter: `name`/`description` required, `model`, `thoughtLevel`, `tools`/`disallowedTools`, `maxTurns`, `injectAgentsMd`, `mcpServers`), `configuration` (per-model thinking levels — GLM-5.3 is `low`/`high`/`max`, so `thoughtLevel: off` is unsupported and omitting it yields `max`; the roster now runs QwenCloud `qwen4-max`/`qwen3.8-flash`, whose levels are **absent from the vendor table** — `low` was measured accepted *and* effective on flash by probe P1, 2026-12-24, and the provider's own default is still unmeasured), and `mcp-services` (workspace MCP config is `<project root>/.zcode/config.json` under `mcp.servers`). Where the docs are silent (the `model:` scope syntax) the authorities are the installed app's shipped templates at `/opt/ZCode/resources/config/provider/zcode-builtin.json`, the working defs in `~/.zcode/agents/`, and `~/.zcode/cli/rollout/model-io-*.jsonl` telemetry; `~/.zcode/v2/config.json` is existence/entitlement only — its `builtin:*` provider keys are **not** valid selections (`reason=provider-not-found`). Includes the failure-mode catalogue and the one-worker probe that verifies a pin without spending a swarm run.
- **App Stacks**: pre-defined language and tech stack profiles in `.agents/rules/app-stacks/`. Each file is a stack definition named by slug ID, referenced from app development/implementation plans to specify the language, tech stack, tools, and packages to use. Available stacks:
  - `dotnet-aspire-aspnet-blazor` — .NET Aspire + ASP.NET Core + Blazor WASM
  - `dotnet-avalonia-xplatform-desktop` — .NET Avalonia cross-platform desktop
  - `python-uv-fastapi-vite` — Python (uv) + FastAPI + Vite frontend
- **Swarm**: [`.agents/rules/swarm.md`](.agents/rules/swarm.md) — goal-driven agent swarm on the ZCode harness: primary-session orchestrator + narrowly single-purpose least-privilege worker types, `$swarm` skill entry point with an optional interactive planning frontend (`/swarm plan` → the `swarm-plan` skill: plan → goal approval → gh-issue-tracking-init → swarm), shared worker rules in `.agents/rules/swarm-workers.md`, run state under gitignored `.swarm/<run-id>/`. The roster is mirrored on opencode as `.opencode/agents/swarm-*.md` with `default_agent: swarm-orchestrator` (the queen — dispatch sessions land on her; per the ACP parity rule the two sets stay word-for-word mirrored in rules, each in its harness's native frontmatter).

**IMPORTANT:** Check the relevant rules file before working on any file or performing implementation.

### Evidence behind claims (resident — not a link)

These obligations live here rather than behind a TOC link because Qwen Code does
not load `.agents/rules/` bodies as context, so a linked rule is never encountered
at the moment of acting. Measured 2026-12-24 on build 0.29.9: a root `QWEN.md`
carrying an `@import` did **not** load (two probe sessions, both `NOT-IN-CONTEXT`,
hook log recorded only `AGENTS.md`; zero `include` events in 2,684 records).
Inlining here **was** proven resident — a marker placed in this file was recited
by a fresh session run with `--tools ""` (no file read possible) and zero logged
rule reads. `AGENTS.md` has 332 `session_start` loads in `~/.qwen/metrics/`.

- Label every load-bearing claim **measured** (executed — name the command or run
  id), **read** (name `path:line` or the URL *and its date*), or **inferred** (say
  from what). State the class when the claim is made, not after it is challenged.
- Scope the claim to the client, harness, provider, model or version the evidence
  covers. One package's behaviour is not its provider's; one harness's registry is
  not another's.
- Check a source's freshness before relying on it. A months-old config cannot
  establish present state; the owner's live observation outranks it.
- A negative search is not absence. Before reporting "no such rule/file exists",
  read the section — a keyword grep that misses the wording yields a confident
  false negative.

When relocating content into a rules file, the AGENTS.md section that replaces it should become a two-part brief: 1. **Title**: a title describing the type of content the linked file holds (not just its subject name)
2. **Summary**: a summary previewing the 1–2 most important actual items from the file, abbreviated in-context.

### Updating Memory and Rules

**ALWAYS update as you go — never wait until you are done with all work.**

- Update the memory file's **Current Activity** section as you progress; move completed items to **Completed Work Items**, move the **Project** header down when you complete the **entire** project.
- Update the relevant rules file when you learn new conventions, requirements, or guidelines. If a rules file does not exist for a subject, create it.

---

## Validation

Detailed validation, testing, and TDD rules live in [`.agents/rules/validation.md`](.agents/rules/validation.md). Test coverage must be maintained > 85%. Includes repo-verified Pester 5 gotchas (single `BeforeAll` per `Describe`; no backtick fences inside `@"…"@` here-strings) — read before writing Pester tests. The gate also has a **Python branch** (`validation.ps1 -Step python`: pytest + coverage for `src/webhook_receiver`) and an **e2e branch** (`-Step e2e`: the hermetic `scripts/e2e-orchestration.ps1` simulator smoke); both run in the default `-Step all`.

## CI/CD Pipeline Requirements

CI/CD pipeline requirements — mandatory test, coverage, and scanning steps plus strict version pinning — live in [`.agents/rules/ci-cd.md`](.agents/rules/ci-cd.md). Pipelines must enforce > 85% coverage and generate an HTML coverage report.

## Committing

Source control rules — safe commits, workflow monitoring, branching, and pull requests — live in [`.agents/rules/source-control.md`](.agents/rules/source-control.md). Always run the `/safe-commit` skill before committing.

## Delegation & Orchestration

Delegate work to the appropriate subagent and orchestrate multi-agent tasks using the smallest layer that fits the scope. Structure every task input with four elements — Goal, Context, Constraints, Done when. Detailed delegation and orchestration rules live in [`.agents/rules/delegation.md`](.agents/rules/delegation.md).

## Orientation

Always orient to the project's history and current state before starting any work — memory, plans, pending changes, and recent commits. Detailed orientation steps live in [`.agents/rules/practices.md`](.agents/rules/practices.md).

## Planning, Investigation & Making Changes

Always plan non-trivial tasks before starting, investigate root causes using first-hand sources, and make the smallest surgical changes possible. Detailed rules for the full lifecycle live in [`.agents/rules/practices.md`](.agents/rules/practices.md).

## Coding Style Discipline

**ALWAYS load and apply these guidelines whenever making or planning code changes.** Write minimum code that solves the problem (no speculative features or unnecessary abstractions), define verifiable success criteria before implementing, and loop until verified. Detailed rules live in [`.agents/rules/coding-style.md`](.agents/rules/coding-style.md).

## Tool Usage

Detailed tool guidance and decision points live in [`.agents/rules/tools.md`](.agents/rules/tools.md).

- **Sequential-Thinking and Memory knowledge-graph MCP — use discontinued (2026-09-12)**: both were deemed redundant and inferior to the model's builtin reasoning and memory; their server defs are removed and this note replaces the former usage guidance. Do not call their tools or re-add them.
- **Semantic Search (Codebase Indexing)** — finds code by meaning via AI embeddings; prefer as the first probe in unfamiliar code areas.
- **Web & Repository Research (Z.AI MCP)** — remote web search (`webSearchPrime`), URL reader (`webReader`), and public GitHub repo reader (`zread`).
- **Exa Search (MCP)** — neural web search, code-context lookup, and site crawling; complement to Z.AI.
