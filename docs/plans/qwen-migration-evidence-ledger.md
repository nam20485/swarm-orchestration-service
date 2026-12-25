# Evidence ledger — Qwen migration

Status: LIVING RECORD — created 2026-12-24 after the owner's correction that five
confident claims reversed during one session, leaving no way to tell which
implemented decisions were sound.
Purpose: state, per load-bearing decision, **what it rests on and how strongly**,
so the architecture can be assessed without trusting the narrator.

Evidence classes used below:

| Class | Meaning |
| --- | --- |
| **measured** | executed and observed this session; command or run id named |
| **read** | read in a source; `path:line` or URL **and its date** named |
| **inferred** | reasoned from other evidence; the basis named |
| **unverified** | nothing supports it yet |

## Decisions that landed

| Decision | Evidence | Class |
| --- | --- | --- |
| Built-in catalog `alibaba-token-plan` authenticates without a custom provider block | two real completions on the frozen 2.4.3 binary with the dispatch env shape — `PROBE-OK` (flash), `PROBE-MAX-OK` (max); later `QWEN4-OK` (qwen4-max) | **measured** |
| A custom provider's config `apiKey` is not a v2 credential source | `docs/plans/opencode-v2-config-migration.md` finding 4, proven live on v2.0.31; corroborated by `auth.json` holding `zai-coding-plan` but no `qwencloud` | **read** (dated finding) + **measured** (auth.json contents) |
| D2a: swarm frontmatter pins survive clone minting | ran `strip-model-settings.ps1 -RepoRoot` on `gap-miner-v2-xray45`: 7 × "swarm pin preserved (D2a)", root "stamped model = alibaba-token-plan/qwen4-max" | **measured** |
| Dispatch works end-to-end on the new pins | run `c3edd8e886b64c6abcbf6be2ae8c5b65`: `ok=True`, `end_turn`, no error, 4m37s; its own audit 30/30 issues, 29/29 edges, 34/34 deps | **measured** |
| The frozen bundle must be re-mirrored for a config change to take effect | `freeze-acp-client.ps1 -Verify` reported `config/opencode.json differs` after the repo-side change, then passed after re-freezing | **measured** |
| z.ai DevPack MCP entitlement is exhausted | direct calls to `web-search-prime` and `zread` both returned `1113 Insufficient balance or no resource package` | **measured** |
| Exa works as the research replacement | a real `web_search_exa` call returned results in the same probe | **measured** |
| Worker reasoning on the catalog flash tier is cheap | `opencode run --standalone --model alibaba-token-plan/qwen3.8-flash --format json` against the frozen bundle config: 25 reasoning tokens on "reply OK" and 17 on bat-and-ball (cwd `/tmp/kilo/swarm-orchestration-service/probe-p2b`); 15 with an explicit `options.thinking` low/2048 override (cwd `…/probe-effort`) — no meaningful difference | **measured** |
| `thoughtLevel: low` is effective on ZCode's custom provider (flash) | probe P1, owner-run GUI spawn; telemetry `~/.zcode/cli/rollout/model-io-sess_subagent_agent_f54722d1-….jsonl`: `providerId 91b0a8e2-…`, `modelId qwen3.8-flash`, `effort: "low"` | **measured** |
| `cost: 0` is normal on this token plan | `cost=0.0` in every `--format json` completion above, and in trial run `c3edd8e886b64c6abcbf6be2ae8c5b65`'s `agent_usage` | **measured** |
| The fallback canary is inert under Qwen pins | its trigger is `size == 262144` (`src/webhook_receiver/acp_host.py:116`); trial run `c3edd8e8…`'s `agent_usage` reported `size=1000000` | **measured** |

## Decisions weaker than they were first stated

| Decision | What it actually rests on | Class | Caveat |
| --- | --- | --- | --- |
| **Which model the trial run served** | the clone's pins and the frozen pin were each verified separately; the session's own model was never read | **inferred** | the trace at `info` and `debug` carries `model.updated` with `event.data={}`; the session id is absent from the `session`/`message` tables of the `opencode.db` found locally, which holds opencode 1.18.x rows from October. Follow-up: PR #74's plan |
| **`websearch`/`webfetch` denies contain the server-side tools** | **read:** `curl --compressed https://models.opencode.ai/experimental/v2.0/api.json` (2026-12-24) lists `recommended_api: "chat-completions"` for `alibaba-token-plan/qwen4-max`, alongside `responses` and `messages`. **inferred:** that OpenCode therefore *uses* chat-completions for these pins | **read + inferred** — not measured | no observed request confirms the selected API. The catalog states a *recommendation*, not the session's choice. An OpenCode version or catalog change could select `responses` and soften the boundary. Measuring it needs the client's HTTP session endpoint or a request-level trace — neither read yet |
| **ZCode `thoughtLevel: xhigh` on `qwen4-max`** | nothing | **unverified** | probe def `.zcode/agents/swarm-probe-king.md` staged for a GUI spawn. `low` on *flash* is proven; that does not transfer |

## Claims made this session that were wrong

Recorded so the pattern is visible, not to relitigate them.

| Claim | Why it was wrong |
| --- | --- |
| Harness tools bypass every `websearch`/`webfetch`/`bash` deny | quoted a 2026-09-05 vendor reading; the page had reversed to require a Responses-API client |
| ZCode's provider does not list `qwen4-max` | read `~/.zcode/v2/config.json`, last written **2026-09-13** — stale, and contradicted by the owner's live UI |
| Catalog flash defaults to `xhigh`, so the cheap tier is not cheap | that figure came from **Qwen Code's** registry, not opencode's catalog; measurement showed 15–25 reasoning tokens |
| The provider is Chat-Completions-only | one npm package's `dist/` literals over-read as a provider property; OpenCode's catalog lists three shapes |
| The delegate produced no edits | a clean `git status` means *committed*, not absent |
| No rule requires evidence behind claims | a keyword grep missed the wording of `.agents/rules/practices.md:39`, which says exactly that; the section was not read |

**Common mechanism:** a narrow or stale observation stated as a general fact at
full confidence, with its scope and provenance dropped. Not ignorance —
calibration. The rule change in `.agents/rules/practices.md` (Investigation) now
requires the evidence class, the scope, and a freshness check at assertion time.

## What would invalidate the landed work

- OpenCode selects `responses` for `alibaba-token-plan` → re-check the deny boundary.
- The catalog drops `qwen4-max` or changes the provider `npm` → re-run the completion probe.
- The z.ai balance is restored → the MCP servers may be re-granted; the researcher's Exa-only grant is a choice, not a constraint.
- A ZCode relaunch changes definition loading → re-run probe P1 for the queen's `xhigh`.
