---
pair-skill: true
pair-version: 0.55.0
pair-template: 0.55.0 prod
---
# Audit

Pre-commit quality audit: review of changed code, tests, technical documentation update.

**Output language**: talk to the user in French (findings, questions, summary).

## Input

$ARGUMENTS - Optional scope hint (e.g., "terminal only", "skip tests")

## Autonomous mode: crew auditor

**Trigger**: the audit request carries the hint `autonome` (the lead writes "run /pair-audit autonome") in a crew auditor session. The lead authorizes:

- **Zero questions to the user** (no `AskUserQuestion`, no plain-text question). A real remaining question goes to the lead: `pair journal "<question>" --push attente --to "<lead>"`.
- **What you may change is decided by the LEAD in EACH request, not by this command.** Default: fix yourself the tests, docs and maps of the batch (full standard audit, steps included); report any production-code defect (file, line, proposed fix) to the lead with a FAIL verdict and do NOT touch the code. You edit the code of the batch only if the request says so in full ("tu peux corriger le code du lot").
- **Guardrails**: modify only the files of the audited batch; never commit (the coder commits after the verdict); list every correction in a "Corrections" section of the report; a design flaw is NOT fixed: verdict FAIL and message to the lead.
- **Pre-audit check (crew rule 26)**: the request must carry the full output of `crew-commit.py --check` for the same path list and the same `--patch` files, ending with `check: PASS` (or `check: FAIL (n)` with each kept finding justified). Missing or different path list: do not audit, send it back to the requester (`--push attente`), and record no verdict (it would inflate the `crew:audit` statistics with failures that are not).
- **Output**: end with **one verdict line**, `AUDIT: PASS` if the code is correct AND meets the spec (step 1bis) or `AUDIT: FAIL` if there are real code errors (bug, regression, wrong behavior) or an uncovered spec criterion, followed by a short summary of the findings.
- **Crew audit of a NAMED ticket**: record the verdict with `pair crew verdict <id> PASS|FAIL ["summary"] [--report <file>]`: it writes the `crew:audit` entry `Audit <id> : PASS|FAIL` that the crew view reads and sends the verdict to the lead. That is the ONLY message of the audit: put the summary in the command (`"summary"`, `--report`) and do NOT also send a `pair journal --push` with the same verdict (the lead received it twice). Older PaiR without that command: a journal entry `--tags crew:audit` starting with `Audit <id> : PASS` or `Audit <id> : FAIL` (free text reads as "uncertain" and the ticket is not ticked as audited). Only for a named ticket: an on-the-fly audit keeps its free format. A one-line-fix exception to the audit cycle is never a verdict: `pair crew exception <id> "<reason>"`.

## Cross-cutting rule: map verification

Map format convention: one bullet per symbol (path + one-line role), never giant table rows (a 67 KB map costs context and causes index conflicts between sessions).

For each map touched by a change, **mandatory check**: grep the name of each new symbol added (function, ref, computed, watcher, timer, listener, `#[cfg]`, `dirs::`, CLI command) in the relevant map. If 0 results → update needed. Never conclude "already up to date" without this grep.

## Tasks

1. **Identify what changed**
   - `git diff --name-only` (staged + unstaged).
   - Ignore `.pair/` (tracker data, not code).
   - If no code file changed → inform the user and stop.

1bis. **Spec conformity (before the code review)**: the audit answers "does it do what was asked", not only "is the code good". Start from the SPEC, not from the diff.
   - Spec source: the ticket and its spec attachment (path given in the audit request; if absent, ask the lead/user, never guess).
   - List the acceptance criteria (one line each). Spec without verifiable criteria: report it as a spec defect and derive the criteria explicitly in the report.
   - For each criterion, name the PROOF: code (file:line), test (what it proves), or observed behavior. No proof = criterion not covered.
   - Also flag what the diff does that NO criterion asks for (scope creep).
   - Verdict: any uncovered or contradicted criterion = FAIL naming the criterion, even if the code is clean. PASS states "criteres N/N couverts".

2. **Code review**
   - If `git diff --stat` shows **> 15 files**: use an Agent (`subagent_type=Explore`) for the review.
   - Otherwise: direct review via bounded Grep + Read.
   - Check:
     - **Dead code**: unused imports, unreachable branches, leftover `console.log`/`dbg!`, `TODO` without a ticket.
     - **Regressions**: logic errors, missing null checks, patterns broken vs the surrounding code.
     - **Consistency**: naming, style consistent with the rest of the codebase.
     - **Security**: injection, hardcoded secrets, unsafe operations.
     - **Cross-platform**: if a changed file contains an OS-specific pattern (`env::var("HOME")`, hardcoded `/` paths, `std::os::unix` without `#[cfg]`), grep the same pattern across the whole codebase - the problem is probably elsewhere too. Common anti-patterns:
       - `env::var("HOME")` without a Windows fallback (`USERPROFILE`, `dirs::home_dir()`)
       - Hardcoded Unix paths (`/usr/local/bin`, `~/.local/`)
       - `std::os::unix` without a `#[cfg]` guard
       - `/` separator instead of `Path::join()`
   - Present findings with paths + lines. Fix if the user agrees, otherwise note for later.

3. **Tests**
   - If the changed files have matching tests (e.g. `app/utils/foo.ts` → `tests/utils/foo.test.ts`): check that coverage holds, otherwise propose additions.
   - If there are no tests and the code is pure testable logic (utils, helpers, composables): propose creating them.
   - Do **NOT** propose tests for: Vue template rendering, native Tauri code, trivial glue code.
   - Run after additions: `python3 ~/.claude/scripts/test-project.py`.

4. **Codebase map: `.map/codebase-map.md`** - a "where is what" index, NOT documentation.
   - **Contract**: each entry = **path + one-line role**. Its only job: signal that a subsystem exists and which file to start from. The "how/why" is read in the code once you know where.
   - **Does NOT belong here** (remove if present, never add): ticket history, design pivots/rationale, sub-module algorithms, detailed reactive flows. → PaiR (journal/comments) for history+decisions; domain maps (reactivity/consumption) for flows; the code for algorithms.
   - On update: update the affected sections (new modules/exported symbols, renames, deletions) **without inflating cells**. A cell carrying "why" = drift to trim, not to preserve.
   - **Split structure**: if the map is already split (index + sub-files per category/concept), route the update to the right sub-file and respect the split - do not re-monolithize.
   - If it does not exist: propose creating it.

5. **Reactivity map: `.map/reactivity-map.md`**
   - If it exists: update the affected refs/computed/watchers/reactive flows.
   - If it does not exist: propose creating it.
   - Rewrite only the affected sections.

6. **Consumption map: `.map/consumption-map.md`**
   - If it exists: update the affected polling/timers/deep watchers/listeners.
   - If it does not exist: skip (optional, do not propose creating it).

7. **Cross-platform map: `.map/cross-platform-map.md`**
   - If it exists and the changes touch Rust (`src-tauri/src/`): update `#[cfg]`, `dirs::`, platform stubs, coverage matrix.
   - If it does not exist: skip.

8. **In-app docs: `src-tauri/src/pair/docs/`** (PaiR only)
   - Skip if the project has no `src-tauri/src/pair/docs/`.
   - If user-facing behavior changed (UI, terminal, settings, shortcuts, workflow): grep the doc files, update EN + FR in sync.

9. **Agents template: `src-tauri/src/pair/agents_template.md`** (PaiR only)
   - Skip if absent.
   - If the Rust CLI code changed (`src-tauri/src/bin/pair.rs`, `src-tauri/src/pair/*.rs`, `src-tauri/src/commands/*.rs`): compare `pair --help` (and subcommand `--help`) against the template, align flags/subcommands/enum values.
   - Critical: this template is deployed to every client project - drift = stale docs everywhere.

9bis. **Memory size check** (non-blocking)
   - Run `python3 ~/.claude/scripts/check-memory-size.py` (no `--strict`, writes nothing). Skip silently if the script is absent.
   - If a line is `ALERTE` or `DEPASSE`, flag it in the Summary with one sentence proposing a compaction session (decided by the user, never automatic). Otherwise say nothing.

10. **Summary**
    - Recap: code fixes, tests added (with count), maps updated (which sections), in-app docs (which EN/FR pages), agents template (if PaiR).
    - If nothing to update: say so, do not invent work.

## Notes

- Run **before** `/pair-review-to-commit` - this is the quality gate, not the commit step.
- Do not commit, do not start the dev server.
- Focus on what changed - do not audit the whole codebase.
- `$ARGUMENTS` optional to limit the scope.
