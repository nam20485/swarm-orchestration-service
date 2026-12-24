# Swarm

Rules for the goal-driven agent swarm on the ZCode harness — entry point is the `swarm` skill (`$swarm`), operating protocol is `.zcode/agents/swarm-orchestrator.md`. The optional interactive frontend is the `swarm-plan` skill (`/swarm plan`): it interrogates an app/feature idea into an approved `plan_docs/application_plan.md`, derives the goal(s) for approval, initializes the GH issue-tracking hierarchy via `gh-issue-tracking-init`, then starts the swarm (see [`.agents/skills/swarm-plan/SKILL.md`](../skills/swarm-plan/SKILL.md)).

## Topology

The primary session acts as the orchestrator and spawns worker subagents through the Agent tool — swarm depth is exactly 1. Reason: a ZCode subagent cannot spawn subagents (verified, <https://zcode.z.ai/en/docs/subagents>), so the orchestrator role must run in the primary session; the `swarm-orchestrator` definition's body is adopted by the primary session via the skill (`@`-mentioning it as a subagent gives a solo worker, not an orchestrator).

## Locations

- Agent definitions are real ZCode-format files in `.zcode/agents/` — no symlinks, no canonical copies elsewhere. ZCode-specific definitions are not readable by other harnesses; supporting another harness means generating native definitions for it. The second harness is chosen — opencode — and its native definitions live in `.opencode/agents/swarm-*.md` (see the roster-mirror rule below).
- The skill lives at `.agents/skills/swarm/` (repo convention; workspace discovery from `.agents/skills/` is empirically confirmed by this repo's existing skills).
- Run state lives under `.swarm/<run-id>/` (`goal.md`, `state.json`, `field-guide.md`) and is gitignored — local-only, never committed.
- Shared worker instructions live in [`.agents/rules/swarm-workers.md`](swarm-workers.md) — the workers' conventions channel (see below).

## Worker types

| Name | Tools | Use for |
|---|---|---|
| `swarm-agent` | Read, Grep, Glob | default / read-only analysis (template to extend) |
| `swarm-implementer` | Read, Grep, Glob, Edit, Write, Bash | any file edit or build |
| `swarm-researcher` | Read, Grep, Glob, WebFetch, WebSearch, Exa MCP (`web_search_exa`, `web_fetch_exa`, `get_code_context_exa`, `crawling_exa`) | web / docs research |
| `swarm-verifier` | Read, Grep, Glob, Bash | run verification commands for evidence |
| `swarm-reviewer` | Read, Grep, Glob, Bash | diff / quality review |
| `swarm-analyst` | Read, Grep, Glob, Bash | post-wave telemetry: parses subagent session logs, appends metrics to `docs/swarm-metrics.md`, reports ranked anomalies |

No hard type cap (the old ≤5 rule was dropped by user direction, 2026-09-06): every type must be narrowly single-purpose with the smallest sufficient toolset — the narrower the definition, the more focused the worker. All worker definitions set `injectAgentsMd: false` — workers get their conventions from `.agents/rules/swarm-workers.md` plus the task's Constraints element, not from the primary session's AGENTS.md (whose mandates reference tools they lack). The queen (`swarm-orchestrator`) is the exception with `injectAgentsMd: true`. All worker definitions set the QwenCloud flash tier + `thoughtLevel: low` — ZCode `model: 91b0a8e2-0f6e-4c15-9047-77d99187a400/qwen3.8-flash`, opencode `model: alibaba-token-plan/qwen3.8-flash` (migrated off `GLM-5.3-Flash` on 2026-12-24 when the z.ai coding plan ended; probe P1 confirmed `effort: "low"` on the wire, so the level is effective and not merely accepted). Thinking above `low` at the worker level was measured as a cost driver (32K thinking budget + `effort: max` on every request); thinking stays heaviest at the orchestrator level (`qwen3.8-max`, `thoughtLevel: xhigh`), worker tasks must be straightforward directions. The roster is mirrored on opencode as `.opencode/agents/swarm-*.md` (native opencode frontmatter; `default_agent: swarm-orchestrator` — the queen, who also runs dispatches herself on that harness) — keep the two sets mirrored in rules and roster, each in its harness's format.

## Post-wave analysis

After each wave's workers report, spawn one `swarm-analyst` for the whole wave (never one per agent — cross-referencing sessions is the point). It parses `~/.zcode/cli/agents/<sess>/<agent>/metadata.json` + `~/.zcode/cli/rollout/model-io-sess_subagent_<agent>.jsonl`, appends metrics rows and anomalies to `docs/swarm-metrics.md` (gitignored run artifact, created with a header if missing; the only file it writes), and returns ranked anomalies with one-line fixes. The orchestrator reads that report before composing the next wave — anomalies feed decomposition (contention → re-split by build unit; duplicate discovery → inject excerpts; wasted calls → narrow toolset or tighten Done-when).

## MCP servers

The **Exa** server is granted to `swarm-researcher` by full tool name (`mcp__exa__web_search_exa`, `mcp__exa__web_fetch_exa`, `mcp__exa__get_code_context_exa`, `mcp__exa__crawling_exa` — ZCode silently ignores wildcards like `mcp__server__*`) plus a `mcpServers: [exa]` declaration that fails fast if the server is not connected. MCP tools are retained only where granted by full name — every other worker is MCP-free by design. The server is defined project-locally in `.zcode/config.json` (gitignored: real keys, and ZCode config stores values literally with no env-var interpolation) with the committable template `.zcode/config.example.json`; per-server tool documentation lives in [`.agents/rules/tools.md`](tools.md).

**The three Z.AI servers (`web-reader`, `web-search-prime`, `zread`) are no longer granted to any worker.** Probe P3 (2026-12-24) found the DevPack entitlement exhausted: every call answers `1113 Insufficient balance or no resource package. Please recharge.` Because a ZCode `mcpServers` declaration fails the invocation outright when a declared server is not connected, leaving them declared made `swarm-researcher` unspawnable. Their server definitions are left in the configs (the balance is a billing state the owner may reverse), but no roster entry grants them. Exa was verified working in the same probe.

## Budget

`swarm-state.ps1` enforces `spawned -ge maxSubagents` only at `start-round`. The orchestrator must check `spawned` vs `maxSubagents` (from `status`) before each spawn batch and never exceed the budget within a round. Default budget: 50.

## Stall and permission rules

- Stall guard: 3 consecutive `not-met` rounds with no task status change → `finish -Status stopped`.
- A worker parked on a permission gate is a blocker with stall-guard handling — `TaskStop` + `record-task -Status failed` — never an indefinite wait. Background spawning keeps it from blocking the session, but the round cannot close until it is resolved or stopped.
- Swarm sessions run in **Full access** (Shift+Tab) or with the needed command types pre-granted via Always Allow ("Always allow for this project" included). Never rely on the 5-minute auto-continue — it does not apply to permission requests; they wait indefinitely. "Edit automatically" still confirms every command and is not sufficient.
- Because Full access removes the confirmation layer for the whole session, only run swarms on trusted goals (sandboxed swarm execution was deferred by user decision, 2026-09-05).

## Verdicts

`end-round -Verdict met` is permitted only after a cold `swarm-verifier` task for that round reports `PASS` against the goal's success criterion with verbatim command output — cold means never the worker that did the work, and tasked with only the criterion + verification commands, not the implementer's summary. The orchestrator records verdicts; it never invents one. `end-round met` is the success path and must not be followed by `finish`; `finish -Status stopped` is for stall/interrupt/recording the end of a budget-exhausted run.

## Skill self-containment exception

The swarm skill's orchestrator protocol intentionally lives at the agent-definition discovery path `.zcode/agents/swarm-orchestrator.md`; this is the documented exception to skill self-containment (`.agents/rules/skills.md`) — agent definitions must live at their discovery path, and duplicating the protocol in the skill would drift.

<!-- canary: azure-magpie-12 -->
