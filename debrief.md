# Debrief — Qwen migration session, 2026-12-24

Handoff for the next agent. Written at the owner's request at the end of a long
session. **Read `.agents/memory.md` Current Activity first**, then this.

Evidence classes used: **measured** (executed this session), **read** (from a
named source), **inferred**, **unverified**. Do not upgrade a class without new
evidence.

## 1. What was asked

The z.ai coding plan ended. Convert the swarm and its dispatch pipeline to
QwenCloud models. Owner chose the **"min, corrected"** scope: keep **both**
harnesses (ZCode for interactive `$swarm`, opencode for ACP dispatch), move the
pins, and fix the whole dispatch pin chain. Later: queen on `qwen4-max`.

## 2. Finished — all merged, post-merge CI green

| Repo | PR | Merge | What |
| --- | --- | --- | --- |
| swarm-orchestration-service | #70 | `1eb82e5` | the migration: pins, credential allowlist, D2a strip contract, researcher → Exa, canary note |
| swarm-orchestration-service | #71 | `637c6aa` | plan moved to `docs/plans/completed/`, references repointed |
| swarm-orchestration-service | #72 | `35cbdc6` | queen → `qwen4-max` both harnesses + dispatch default chain; Harness-claim correction |
| swarm-orchestration-service | #73 | `af6de88` | king → queen terminology + 6 stale-tier references |
| swarm-orchestration-service | #74 | `86f270e` | model-attribution follow-up **plan** (not implemented) |
| swarm-context | #16 | `4b97d39` | template mirror of the migration |
| swarm-context | #17 | `d6fe2db` | template queen-pin mirror |
| swarm-context | #18 | `dca1a46` | template queen terminology |
| intel-agency/agent-context | #29 | `be9ce6b` | base repo off z.ai |

**Table evidence (measured 2026-12-29):** every Merge SHA is GitHub's recorded
merge commit (`gh pr view <n> --repo <repo> --json mergeCommit,mergedAt`), and
post-merge check-runs on each SHA concluded `success`
(`gh api repos/<repo>/commits/<sha>/check-runs`; agent-context #29 also carries
an inert `skipped`). Head branches are deleted for all nine except
`intel-agency/agent-context` `dev/qwen-pins`, which still exists
(`gh api repos/<repo>/branches/<branch>`).

**Live service state (measured):** bundle re-frozen and `-Verify` clean; receiver
restarted (`systemctl --user restart webhook-receiver.service`); cold `acp_smoke`
returned `end_turn` / `ok=True`; a default-format run against the frozen config
printed `> build · qwen4-max`. Web UI at **<http://127.0.0.1:8080>**.

**End-to-end trial (measured):** `intel-agency/gap-miner-v2-xray45`, issue #58,
run `c3edd8e886b64c6abcbf6be2ae8c5b65` — `ok=True`, `end_turn`, 4m37s, audit
30/30 issues / 29/29 edges / 34/34 deps, zero repairs. It correctly ran as an
idempotent re-sync.

## 3. Where things are now

| Repo | Branch | Tree |
| --- | --- | --- |
| swarm-orchestration-service | `dev/qwen-migration-debrief` (branched off `origin/development` `eb35d26`; `dev/evidence-ledger` already merged) | clean except untracked `.zcode/agents/swarm-probe-king.md` |
| swarm-context | `development` | clean, synced (as of original debrief) |
| intel-agency/agent-context | `dev/king-qwen4-max` (PR #30 since merged into `development`) | as of original debrief |

**PRs since merged, with post-merge CI green (measured via `gh pr view` /
`gh run list`; dates per entry):**

- **#75** — **MERGED** 2026-12-25T04:43:14Z as `eb35d26` (CI `success` on that SHA):
  evidence-class rule in `practices.md`, the evidence ledger, and the
  **resident** evidence block in `AGENTS.md`.
- **#30** (`intel-agency/agent-context`) — **MERGED** 2026-12-25T05:29:28Z as
  `31d8142` (CI and CodeQL `success` on that SHA): base coordinator pins →
  `qwen4-max` plus six review corrections.
- **#76** (this debrief) — **MERGED** 2026-12-30T06:41:24Z as `e8127bb`
  (CI `success` on that SHA, measured 2026-12-30): the handoff itself, with the
  evidence-class corrections (`e5db11f`) landed before merge.

Merge protocol differs per repo: the service requires **one** independent
verifier plus `reviewDecision=APPROVED` from a write-access collaborator;
`swarm-context` requires **two** agreeing verifiers. Read the target repo's own
`.agents/rules/source-control.md`. Merge-commit only, never squash/rebase.

## 4. What is left

1. ~~Approvals + merges for #75 and #30~~ — **done** (both merged 2026-12-25 UTC,
   post-merge CI green). Remaining: sync local checkouts to their base branches.
2. **ZCode `thoughtLevel: xhigh` on `qwen4-max` — unverified.** Probe def
   `.zcode/agents/swarm-probe-king.md` is staged (untracked). Owner runs the GUI:
   relaunch ZCode, spawn `@swarm-probe-king` on a trivial Glob task, then read
   `~/.zcode/cli/rollout/model-io-sess_subagent_agent_*.jsonl` for
   `model.providerId` / `modelId` / `effort`. **Delete the def afterwards.**
   `low` on *flash* is proven; that does not transfer to `xhigh` on `qwen4-max`.
3. ~~Model attribution — deferred by owner decision~~ — **since implemented and
   merged**: [PR #77](https://github.com/nam20485/swarm-orchestration-service/pull/77)
   MERGED 2026-12-29T06:10:46Z as `47a1b96` (measured 2026-12-30 via
   `gh pr view 77 --json mergeCommit,mergedAt`). The merged host observes the
   served model at session start (`model_source: observed`); plan at
   `docs/plans/model-attribution-in-run-trace.md`. Remaining: owner-gated
   receiver restart to make it live (no re-freeze needed); follow-ups
   [#78](https://github.com/nam20485/swarm-orchestration-service/issues/78) and
   [#79](https://github.com/nam20485/swarm-orchestration-service/issues/79).
4. **Optional:** the same resident evidence block in other repos' `AGENTS.md`.
   `~/AGENTS.md` now carries it as **A11**, but that file loads **only from
   non-repo cwd** — it does not reach repo sessions.

## 5. Known-weak claims — do not restate these as facts

Full ledger: `docs/plans/qwen-migration-evidence-ledger.md`.

| Claim | Actual class |
| --- | --- |
| Which model the trial run served | **inferred** from verified pins; the session's model was never read |
| `websearch`/`webfetch` denies contain server-side tools | **read + inferred** — the catalog *recommends* chat-completions; no observed request confirms the selection. The provider also offers `responses` and `messages`, so containment is **selection-dependent** |
| ZCode `xhigh` on `qwen4-max` | **unverified** |

## 6. Traps hit this session — do not repeat

- **A clean `git status` means committed, not absent.** Diff against the base.
- **A negative grep is not absence.** `practices.md:39` already mandated evidence
  behind claims; a keyword grep missed its wording and I reported the rule
  non-existent. Read the section.
- **Check a config file's mtime.** `~/.zcode/v2/config.json` was last written
  2026-09-13 and could not establish present state.
- **Name the client.** Qwen Code's registry ≠ opencode's catalog; one npm
  package's `dist/` ≠ its provider.
- **`opencode debug config` needs `--standalone`** or it reads the host config,
  ignoring `OPENCODE_CONFIG_DIR`. Subcommand is `debug agents` (plural).
  Measured 2026-12-24; flag re-confirmed 2026-12-29 via
  `~/.opencode/bin/opencode debug config --help` (`/usr/bin/opencode` is
  opencode-rune, a different package).
- **`freeze-acp-client.ps1` flag is `-Verify`, not `-Check`.** A repo-side
  `acp-client/config` change is inert until re-frozen and the receiver restarted.
  Flag read from `scripts/freeze-acp-client.ps1:78` (`[switch]$Verify`,
  2026-12-29); inert-until-refreeze measured 2026-12-24.
- **`zcode` is a GUI launcher, not a CLI.** `zcode --help` starts the desktop app,
  rewrites settings and triggers an update download. Measured 2026-12-24 —
  do not re-run to verify.
- **Qwen Code 0.29.9 flags differ from older recipes** (measured 2026-12-24):
  no `--approval-mode`; use `-p`, `--permission-mode`, `--tools ""`,
  `--session-id`, `-o json`.
- **A root `QWEN.md` + `@import` did NOT load** on 0.29.9 — measured (two probes,
  tools disabled, both `NOT-IN-CONTEXT`; zero `include` events in 2,684 records).
  **Inline text in `AGENTS.md` did** — measured by marker recital with `--tools ""`.
- **`gh` has no default repo in the `swarm-context` checkout.** Pass `--repo`.
- **`swarm-context` `development` has an active ruleset** (invisible to the
  branch-protection endpoint) with `strict_required_status_checks_policy` —
  merging one PR stales the next. Remedy: **Update branch → merge commit**, never
  rebase.
- **SC4/SC6 hook:** merges, remote deletions and force-pushes must be standalone
  commands. Use the shell tool's `directory` parameter, not `cd … &&`.
- **Never reset or force-push.** Absolute owner prohibition.

## 7. Process note for the next agent

The owner's closing assessment: roughly one mistake per turn, nearly all caught
by reviewers rather than by me. Diagnosed cause: **treating "gate green" as
"correct."** Lint and tests cannot see semantic contradictions across copies of
a claim, and that was the whole error class.

**Before calling a doc change done: grep every other statement of the same claim
and read them.** Consolidate into one authoritative statement and make the others
link to it — appending summaries is what produced three stale copies of one
conclusion.
