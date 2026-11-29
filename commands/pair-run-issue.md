---
pair-skill: true
pair-version: 0.55.0
pair-template: 0.55.0 prod
---
# Run PaiR Issue

Launch and work on an issue from the PaiR issue tracker.

**Output language**: talk to the user in French (questions, plan, progress, PaiR comments).

> `pair` CLI syntax: see `.pair/AGENTS.md` **at the root of the current project** (relative path, varies per project).

## Input

$ARGUMENTS - The issue ID to work on (e.g., `pair-1a2b`) - OPTIONAL

## Tasks

1. **Get the issue ID**
   - If `$ARGUMENTS` is provided, use it.
   - Otherwise: list open issues (`pair list -s open`) and let the user choose with `pair ask` (one option per issue).

2. **Fetch issue + set in_progress** (can run in parallel with step 3)
   - Fetch the details (keep the ID for step 11).
   - Set the status to `in_progress`.
   - **Epic parent propagation**: if `parent` is an epic in `open`, set it to `in_progress` too.

3. **Check for child issues**
   - Via `pair show --json`, parse the children. If there are any, chain them sequentially in step 8.

4. **Analyze**
   - Title, description, labels, priority.
   - Attachments in `.pair/attachments/{short-id}/` (supported extensions: see AGENTS.md).
   - `external-ref` for Redmine/GitHub links (no file paths: attachments are filesystem-only).

5. **MANDATORY: Read codebase maps before any source exploration**

   If `.map/` exists at the project root:
   - **Always** read `codebase-map.md`. If it is an index pointing to sub-maps (`.map/codebase/`), read the index THEN only the sub-map of the relevant domain: loading the others costs thousands of tokens for nothing.
   - `reactivity-map.md` if the issue touches UI/state/computed/watchers (index then the domain sub-map, as above).
   - `consumption-map.md` if it touches performance/polling/memory.
   - `cross-platform-map.md` if behavior is OS-specific.

   Maps are the source of truth: read once, not re-verified via grep.

6. **Triage** (bug issues, or any issue describing a bug)
   - Before planning a fix, check whether it is **already fixed**: `git log` (keywords, issue ID, `external-ref`) and the current code.
   - Check whether the reported behavior is **intended**: code, tests, specs, maps.
   - Report the verdict to the user with evidence (commit sha or `file:line`):
     - **Already fixed / intended** → propose the closing comment (plus the Redmine note if `external-ref`), no code change.
     - **Real bug** → continue; the plan starts with a failing repro test.

7. **Enter Plan Mode: exploration discipline**
   - **Grep before Read**: locate symbols via `Grep -n`, never scan with a full Read.
   - **Bounded Read**: `offset` + `limit` for files > 200 lines.
   - **No Explore agent** for < 15 already-identified files (useless and costly).
   - Attach the plan to the issue as a comment (not in `.claude/plans/`).
   - Wait for user approval before implementing.

8. **Execute** (after plan approval)
   - For each child: set `in_progress` before, `close` after.
   - Follow the project CLAUDE.md conventions.

9. **Progress comments** (optional, for long tasks)
   - Add a `pair` comment with the progress summary.

10. **Verify build** (optional, ask with `pair ask`)
    - If yes: `python3 ~/.claude/scripts/build-project.py`. Fix errors before closing.

11. **Close**
    - `/pair-close-issue <id>`: automatic after `/pair-review-to-commit`, do not wait for a user reminder.

## Notes

- Always go through `/pair-review-to-commit` for commits (never a direct `git commit`).
- Never stage `.pair/` in a code commit (safeguard: the tracker lives in its own worktree).
- Epic parent: if all children are closed, propose closing the epic (handled by `/pair-close-issue`).
