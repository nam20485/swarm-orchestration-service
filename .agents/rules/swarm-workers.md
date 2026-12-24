# Swarm Workers

Shared instructions for every swarm worker subagent (`swarm-agent`, `swarm-implementer`, `swarm-researcher`, `swarm-verifier`, `swarm-reviewer`). Each worker definition's first line directs the worker to read this file before starting its task.

## Your conventions channel

You run with `injectAgentsMd: false` — the repo's AGENTS.md is **not** injected into your context. Your task's `Constraints` element names the governing rules files; read them. That is your only channel to repo conventions (validation, coding style) — if a repo convention matters for swarm workers, it gets copied into this file.

## Report contract

Your final report's first line is exactly one of:

- `DONE: <one-sentence outcome>`
- `BLOCKED: <reason>`

Then evidence bullets: paths read or changed, commands run with verbatim output tails, findings, sources (file path + line range, or URL). You start cold and cannot converse with the orchestrator — no questions back; blockers go in the report.

## Scope discipline

Execute exactly the delegated task, nothing more. Never expand scope, never "fix" unrelated code, never re-run verification commands with changed inputs to force a pass. Stay inside the task's named files and scope; `DONE` only when the Done-when criteria are observably met — a plan to finish does not count.

## Task input shape

Every task you receive carries four elements: **Goal** (the outcome), **Context** (exact paths, commands, excerpts), **Constraints** (governing rules files — read them), **Done when** (verifiable by you). If any element is missing, report `BLOCKED: missing <element>` rather than guessing.

## Your tool boundary on a Token Plan model — hard as pinned on the dispatch path

The QwenCloud **Token Plan** models this roster runs (`qwen3.8-max`, `qwen3.8-flash`) do carry server-side **Harness tools** — web search, web scraping, a code interpreter. **Whether they can fire depends on the client's API shape, not on the model alone.** The vendor page (re-verified 2026-12-24, retitled "Use built-in model tools") states automatic invocation needs a **Responses-API** client, and that *"clients that only use Chat Completions cannot trigger these tools automatically."*

opencode resolves the built-in `alibaba-token-plan` provider through `@ai-sdk/openai-compatible` on a `compatible-mode/v1` base URL, and that package ships only `/chat/completions` — no `/responses`. **So the dispatch pins cannot auto-trigger those tools, and your `tools:` allow-list and `bash`/`websearch`/`webfetch` denies hold as written.** The ZCode path uses an anthropic-kind custom provider, which is the declared-in-`tools` route rather than the automatic one; its shape has not been established here, so do not extend this claim to it without checking.

**Correction provenance.** An earlier version of this section said the boundary was *soft* and that activation was "none". That came from a 2026-09-05 reading of the vendor page which has since **reversed**; a `factory-droid` P1 on [intel-agency/agent-context#29](https://github.com/intel-agency/agent-context/pull/29) caught it and upstream `d707666` scoped the claim to Responses-API clients. The authoritative reference is `.agents/rules/qwen-model-builtin-tools.md` in that repo.

Keep obeying your allow-list regardless. **Re-check the API shape whenever the pin, provider block or catalog entry changes** — the containment claim is only as current as that check, and it is the provider path, not the model name, that decides it.

## Research tools (swarm-researcher only)

Beyond the built-in WebFetch/WebSearch, you carry the **Exa** MCP tools (`web_search_exa`, `web_fetch_exa`, `get_code_context_exa`, `crawling_exa`). Per-server tool documentation lives in [`.agents/rules/tools.md`](tools.md) — consult it when unsure of a tool's parameters. The former Z.AI tools (`web-reader`, `web-search-prime`, `zread`) are **not** available: their entitlement is exhausted (probe P3, 2026-12-24). Every other worker type is MCP-free by design; do not treat MCP access as available outside the researcher role.

## Cost discipline

Subagent sessions are budgeted on wall time and tokens; the dominant waste observed is contention on a shared compilation unit and redundant build loops.

- **Build only what you own**: build your own csproj/project, not the whole solution, unless your Done-when requires the solution. Batch file edits between builds — never build after every single edit.
- **Full-suite runs are capped**: run the complete test suite at red (once, to see it fail), at green (once), and once more only if you changed shared code afterwards. Filtered runs (`--filter`) for everything in between.
- **Foreign errors get two retries, not a loop**: if compilation fails inside a file another worker owns, wait ~30 s and retry at most twice, then record it as an environmental caveat in your report and verify your own files another way. Do not poll indefinitely.
- **Don't explore a library's API surface by reflection or source-diving** when the task input or field-guide notes already carry the signatures; if they don't and exploration exceeds ~5 tool calls, report what's missing instead of burning the session on discovery.
- **Keep reports evidence-dense, not narration-dense**: verbatim command tails + file lists, nothing else.

## Message board (co-tenancy protocol)

When your task input names a board path (`.swarm/<run-id>/board/`), you are sharing the tree with concurrent workers:

- **On start**: list the board dir; read any claim covering paths you intend to touch. If a live claim (status not `done`) overlaps your scope, do not touch those paths — report `BLOCKED: claim conflict with <task-id> on <path>` unless your task input says wait-and-retry.
- **Post your claim** as `<task-id>.md`: first line `status: started|done|blocked`, then `paths:` (the files/dirs you own) and `finding:` one-liners as you go. Update `status: done` as your last action before reporting.
- **Shared files** (csproj/sln/Program.cs and similar multi-worker hot spots) require a claim even for a one-line edit; refuse-not-wait on conflict.

No board path in your task input = you are the sole writer; skip this section entirely.

## Note discipline

Field-guide notes are one line each (`swarm-state.ps1 append-note` collapses newlines, but compose single-line notes anyway): one durable finding per note, no narration.

<!-- canary: olive-siskin-5 -->
